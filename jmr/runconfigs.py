"""IntelliJ run configurations (.run/*.run.xml, .idea/runConfigurations/*.xml) as default Spring profiles."""

from __future__ import annotations

import re
import shlex
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

RUN_TYPES = ("SpringBootApplicationConfigurationType", "Application")
_PROFILE_FLAGS = re.compile(r"^(?:-D|--)spring\.profiles\.active=(.*)$")


@dataclass(frozen=True)
class RunConfig:
    name: str
    file: Path
    type: str
    module: str | None
    main_class: str | None
    profiles: str | None

    def describe(self, root: Path | None = None) -> str:
        path = self.file
        if root is not None:
            try:
                path = self.file.relative_to(root)
            except ValueError:
                pass
        return f"{self.name} ({path})"


def normalize_profiles(value: str | None) -> str | None:
    if not value:
        return None
    parts = [p.strip() for p in re.split(r"[,\s]+", value) if p.strip()]
    return ",".join(dict.fromkeys(parts)) or None


def _split(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _profiles_from_args(text: str | None) -> str | None:
    for arg in _split(text or ""):
        m = _PROFILE_FLAGS.match(arg)
        if m:
            return normalize_profiles(m.group(1))
    return None


def parse_file(path: Path) -> list[RunConfig]:
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    nodes = [root] if root.tag == "configuration" else root.iter("configuration")
    out = []
    for c in nodes:
        ctype = c.get("type") or ""
        if ctype not in RUN_TYPES or c.get("default") == "true" or c.get("temporary") == "true":
            continue
        opts = {o.get("name"): o.get("value") for o in c.findall("option") if o.get("name")}
        envs = {e.get("name"): e.get("value") for e in c.iter("env") if e.get("name")}
        module = c.find("module")
        profiles = (
            normalize_profiles(opts.get("ACTIVE_PROFILES"))
            or _profiles_from_args(opts.get("VM_PARAMETERS"))
            or _profiles_from_args(opts.get("PROGRAM_PARAMETERS"))
            or normalize_profiles(envs.get("SPRING_PROFILES_ACTIVE"))
        )
        out.append(RunConfig(
            name=c.get("name") or path.stem,
            file=path,
            type=ctype,
            module=module.get("name") if module is not None else None,
            main_class=opts.get("SPRING_BOOT_MAIN_CLASS") or opts.get("MAIN_CLASS_NAME"),
            profiles=profiles,
        ))
    return out


def config_files(directory: Path) -> list[Path]:
    files: list[Path] = []
    for sub in (directory / ".run", directory / ".idea" / "runConfigurations"):
        try:
            files += sorted(p for p in sub.iterdir() if p.suffix == ".xml" and p.is_file())
        except OSError:
            continue
    return files


def _has_class(module_dir: Path, main_class: str) -> bool:
    rel = main_class.replace(".", "/")
    src = module_dir / "src" / "main"
    return any((src / base / f"{rel}{ext}").is_file() for base in ("java", "kotlin") for ext in (".java", ".kt"))


def matches(cfg: RunConfig, module_dir: Path, artifact_id: str) -> bool:
    if cfg.module:
        names = {artifact_id, module_dir.name}
        if cfg.module in names or any(cfg.module.endswith("." + n) for n in names):
            return True
    return bool(cfg.main_class) and _has_class(module_dir, cfg.main_class)


def find_for_service(module_dir: Path, artifact_id: str, project_root: Path, workspace_root: Path,
                     only_service: bool) -> RunConfig | None:
    """Best run configuration with profiles for a service module, or None.

    Looks in the module, its project and the workspace root. A configuration counts when its IntelliJ module
    or main class points at the service; in a project with a single service, the project's own
    configurations count even without that.
    """
    dirs = list(dict.fromkeys([module_dir, project_root, workspace_root]))
    loose = {module_dir, project_root} if only_service else {module_dir}
    fallback = None
    for d in dirs:
        for f in config_files(d):
            for cfg in parse_file(f):
                if not cfg.profiles:
                    continue
                if matches(cfg, module_dir, artifact_id):
                    return cfg
                if fallback is None and d in loose and cfg.type == "SpringBootApplicationConfigurationType":
                    fallback = cfg
    return fallback
