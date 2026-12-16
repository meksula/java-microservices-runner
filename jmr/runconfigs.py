"""IntelliJ run configurations (.run/*.run.xml, .idea/runConfigurations/*.xml).

A single matching configuration only gives a service its default Spring profiles. When a service has several,
each becomes a separate runnable variant with its own VM options, program arguments, environment and port.
"""

from __future__ import annotations

import os
import re
import shlex
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

RUN_TYPES = ("SpringBootApplicationConfigurationType", "Application")
_PROFILE_FLAGS = re.compile(r"^(?:-D|--)spring\.profiles\.active=(.*)$")
_PORT_FLAGS = re.compile(r"^(?:-D|--)server\.port=(\d+)$")
_MACRO = re.compile(r"\$(PROJECT_DIR|MODULE_DIR|MODULE_WORKING_DIR|USER_HOME)\$")


@dataclass(frozen=True)
class RunConfig:
    name: str
    file: Path
    type: str
    module: str | None
    main_class: str | None
    profiles: str | None
    vm_args: tuple[str, ...] = ()
    program_args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    working_dir: str | None = None

    @property
    def project_dir(self) -> Path:
        """$PROJECT_DIR$: the directory holding .run/ or .idea/."""
        parent = self.file.parent
        return parent.parent.parent if parent.name == "runConfigurations" else parent.parent

    def expand(self, text: str, module_dir: Path) -> str:
        values = {"PROJECT_DIR": str(self.project_dir), "MODULE_DIR": str(module_dir),
                  "MODULE_WORKING_DIR": str(module_dir), "USER_HOME": os.path.expanduser("~")}
        return _MACRO.sub(lambda m: values[m.group(1)], text)

    def jvm_args(self, module_dir: Path) -> list[str]:
        """VM options without the profile flag (JMR passes profiles itself, so settings can override them)."""
        return [self.expand(a, module_dir) for a in self.vm_args if not _PROFILE_FLAGS.match(a)]

    def args(self, module_dir: Path) -> list[str]:
        return [self.expand(a, module_dir) for a in self.program_args if not _PROFILE_FLAGS.match(a)]

    def environment(self, module_dir: Path) -> dict[str, str]:
        return {k: self.expand(v, module_dir) for k, v in self.env if k != "SPRING_PROFILES_ACTIVE"}

    def cwd(self, module_dir: Path) -> Path | None:
        if not self.working_dir:
            return None
        p = Path(self.expand(self.working_dir, module_dir)).expanduser()
        if not p.is_absolute():
            p = self.project_dir / p
        return p if p.is_dir() else None

    @property
    def port(self) -> int | None:
        for arg in (*self.vm_args, *self.program_args):
            m = _PORT_FLAGS.match(arg)
            if m:
                return int(m.group(1))
        v = dict(self.env).get("SERVER_PORT", "")
        return int(v) if v.isdigit() else None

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
        vm = _split(opts.get("VM_PARAMETERS") or "")
        for p in c.iter("param"):
            popts = {o.get("name"): o.get("value") for o in p.findall("option")}
            if popts.get("name") and popts.get("enabled", "true") != "false":
                vm.append(f"-D{popts['name']}={popts.get('value') or ''}")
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
            vm_args=tuple(vm),
            program_args=tuple(_split(opts.get("PROGRAM_PARAMETERS") or "")),
            env=tuple((k, v or "") for k, v in envs.items()),
            working_dir=opts.get("WORKING_DIRECTORY") or None,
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


def all_for_service(module_dir: Path, artifact_id: str, project_root: Path, workspace_root: Path,
                    only_service: bool) -> list[RunConfig]:
    """Every run configuration of a service module, sorted by name (as IntelliJ lists them), one per name.

    Same matching as find_for_service, but configurations without profiles count too: they can still
    differ in VM options, arguments or environment.
    """
    dirs = list(dict.fromkeys([module_dir, project_root, workspace_root]))
    loose = {module_dir, project_root} if only_service else {module_dir}
    out: dict[str, RunConfig] = {}
    for d in dirs:
        for f in config_files(d):
            for cfg in parse_file(f):
                if cfg.name in out:
                    continue
                if matches(cfg, module_dir, artifact_id) or (
                        d in loose and cfg.type == "SpringBootApplicationConfigurationType"):
                    out[cfg.name] = cfg
    return sorted(out.values(), key=lambda c: c.name.casefold())
