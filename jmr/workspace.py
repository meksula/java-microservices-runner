from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .pom import Coord, Pom
from .runconfigs import RunConfig, all_for_service, find_for_service

VARIANT_SEP = "@"
SKIP_DIRS = {"target", "node_modules", "build", "out", "src", ".git", ".idea", ".mvn", ".jmr"}


@dataclass
class Module:
    pom: Pom
    rel: str

    @property
    def dir(self) -> Path:
        return self.pom.dir

    @property
    def coord(self) -> Coord:
        return self.pom.coord


@dataclass
class Project:
    root: Path
    name: str
    modules: list[Module]

    @property
    def root_pom(self) -> Pom:
        return self.modules[0].pom

    def java_version(self) -> int | None:
        for m in self.modules:
            v = m.pom.java_version()
            if v:
                return v
        return None

    def own_coords(self) -> set[tuple[str | None, str]]:
        return {m.coord.ga for m in self.modules}


@dataclass
class Service:
    name: str
    project: Project
    module: Module
    config_port: int | None = None
    run_config: RunConfig | None = None
    base: str = ""
    variant: str | None = None

    def __post_init__(self) -> None:
        self.base = self.base or self.name

    @property
    def dir(self) -> Path:
        return self.module.dir

    @property
    def run_profiles(self) -> str | None:
        return self.run_config.profiles if self.run_config else None

    @property
    def label(self) -> str:
        """The variant's configuration name, or the service name."""
        return self.variant or self.name


@dataclass
class Workspace:
    root: Path
    projects: list[Project] = field(default_factory=list)
    services: list[Service] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    index: dict[tuple[str | None, str], tuple[Project, Module]] = field(default_factory=dict)

    @property
    def libraries(self) -> list[Project]:
        svc_projects = {id(s.project) for s in self.services}
        return [p for p in self.projects if id(p) not in svc_projects]

    def find_artifact(self, group_id: str | None, artifact_id: str) -> tuple[Project, Module] | None:
        hit = self.index.get((group_id, artifact_id))
        if hit:
            return hit
        cands = [v for (g, a), v in self.index.items() if a == artifact_id]
        return cands[0] if len(cands) == 1 else None

    def project_by_name(self, name: str) -> Project | None:
        return next((p for p in self.projects if p.name == name), None)

    def service_by_name(self, name: str) -> Service | None:
        return next((s for s in self.services if s.name == name), None)

    def variants_of(self, base: str) -> list[Service]:
        return [s for s in self.services if s.base == base and s.variant is not None]


def _find_project_dirs(root: Path, depth: int) -> list[Path]:
    out: list[Path] = []

    def walk(d: Path, level: int) -> None:
        try:
            entries = sorted(d.iterdir())
        except OSError:
            return
        for e in entries:
            if not e.is_dir() or e.name.startswith(".") or e.name in SKIP_DIRS:
                continue
            if (e / "pom.xml").is_file():
                out.append(e)
            elif level < depth:
                walk(e, level + 1)

    if (root / "pom.xml").is_file():
        sub: list[Path] = []
        walk(root, 1)
        root_pom = None
        try:
            root_pom = Pom.parse(root / "pom.xml", link_parent=False)
        except (ET.ParseError, OSError):
            pass
        module_dirs = {(root / m).resolve() for m in (root_pom.modules if root_pom else [])}
        sub = [p for p in out if p.resolve() not in module_dirs]
        return [root] + sub
    walk(root, 1)
    return out


def load_modules(root: Path, errors: list[str]) -> list[Module]:
    mods: list[Module] = []
    seen: set[Path] = set()

    def load(pom_path: Path) -> None:
        key = pom_path.resolve()
        if key in seen or not pom_path.is_file():
            return
        seen.add(key)
        try:
            pom = Pom.parse(pom_path)
        except (ET.ParseError, OSError) as e:
            errors.append(f"{pom_path}: {e}")
            return
        rel = os.path.relpath(pom_path.parent, root)
        mods.append(Module(pom, "" if rel == "." else rel.replace(os.sep, "/")))
        for m in pom.modules:
            p = pom_path.parent / m
            load(p / "pom.xml" if p.is_dir() else p)

    load(root / "pom.xml")
    return mods


_PACKAGE = re.compile(r"^\s*package\s+([\w.]+)", re.M)


def spring_boot_main_class(module_dir: Path) -> str | None:
    src = module_dir / "src" / "main"
    if not src.is_dir():
        return None
    for base in ("java", "kotlin"):
        d = src / base
        if not d.is_dir():
            continue
        for dirpath, _dirs, files in os.walk(d):
            for f in sorted(files):
                if not f.endswith((".java", ".kt")):
                    continue
                p = Path(dirpath) / f
                try:
                    if p.stat().st_size > 300_000:
                        continue
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "@SpringBootApplication" not in text:
                    continue
                m = _PACKAGE.search(text)
                cls = p.stem + ("Kt" if f.endswith(".kt") and "\nfun main" in text else "")
                return f"{m.group(1)}.{cls}" if m else cls
    return None


def has_spring_boot_main(module_dir: Path) -> bool:
    return spring_boot_main_class(module_dir) is not None


def is_service_module(m: Module) -> bool:
    if m.pom.packaging not in ("jar", "war"):
        return False
    if has_spring_boot_main(m.dir):
        return True
    return m.pom.has_plugin("spring-boot-maven-plugin") and (m.dir / "src" / "main").is_dir()


def configured_port(module_dir: Path, profiles: str | None = None) -> int | None:
    res = module_dir / "src" / "main" / "resources"
    names = []
    for prof in reversed([p.strip() for p in (profiles or "").split(",") if p.strip()]):
        names += [f"application-{prof}.properties", f"application-{prof}.yml", f"application-{prof}.yaml"]
    names += ["application.properties", "application.yml", "application.yaml", "bootstrap.yml", "bootstrap.properties"]
    for n in names:
        p = res / n
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        port = _port_from_properties(text) if n.endswith(".properties") else _port_from_yaml(text)
        if port:
            return port
    return None


def _config_files(module_dir: Path, profiles: str | None) -> list[Path]:
    res = module_dir / "src" / "main" / "resources"
    names = []
    for prof in reversed([p.strip() for p in (profiles or "").split(",") if p.strip()]):
        names += [f"application-{prof}.properties", f"application-{prof}.yml", f"application-{prof}.yaml"]
    names += ["application.properties", "application.yml", "application.yaml", "bootstrap.yml", "bootstrap.properties"]
    return [res / n for n in names if (res / n).is_file()]


def _yaml_flat(text: str):
    """(dotted.key, value) pairs of a simple YAML file (nested maps, comments, '---' documents)."""
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("- "):
            continue
        if stripped == "---":
            stack = []
            continue
        m = re.match(r"^([\w.\-\[\]\"']+)\s*:(?:\s+(.*))?$", stripped)
        if not m:
            continue
        indent = len(line) - len(line.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        key = ".".join([k for _, k in stack] + [m.group(1).strip("\"'")])
        value = (m.group(2) or "").strip().strip("\"'")
        if value:
            yield key, value
        else:
            stack.append((indent, m.group(1).strip("\"'")))


def config_value(module_dir: Path, key: str, profiles: str | None = None) -> str | None:
    """First value of a Spring property (e.g. management.server.port) in the active profiles, then base files."""
    norm = key.lower().replace("-", "")
    for p in _config_files(module_dir, profiles):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if p.suffix == ".properties":
            pairs = []
            for line in text.splitlines():
                m = re.match(r"^\s*([\w.\-\[\]]+)\s*[=:]\s*(.*?)\s*$", line)
                if m and not line.lstrip().startswith(("#", "!")):
                    pairs.append((m.group(1), m.group(2)))
        else:
            pairs = list(_yaml_flat(text))
        for k, v in pairs:
            if k.lower().replace("-", "") == norm:
                return v
    return None


def available_profiles(module_dir: Path) -> list[str]:
    res = module_dir / "src" / "main" / "resources"
    found: set[str] = set()
    try:
        for p in res.iterdir():
            m = re.match(r"^(?:application|bootstrap)-(.+)\.(?:properties|ya?ml)$", p.name)
            if m:
                found.add(m.group(1))
            elif p.name in ("application.yml", "application.yaml"):
                found.update(_yaml_profile_docs(p))
    except OSError:
        pass
    return sorted(found)


def _yaml_profile_docs(path: Path) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return set()
    out: set[str] = set()
    for m in re.finditer(r"^\s*(?:[\w.]*\.)?(?:on-profile|profiles)\s*:\s*[\"']?([\w.,\- !&|]+?)[\"']?\s*$", text, re.M):
        for part in re.split(r"[,&|\s]+", m.group(1)):
            part = part.strip().lstrip("!")
            if part and part not in ("active", "include", "group"):
                out.add(part)
    return out


def _port_value(v: str) -> int | None:
    v = v.strip().strip("'\"")
    m = re.match(r"^\$\{[^:}]+:(\d+)\}$", v)
    if m:
        return int(m.group(1))
    return int(v) if v.isdigit() else None


def _port_from_properties(text: str) -> int | None:
    for line in text.splitlines():
        m = re.match(r"^\s*server\.port\s*[=:]\s*(.+?)\s*$", line)
        if m:
            return _port_value(m.group(1))
    return None


def _port_from_yaml(text: str) -> int | None:
    server_indent = None
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.strip() == "---":
            server_indent = None
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        m = re.match(r"^server\.port\s*:\s*(.+)$", stripped)
        if m and indent == 0:
            return _port_value(m.group(1))
        if stripped == "server:":
            server_indent = indent
            continue
        if server_indent is not None:
            if indent <= server_indent:
                server_indent = None
                continue
            m = re.match(r"^port\s*:\s*(.+)$", stripped)
            if m:
                return _port_value(m.group(1))
    return None


def scan(root: Path, config: Config) -> Workspace:
    root = root.resolve()
    ws = Workspace(root=root)
    for d in _find_project_dirs(root, config.scan_depth):
        mods = load_modules(d, ws.errors)
        if not mods:
            continue
        ws.projects.append(Project(root=d, name=d.name, modules=mods))
    for p in ws.projects:
        for m in p.modules:
            ws.index.setdefault(m.coord.ga, (p, m))
    for p in ws.projects:
        svc_mods = [m for m in p.modules if is_service_module(m)]
        for m in svc_mods:
            name = p.name if len(svc_mods) == 1 else f"{p.name}/{m.pom.artifact_id}"
            cfg = config.service(name)
            if cfg.skip:
                continue
            only = len(svc_mods) == 1
            runs = all_for_service(m.dir, m.pom.artifact_id, p.root, root, only) if config.run_variants else []
            if len(runs) >= 2:
                for run in runs:
                    vname = f"{name}{VARIANT_SEP}{run.name}"
                    vcfg = config.service(vname, base=name)
                    if vcfg.skip:
                        continue
                    profiles = vcfg.profiles or run.profiles
                    port = vcfg.port or run.port or configured_port(m.dir, profiles)
                    ws.services.append(Service(vname, p, m, port, run, base=name, variant=run.name))
                continue
            run = find_for_service(m.dir, m.pom.artifact_id, p.root, root, only)
            profiles = cfg.profiles or (run.profiles if run else None)
            ws.services.append(Service(name, p, m, cfg.port or configured_port(m.dir, profiles), run))
    return ws
