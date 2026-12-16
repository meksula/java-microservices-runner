from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .pom import Coord, Pom
from .private import strip_userinfo

_COORD = re.compile(
    r"(?<![\w.\-/])([A-Za-z0-9_.\-]+):([A-Za-z0-9_.\-]+):(jar|pom|war|test-jar|bundle|zip|ejb|maven-plugin)"
    r"(?::([A-Za-z0-9_.\-]+))?:([A-Za-z0-9_.\-]+)"
)
_TRIGGERS = (
    "Could not find artifact",
    "Failure to find",
    "could not be resolved",
    "Could not resolve",
    "Could not transfer artifact",
    "was not found in",
)
_PACKAGE = re.compile(r"package ([A-Za-z_][\w.]*) does not exist")

WORKTREE = "WORKTREE"


def parse_missing(line: str) -> list[Coord]:
    if not any(t in line for t in _TRIGGERS):
        return []
    line = re.sub(r"for project \S+", "", line)
    line = re.sub(r"Non-resolvable parent POM for \S+", "", line)
    out = []
    for m in _COORD.finditer(line):
        out.append(Coord(m.group(1), m.group(2), m.group(5)))
    return out


def parse_missing_package(line: str) -> str | None:
    m = _PACKAGE.search(line)
    return m.group(1) if m else None


def is_installed(local_repo: Path, coord: Coord) -> bool:
    if not coord.group_id or not coord.version:
        return True
    d = local_repo.joinpath(*coord.group_id.split("."), coord.artifact_id, coord.version)
    return (d / f"{coord.artifact_id}-{coord.version}.pom").is_file()


_GIT_CONFIG = {
    "credential.interactive": "never",
    "maintenance.auto": "false",
    "gc.auto": "0",
}


def _git_env() -> dict[str, str]:
    """Never ask for credentials: no terminal prompt, no askpass helper, ssh in batch mode.
    Credential helpers (keychain) and SSH agents keep working. No background maintenance/gc."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    env["SSH_ASKPASS_REQUIRE"] = "never"
    env["GCM_INTERACTIVE"] = "never"
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
    try:
        n = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        n = 0
    for key, value in _GIT_CONFIG.items():
        env[f"GIT_CONFIG_KEY_{n}"] = key
        env[f"GIT_CONFIG_VALUE_{n}"] = value
        n += 1
    env["GIT_CONFIG_COUNT"] = str(n)
    return env


def remote_hosts(repo: Path) -> list[str]:
    """Remote names with their URLs, credentials stripped, for logging before network access."""
    out = []
    for line in (git(repo, "remote", "-v", timeout=15) or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1] == "(fetch)":
            out.append(f"{parts[0]} → {strip_userinfo(parts[1])}")
    return out


def git(repo: Path, *args: str, timeout: float = 60) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True,
                           timeout=timeout, env=_git_env(), encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def git_toplevel(d: Path) -> Path | None:
    out = git(d, "rev-parse", "--show-toplevel", timeout=15)
    return Path(out.strip()) if out else None


def pom_version_at(repo: Path, rev: str, pom_rel: str) -> str | None:
    if rev.startswith("-"):
        return None
    text = git(repo, "show", f"{rev}:{pom_rel}", timeout=20)
    if not text:
        return None
    try:
        return Pom.parse_text(text).effective_version
    except ET.ParseError:
        return None


def _tag_candidates(tags: list[str], version: str, artifact_id: str) -> list[str]:
    exact = [version, f"v{version}", f"{artifact_id}-{version}", f"{artifact_id}-v{version}",
             f"release-{version}", f"release/{version}", f"rel-{version}", f"{artifact_id}/{version}"]
    out = [t for t in exact if t in tags]
    pat = re.compile(r"(^|[^0-9A-Za-z.])v?" + re.escape(version) + r"$")
    out += [t for t in tags if t not in out and pat.search(t)]
    return out


@dataclass
class Revision:
    rev: str
    how: str


def find_revision(repo: Path, pom_rel: str, version: str, artifact_id: str, workdir_pom: Path | None = None) -> Revision | None:
    tags = [t for t in (git(repo, "tag", "-l") or "").split() if not t.startswith("-")]
    cands = _tag_candidates(tags, version, artifact_id)
    for t in cands:
        if pom_version_at(repo, t, pom_rel) == version:
            return Revision(t, f"tag {t}")
    if workdir_pom and workdir_pom.is_file():
        try:
            if Pom.parse(workdir_pom, link_parent=False).effective_version == version:
                return Revision(WORKTREE, "aktualny stan katalogu")
        except (ET.ParseError, OSError):
            pass
    refs = (git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", "refs/heads", "refs/remotes") or "").split()
    for ref in refs[:40]:
        if ref.endswith("/HEAD"):
            continue
        if pom_version_at(repo, ref, pom_rel) == version:
            return Revision(ref, f"gałąź {ref.replace('refs/heads/', '').replace('refs/remotes/', '')}")
    log = (git(repo, "log", "--all", "--format=%H", f"-S>{version}<", "--", pom_rel, timeout=120) or "").split()
    for c in log[:150]:
        if pom_version_at(repo, c, pom_rel) == version:
            return Revision(c, f"commit {c[:10]}")
        if pom_version_at(repo, f"{c}^", pom_rel) == version:
            parent = (git(repo, "rev-parse", f"{c}^") or "").strip()
            return Revision(parent or f"{c}^", f"commit {(parent or c)[:10]} (ostatni z wersją {version})")
    if cands:
        return Revision(cands[0], f"tag {cands[0]} (bez weryfikacji wersji w pom.xml)")
    return None


LogFn = Callable[[str], None]


class LibraryBuilder:
    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.lock = threading.RLock()
        self.fetched: set[Path] = set()
        self.failed: dict[str, str] = {}

    def installed(self, coord: Coord) -> bool:
        return is_installed(self.ctx.local_repo, coord)

    def local_missing(self, poms: list[Pom], own: set) -> list[Coord]:
        ws = self.ctx.workspace
        out: list[Coord] = []
        seen = set()
        for pom in poms:
            coords = list(pom.resolved_dependencies())
            if pom.parent and pom.parent_pom is None:
                coords.append(Coord(pom.parent.group_id, pom.parent.artifact_id, pom.resolve(pom.parent.version)))
            for c in coords:
                if c.ga in own or c.ga in seen or not c.version or "${" in c.version:
                    continue
                if ws.find_artifact(c.group_id, c.artifact_id) is None:
                    continue
                seen.add(c.ga)
                if not self.installed(c):
                    out.append(c)
        return out

    def ensure(self, coords: list[Coord], log: LogFn, holder=None, depth: int = 0, force: bool = False) -> list[str]:
        errors: list[str] = []
        done: set[tuple] = set()
        for c in coords:
            key = (c.group_id, c.artifact_id, c.version)
            if key in done:
                continue
            done.add(key)
            if not force and self.installed(c):
                continue
            hit = self.ctx.workspace.find_artifact(c.group_id, c.artifact_id)
            if hit is None:
                errors.append(f"{c}: brak w lokalnym repo Mavena i nie ma takiego projektu w katalogu")
                continue
            if not c.version:
                continue
            project, module = hit
            if not self.build(project, module, c.version, log, holder, depth):
                errors.append(f"{c}: nie udało się zbudować {project.name} w wersji {c.version}")
        return errors

    def build(self, project, module, version: str, log: LogFn, holder=None, depth: int = 0) -> bool:
        from .proc import Cancelled, run_streaming
        from .toolchain import java_env, maven_for_project, pick_java

        if depth > 6:
            log(f"[jmr] Zbyt głęboki łańcuch zależności przy {project.name}, przerywam")
            return False
        with self.lock:
            target = Coord(module.coord.group_id, module.coord.artifact_id, version)
            if self.installed(target) and depth > 0:
                return True
            lib_log = self.ctx.library_log(project.name)

            def both(line: str) -> None:
                log(line)
                if lib_log is not None:
                    lib_log(line)

            both(f"[jmr] ▶ Biblioteka {project.name} {version}: szukam właściwej wersji w gicie")
            top = git_toplevel(project.root)
            root_pom = project.root_pom
            cleanup: Path | None = None
            if top is None:
                if root_pom.effective_version == version:
                    build_dir = project.root
                    both(f"[jmr]   {project.name} nie jest repozytorium gita, ale wersja się zgadza, buduję w miejscu")
                else:
                    both(f"[jmr] ✗ {project.name} nie jest repozytorium gita, a ma wersję {root_pom.effective_version} zamiast {version}")
                    return False
            else:
                if self.ctx.config.git_fetch and top not in self.fetched:
                    remotes = remote_hosts(top)
                    if remotes:
                        both(f"[jmr]   git fetch --all --tags (sieć: {', '.join(remotes)}; wyłącz: [jmr] git_fetch = false)")
                    else:
                        both("[jmr]   brak zdalnych repozytoriów, pomijam git fetch")
                    if remotes and git(top, "fetch", "--all", "--tags", "--quiet", timeout=90) is None:
                        both("[jmr]   (fetch się nie udał, szukam w lokalnej historii)")
                    self.fetched.add(top)
                use_module = module.pom.version and "${" not in module.pom.version and module.pom.version != root_pom.version
                pom_path = module.pom.path if use_module else root_pom.path
                pom_rel = os.path.relpath(pom_path, top).replace(os.sep, "/")
                rev = find_revision(top, pom_rel, version, module.pom.artifact_id, workdir_pom=pom_path)
                if rev is None:
                    both(f"[jmr] ✗ Nie znalazłem w historii gita {project.name} commita z wersją {version} (sprawdzone tagi, gałęzie i log {pom_rel})")
                    self.failed[f"{project.name}:{version}"] = "brak wersji w gicie"
                    return False
                both(f"[jmr]   Znaleziono: {rev.how}")
                if rev.rev == WORKTREE:
                    build_dir = project.root
                else:
                    holder_dir = Path(tempfile.mkdtemp(prefix=f"jmr-{project.name}-{version}-"))
                    tmp = holder_dir / "src"
                    out = git(top, "worktree", "add", "--detach", str(tmp), rev.rev, timeout=120)
                    if out is None:
                        both(f"[jmr] ✗ git worktree add nie powiodło się dla {rev.rev}")
                        shutil.rmtree(holder_dir, ignore_errors=True)
                        return False
                    cleanup = tmp
                    build_dir = tmp / os.path.relpath(project.root, top)
                    both(f"[jmr]   Kopia robocza w {tmp} (Twój katalog {project.name} zostaje nietknięty)")
            try:
                bpom = Pom.parse(build_dir / "pom.xml")
                major = bpom.java_version() or self.ctx.config.default_java
                java, warn = pick_java(self.ctx.javas, major, self.ctx.config.java_homes)
                if warn:
                    both(f"[jmr]   {warn}")
                mvn = maven_for_project(build_dir, self.ctx.maven)
                if mvn is None:
                    both("[jmr] ✗ Nie znaleziono Mavena")
                    return False
                cmd = [*mvn.command, "-B", "install", *self.ctx.config.library_build_args]
                env = java_env(java)
                for attempt in range(5):
                    both(f"[jmr]   $ {' '.join(cmd)}  (JDK {java.major if java else '?'}, {build_dir})")
                    missing: list[Coord] = []

                    def on_line(line: str) -> None:
                        both(f"  {line}")
                        missing.extend(parse_missing(line))

                    code = run_streaming(cmd, build_dir, env, on_line, holder)
                    if code == 0:
                        both(f"[jmr] ✓ Zainstalowano {project.name} {version} w lokalnym repo Mavena")
                        self.failed.pop(f"{project.name}:{version}", None)
                        return True
                    own = project.own_coords()
                    missing = [c for c in missing if c.ga not in own]
                    if not missing:
                        break
                    both(f"[jmr]   Brakuje: {', '.join(map(str, missing))}")
                    errs = self.ensure(missing, log, holder, depth + 1)
                    if errs:
                        for e in errs:
                            both(f"[jmr] ✗ {e}")
                        break
                both(f"[jmr] ✗ Build biblioteki {project.name} {version} nie powiódł się")
                self.failed[f"{project.name}:{version}"] = "build"
                return False
            except Cancelled:
                raise
            finally:
                if cleanup is not None and top is not None:
                    git(top, "worktree", "remove", "--force", str(cleanup), timeout=60)
                    shutil.rmtree(cleanup.parent, ignore_errors=True)
                    git(top, "worktree", "prune", timeout=30)

    def install_in_place(self, project, log: LogFn, holder=None) -> bool:
        from .proc import run_streaming
        from .toolchain import java_env, maven_for_project, pick_java

        with self.lock:
            major = project.java_version() or self.ctx.config.default_java
            java, warn = pick_java(self.ctx.javas, major, self.ctx.config.java_homes)
            if warn:
                log(f"[jmr] {warn}")
            mvn = maven_for_project(project.root, self.ctx.maven)
            if mvn is None:
                log("[jmr] ✗ Nie znaleziono Mavena")
                return False
            cmd = [*mvn.command, "-B", "install", *self.ctx.config.library_build_args]
            for attempt in range(4):
                log(f"[jmr] $ {' '.join(cmd)}  (JDK {java.major if java else '?'}, {project.root})")
                missing: list[Coord] = []

                def on_line(line: str) -> None:
                    log(line)
                    missing.extend(parse_missing(line))

                if run_streaming(cmd, project.root, java_env(java), on_line, holder) == 0:
                    log(f"[jmr] ✓ Zainstalowano {project.name}")
                    return True
                own = project.own_coords()
                missing = [c for c in missing if c.ga not in own]
                if not missing:
                    break
                errs = self.ensure(missing, log, holder, 1)
                if errs:
                    for e in errs:
                        log(f"[jmr] ✗ {e}")
                    break
            log(f"[jmr] ✗ Build {project.name} nie powiódł się")
            return False
