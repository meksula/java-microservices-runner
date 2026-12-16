from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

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
        return s

    def to_json(self) -> dict:
        d = asdict(self)
        return {"profiles": d["profiles"], "xms": d["xms"], "xmx": d["xmx"], "jvmArgs": d["jvm_args"],
                "args": d["args"], "skipTests": d["skip_tests"]}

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


def apply_skip_tests(build_args: list[str], skip: bool | None) -> list[str]:
    if skip is None:
        return list(build_args)
    out = [a for a in build_args if a not in _TEST_FLAGS]
    if skip:
        out.append("-DskipTests")
    return out


def skips_tests(build_args: list[str]) -> bool:
    return any(a in _TEST_FLAGS for a in build_args)


class SettingsStore:
    def __init__(self, root: Path, persist: bool = True) -> None:
        self.path = root / SETTINGS_FILE
        self.persist = persist
        self.services: dict[str, RunSettings] = {}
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
            except (OSError, ValueError, AttributeError) as e:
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

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"services": {n: s.to_json() for n, s in sorted(self.services.items())}}
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, self.path)
