from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None

CONFIG_NAME = "jmr.toml"
DEFAULT_JAVA = 21


@dataclass
class ServiceConfig:
    profiles: str | None = None
    jvm_args: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    java: int | None = None
    skip: bool = False
    port: int | None = None
    local_only: bool | None = None


@dataclass
class Config:
    java_homes: dict[int, str] = field(default_factory=dict)
    maven: str | None = None
    default_java: int = DEFAULT_JAVA
    build_args: list[str] = field(default_factory=lambda: ["-DskipTests"])
    library_build_args: list[str] = field(default_factory=lambda: ["-DskipTests"])
    skip_unchanged: bool = True
    jvm_args: list[str] = field(default_factory=list)
    git_fetch: bool = True
    local_only: bool = True
    git_jobs: int = 4
    scan_depth: int = 2
    run_variants: bool = True
    services: dict[str, ServiceConfig] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    path: Path | None = None

    def service(self, name: str, base: str | None = None) -> ServiceConfig:
        """Settings of a service. A run-configuration variant without its own section uses its service's,
        except profiles and port: those come from the run configuration."""
        own = self.services.get(name)
        if own is not None:
            return own
        if base and base != name and base in self.services:
            return replace(self.services[base], profiles=None, port=None)
        return ServiceConfig()


def load_config(root: Path) -> Config:
    cfg = Config()
    path = root / CONFIG_NAME
    if not path.is_file():
        return cfg
    cfg.path = path
    if tomllib is None:
        cfg.warnings.append("jmr.toml pominięty: potrzebny Python 3.11+ albo pakiet tomli")
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        cfg.warnings.append(f"Błąd w jmr.toml: {e}")
        return cfg
    java = data.get("java", {})
    for k, v in java.items():
        if k == "default":
            cfg.default_java = int(v)
        elif str(k).isdigit():
            cfg.java_homes[int(k)] = str(v)
    mvn = data.get("maven", {})
    cfg.maven = mvn.get("home") or mvn.get("path")
    if "build_args" in mvn:
        cfg.build_args = list(mvn["build_args"])
    if "library_build_args" in mvn:
        cfg.library_build_args = list(mvn["library_build_args"])
    cfg.skip_unchanged = bool(mvn.get("skip_unchanged", cfg.skip_unchanged))
    general = data.get("jmr", {})
    cfg.git_fetch = bool(general.get("git_fetch", cfg.git_fetch))
    cfg.local_only = bool(general.get("local_only", cfg.local_only))
    cfg.git_jobs = max(1, int(general.get("git_jobs", cfg.git_jobs)))
    cfg.scan_depth = int(general.get("scan_depth", cfg.scan_depth))
    cfg.run_variants = bool(general.get("run_configs", cfg.run_variants))
    cfg.jvm_args = list(general.get("jvm_args", []))
    for name, s in data.get("services", {}).items():
        cfg.services[name] = ServiceConfig(
            profiles=s.get("profiles"),
            jvm_args=list(s.get("jvm_args", [])),
            args=list(s.get("args", [])),
            env={str(k): str(v) for k, v in s.get("env", {}).items()},
            java=int(s["java"]) if "java" in s else None,
            skip=bool(s.get("skip", False)),
            port=int(s["port"]) if "port" in s else None,
            local_only=bool(s["local_only"]) if "local_only" in s else None,
        )
    return cfg
