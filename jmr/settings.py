from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .private import state_dir

SETTINGS_FILE = Path(".jmr") / "settings.json"
_MEM = re.compile(r"^\d+[kKmMgGtT]?$")
_TEST_FLAGS = ("-DskipTests", "-Dmaven.test.skip=true", "-DskipTests=true", "-Dmaven.test.skip")


class SettingsError(ValueError):
    pass


@dataclass
class RunSettings:
    """Per-service options set from the macOS app; override jmr.toml, stored in <dir>/.jmr/settings.json."""

    profiles: str | None = None
    xms: str | None = None
    xmx: str | None = None
    jvm_args: list[str] = field(default_factory=list)
    args: list[str] = field(default_factory=list)
    skip_tests: bool | None = None
    local_only: bool | None = None

    @classmethod
    def from_json(cls, data: dict) -> "RunSettings":
        def text(name: str) -> str | None:
            v = data.get(name)
            if v is None:
                return None
            if not isinstance(v, str):
                raise SettingsError(f"{name}: oczekiwano tekstu")
            v = v.strip()
            return v or None

        def args(name: str) -> list[str]:
            v = data.get(name) or []
            if isinstance(v, str):
                return split_args(v)
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise SettingsError(f"{name}: oczekiwano listy tekstów")
            return [x for x in (s.strip() for s in v) if x]

        s = cls(
            profiles=text("profiles"),
            xms=text("xms"),
            xmx=text("xmx"),
            jvm_args=args("jvmArgs"),
            args=args("args"),
            skip_tests=data.get("skipTests"),
            local_only=data.get("localOnly"),
        )
        if s.profiles:
            s.profiles = ",".join(p.strip() for p in s.profiles.split(",") if p.strip()) or None
        for name in ("xms", "xmx"):
            v = getattr(s, name)
            if v is not None:
                v = v.removeprefix(f"-X{name[1:]}").removeprefix(f"-{name}")
                if not _MEM.match(v):
                    raise SettingsError(f"{name.capitalize()}: niepoprawna wartość '{v}' (np. 512M, 2G)")
                setattr(s, name, v.upper() if v[-1].isalpha() else v)
        if s.skip_tests is not None and not isinstance(s.skip_tests, bool):
            raise SettingsError("skipTests: oczekiwano true/false")
        if s.local_only is not None and not isinstance(s.local_only, bool):
            raise SettingsError("localOnly: oczekiwano true/false")
        return s

    def to_json(self) -> dict:
        d = asdict(self)
        return {"profiles": d["profiles"], "xms": d["xms"], "xmx": d["xmx"], "jvmArgs": d["jvm_args"],
                "args": d["args"], "skipTests": d["skip_tests"], "localOnly": d["local_only"]}

    @property
    def empty(self) -> bool:
        return self == RunSettings()

    def memory_args(self) -> list[str]:
        out = []
        if self.xms:
            out.append(f"-Xms{self.xms}")
        if self.xmx:
            out.append(f"-Xmx{self.xmx}")
        return out


def split_args(text: str) -> list[str]:
    import shlex

    try:
        return shlex.split(text)
    except ValueError as e:
        raise SettingsError(f"Niepoprawne argumenty: {e}") from e


LOOPBACK = "127.0.0.1"


def _arg_value(args: list[str], key: str) -> str | None:
    for a in reversed(args):
        for prefix in (f"-D{key}=", f"--{key}="):
            if a.startswith(prefix):
                return a[len(prefix):]
    return None


def separate_management_port(jvm_args: list[str], program_args: list[str], env: dict[str, str],
                             configured: str | None = None, server_port: int | None = None) -> bool:
    """True when actuator runs on its own port; only then Spring accepts management.server.address."""
    args = [*jvm_args, *program_args]
    value = _arg_value(args, "management.server.port") or env.get("MANAGEMENT_SERVER_PORT") or configured
    if value is None or value.strip() in ("", "-1"):
        return False
    server = _arg_value(args, "server.port") or env.get("SERVER_PORT") or (str(server_port) if server_port else None)
    return not (server is not None and value.strip() == server.strip())


def bind_args(local_only: bool, jvm_args: list[str], program_args: list[str], env: dict[str, str],
              management_port: bool = False) -> list[str]:
    """-Dserver.address=127.0.0.1 (plus the actuator port when it is separate), unless the user chose an address."""
    if not local_only:
        return []
    given = " ".join([*jvm_args, *program_args])
    if "server.address=" in given.replace("management.server.address=", "") or env.get("SERVER_ADDRESS"):
        return []
    out = [f"-Dserver.address={LOOPBACK}"]
    if management_port and "management.server.address=" not in given and not env.get("MANAGEMENT_SERVER_ADDRESS"):
        out.append(f"-Dmanagement.server.address={LOOPBACK}")
    return out


def apply_skip_tests(build_args: list[str], skip: bool | None) -> list[str]:
    if skip is None:
        return list(build_args)
    out = [a for a in build_args if a not in _TEST_FLAGS]
    if skip:
        out.append("-DskipTests")
    return out


def skips_tests(build_args: list[str]) -> bool:
    return any(a in _TEST_FLAGS for a in build_args)


GROUP_NAME_MAX = 60


def group_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SettingsError("Nazwa grupy nie może być pusta")
    name = " ".join(value.split())
    if len(name) > GROUP_NAME_MAX:
        raise SettingsError(f"Nazwa grupy jest za długa (max {GROUP_NAME_MAX} znaków)")
    return name


def group_members(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise SettingsError("services: oczekiwano listy nazw serwisów")
    out: list[str] = []
    for x in (v.strip() for v in value):
        if x and x not in out:
            out.append(x)
    return out


class SettingsStore:
    """<dir>/.jmr/settings.json: per-service run settings and named groups of services."""

    def __init__(self, root: Path, persist: bool = True) -> None:
        self.path = root / SETTINGS_FILE
        self.persist = persist
        self.services: dict[str, RunSettings] = {}
        self.groups: dict[str, list[str]] = {}
        self.warnings: list[str] = []
        self.lock = threading.Lock()
        if persist and self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for name, s in (data.get("services") or {}).items():
                    try:
                        self.services[name] = RunSettings.from_json(s)
                    except SettingsError as e:
                        self.warnings.append(f"{self.path}: {name}: {e}")
                raw = data.get("groups") or []
                if isinstance(raw, dict):
                    raw = [{"name": k, "services": v} for k, v in raw.items()]
                for g in raw:
                    try:
                        name = group_name(g.get("name"))
                        if name in self.groups:
                            raise SettingsError("powtórzona nazwa grupy")
                        self.groups[name] = group_members(g.get("services"))
                    except (SettingsError, AttributeError) as e:
                        self.warnings.append(f"{self.path}: grupa {g!r}: {e}")
            except (OSError, ValueError, AttributeError, TypeError) as e:
                self.warnings.append(f"Nie mogę wczytać {self.path}: {e}")

    def get(self, name: str) -> RunSettings:
        return self.services.get(name) or RunSettings()

    def set(self, name: str, settings: RunSettings) -> None:
        with self.lock:
            if settings.empty:
                self.services.pop(name, None)
            else:
                self.services[name] = settings
            if self.persist:
                self._save()

    def groups_of(self, service: str) -> list[str]:
        return [g for g, members in self.groups.items() if service in members]

    def save_group(self, name: object, services: object, old_name: object = None) -> str:
        """Creates or updates a group; old_name renames it in place (keeps its position in the list)."""
        name = group_name(name)
        members = group_members(services)
        old = group_name(old_name) if old_name else None
        with self.lock:
            if old is not None and old not in self.groups:
                raise SettingsError(f"Nie ma grupy '{old}'")
            if name in self.groups and name != (old or name):
                raise SettingsError(f"Grupa '{name}' już istnieje")
            if old is not None and old != name:
                self.groups = {(name if k == old else k): v for k, v in self.groups.items()}
            self.groups[name] = members
            if self.persist:
                self._save()
        return name

    def delete_group(self, name: object) -> bool:
        name = group_name(name)
        with self.lock:
            if self.groups.pop(name, None) is None:
                return False
            if self.persist:
                self._save()
        return True

    def set_membership(self, service: str, groups: list[str]) -> None:
        """Puts the service in exactly the given groups (creating missing ones), keeping member order."""
        wanted = [group_name(g) for g in groups]
        with self.lock:
            for g in wanted:
                self.groups.setdefault(g, [])
            for g, members in self.groups.items():
                if g in wanted and service not in members:
                    members.append(service)
                elif g not in wanted and service in members:
                    members.remove(service)
            if self.persist:
                self._save()

    def _save(self) -> None:
        state_dir(self.path.parent.parent)
        data: dict = {"services": {n: s.to_json() for n, s in sorted(self.services.items())}}
        if self.groups:
            data["groups"] = [{"name": n, "services": list(m)} for n, m in self.groups.items()]
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, self.path)
