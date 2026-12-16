from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .pom import Coord, Pom
from .private import open_private, state_dir
from .workspace import Project, Workspace

CACHE_FILE = "build-cache.json"
VERSION = 1
SKIP_DIRS = {"target", ".git", ".jmr", ".idea", ".vscode", ".settings", "node_modules", ".gradle", "__pycache__"}
SKIP_FILES = {".DS_Store", ".classpath", ".project", ".factorypath"}
SKIP_SUFFIXES = (".iml", ".log", ".swp", "~")
MAX_DEP_DEPTH = 8


@dataclass
class BuildInputs:
    sources: str
    deps: str
    build: str

    def to_json(self) -> dict:
        return {"sources": self.sources, "deps": self.deps, "build": self.build}

    def changes(self, old: dict) -> list[str]:
        out = []
        if old.get("sources") != self.sources:
            out.append("kod lub pom.xml")
        if old.get("deps") != self.deps:
            out.append("biblioteki w ~/.m2")
        if old.get("build") != self.build:
            out.append("ustawienia buildu")
        return out


def _file_stat(p: Path) -> list | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def _sha(p: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def source_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES or name.endswith(SKIP_SUFFIXES):
                continue
            p = Path(dirpath) / name
            if p.is_file():
                yield p


def repo_dir(local_repo: Path, c: Coord) -> Path | None:
    if not c.group_id or not c.artifact_id:
        return None
    return local_repo.joinpath(*c.group_id.split("."), c.artifact_id)


class BuildCache:
    def __init__(self, root: Path, local_repo: Path, workspace: Workspace, persist: bool = True) -> None:
        self.path = root / ".jmr" / CACHE_FILE
        self.local_repo = local_repo
        self.workspace = workspace
        self.persist = persist
        self.lock = threading.Lock()
        self.data = self._load()

    def _load(self) -> dict:
        if not self.persist:
            return {"version": VERSION, "services": {}, "digests": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") == VERSION:
                data.setdefault("services", {})
                data.setdefault("digests", {})
                return data
        except (OSError, ValueError):
            pass
        return {"version": VERSION, "services": {}, "digests": {}}

    def _save(self) -> None:
        if not self.persist:
            return
        try:
            state_dir(self.path.parent.parent)
            tmp = self.path.with_name(f"{CACHE_FILE}.{os.getpid()}.{threading.get_ident()}.tmp")
            with open_private(tmp, "w") as f:
                f.write(json.dumps(self.data, indent=1, sort_keys=True))
            os.replace(tmp, self.path)
        except OSError:
            pass

    def sources_digest(self, project: Project) -> str:
        key = str(project.root)
        with self.lock:
            old = dict(self.data["digests"].get(key, {}))
        fresh: dict[str, list] = {}
        h = hashlib.sha256()
        for p in source_files(project.root):
            rel = p.relative_to(project.root).as_posix()
            st = _file_stat(p)
            if st is None:
                continue
            prev = old.get(rel)
            digest = prev[2] if prev and prev[:2] == st else _sha(p)
            if digest is None:
                continue
            fresh[rel] = [*st, digest]
            h.update(rel.encode())
            h.update(b"\0")
            h.update(digest.encode())
            h.update(b"\n")
        with self.lock:
            self.data["digests"][key] = fresh
        return h.hexdigest()

    def _external_coords(self, project: Project) -> list[Coord]:
        own = project.own_coords()
        seen_modules: set[Path] = set()
        out: dict[tuple, Coord] = {}

        def visit(pom: Pom, depth: int) -> None:
            if pom.path in seen_modules or depth > MAX_DEP_DEPTH:
                return
            seen_modules.add(pom.path)
            for p in pom.chain():
                if p.parent and p.parent_pom is None:
                    out.setdefault((p.parent.group_id, p.parent.artifact_id, p.parent.version), p.parent)
            for c in pom.resolved_dependencies():
                if c.ga in own:
                    continue
                out.setdefault((c.group_id, c.artifact_id, c.version), c)
                hit = self.workspace.find_artifact(c.group_id, c.artifact_id)
                if hit:
                    visit(hit[1].pom, depth + 1)

        for m in project.modules:
            visit(m.pom, 0)
        return [out[k] for k in sorted(out, key=lambda k: tuple(x or "" for x in k))]

    def deps_digest(self, project: Project) -> str:
        h = hashlib.sha256()
        for c in self._external_coords(project):
            base = repo_dir(self.local_repo, c)
            if base is None:
                continue
            concrete = bool(c.version) and "${" not in (c.version or "")
            if concrete:
                dirs = [base / c.version]
            elif self.workspace.find_artifact(c.group_id, c.artifact_id):
                dirs = sorted(d for d in base.glob("*") if d.is_dir()) if base.is_dir() else []
            else:
                continue
            h.update(f"{c.group_id}:{c.artifact_id}:{c.version}\n".encode())
            for d in dirs:
                files = sorted(d.glob("*.jar")) + sorted(d.glob("*.pom")) if d.is_dir() else []
                if not files:
                    h.update(f"{d.name}:missing\n".encode())
                for f in files:
                    st = _file_stat(f)
                    h.update(f"{d.name}/{f.name}:{st}\n".encode())
        return h.hexdigest()

    def inputs(self, project: Project, build_key: list[str], sources: str | None = None) -> BuildInputs:
        settings_xml = Path.home() / ".m2" / "settings.xml"
        extra = [str(_file_stat(settings_xml)) if settings_xml.is_file() else "-"]
        build = hashlib.sha256("\0".join([*build_key, *extra]).encode()).hexdigest()
        return BuildInputs(sources or self.sources_digest(project), self.deps_digest(project), build)

    def check(self, service: str, inputs: BuildInputs) -> tuple[Path | None, list[str]]:
        with self.lock:
            entry = self.data["services"].get(service)
        if not entry:
            return None, ["brak zapisu poprzedniego buildu"]
        changed = inputs.changes(entry.get("inputs", {}))
        jar = Path(entry.get("jar", ""))
        if not entry.get("jar") or _file_stat(jar) != entry.get("jar_stat"):
            changed.append("jar w target/ zniknął albo został podmieniony")
        return (None if changed else jar), changed

    def built_at(self, service: str) -> float | None:
        with self.lock:
            entry = self.data["services"].get(service)
        return entry.get("at") if entry else None

    def record(self, service: str, inputs: BuildInputs, jar: Path) -> None:
        with self.lock:
            self.data["services"][service] = {
                "inputs": inputs.to_json(),
                "jar": str(jar),
                "jar_stat": _file_stat(jar),
                "at": time.time(),
            }
            self._save()

    def forget(self, service: str) -> None:
        with self.lock:
            if self.data["services"].pop(service, None) is not None:
                self._save()
