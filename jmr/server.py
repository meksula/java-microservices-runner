from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any, Callable, TextIO

from . import __version__
from .proc import LogBuffer
from .runner import BUILDING, FAILED, STOPPED, Context, ServiceRunner
from .settings import RunSettings, SettingsError, skips_tests
from .toolchain import pick_java
from .workspace import available_profiles

PROTOCOL = 1
COMMANDS = {"configure", "start", "stop", "restart", "build", "test", "clear", "start_all", "stop_all", "ping", "quit"}


class LibState:
    def __init__(self) -> None:
        self.state = STOPPED
        self.message = ""


class Server:
    """Headless JMR: JSON lines on stdin (commands) and stdout (events). Used by the macOS app."""

    def __init__(self, ctx: Context, out: TextIO, tick: float = 0.2) -> None:
        self.ctx = ctx
        self.out = out
        self.tick = tick
        self.out_lock = threading.Lock()
        self.runners: dict[str, ServiceRunner] = {s.name: ServiceRunner(s, ctx) for s in ctx.workspace.services}
        self.libs: dict[str, LibState] = {p.name: LibState() for p in ctx.workspace.libraries}
        self.shown: dict[str, tuple[int, int]] = {}
        self.last_entries: list[dict] | None = None
        self.stopping = threading.Event()
        self.planned: dict[int, tuple[str | None, str | None]] = {}
        self.profile_cache: dict[str, list[str]] = {}

    def planned_java(self, major: int | None) -> tuple[str | None, str | None]:
        major = major or self.ctx.config.default_java
        if major not in self.planned:
            java, warn = pick_java(self.ctx.javas, major, self.ctx.config.java_homes)
            self.planned[major] = (str(java.home) if java else None, warn)
        return self.planned[major]

    def emit(self, event: dict[str, Any]) -> None:
        data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        with self.out_lock:
            try:
                self.out.write(data + "\n")
                self.out.flush()
            except (OSError, ValueError):
                self.stopping.set()

    def keys(self) -> list[str]:
        return [f"svc:{n}" for n in self.runners] + [f"lib:{n}" for n in self.libs] + ["jmr"]

    def buffer(self, key: str) -> LogBuffer:
        if key.startswith("svc:"):
            return self.runners[key[4:]].log
        if key.startswith("lib:"):
            buf = self.ctx.library_logs.get(key[4:])
            if buf is None:
                buf = self.ctx.library_logs[key[4:]] = LogBuffer()
            return buf
        return self.ctx.system_log

    def entry(self, key: str) -> dict[str, Any]:
        if key.startswith("svc:"):
            r = self.runners[key[4:]]
            home, warn = (str(r.java.home), None) if r.java else self.planned_java(r.java_major())
            return {
                "key": key,
                "kind": "service",
                "name": r.name,
                "state": r.state,
                "message": r.message,
                "ports": list(r.ports),
                "expectedPort": r.expected_port,
                "java": r.java_major(),
                "javaHome": home,
                "javaWarning": warn,
                "dir": str(r.service.dir),
                "logFile": str(r.log.file) if r.log.file else None,
                "coord": str(r.service.module.coord),
                "availableProfiles": self.profiles_for(r),
                "settings": r.settings.to_json(),
                "tests": r.tests.to_json() if r.tests and r.tests.seen else None,
                "effective": {
                    "profiles": r.profiles,
                    "tomlProfiles": r.cfg.profiles,
                    "jvmArgs": r.jvm_args(),
                    "args": r.program_args(),
                    "buildArgs": r.build_args(),
                    "skipTests": skips_tests(r.build_args()),
                    "testArgs": r.test_args(),
                },
            }
        if key.startswith("lib:"):
            name = key[4:]
            st = self.libs[name]
            p = self.ctx.workspace.project_by_name(name)
            buf = self.ctx.library_logs.get(name)
            major = p.java_version() if p else None
            home, warn = self.planned_java(major)
            return {
                "key": key,
                "kind": "library",
                "name": name,
                "state": st.state,
                "message": st.message,
                "ports": [],
                "expectedPort": None,
                "java": major,
                "javaHome": home,
                "javaWarning": warn,
                "dir": str(p.root) if p else None,
                "logFile": str(buf.file) if buf and buf.file else None,
                "coord": str(p.root_pom.coord) if p else None,
            }
        return {
            "key": key,
            "kind": "system",
            "name": "JMR",
            "state": STOPPED,
            "message": "",
            "ports": [],
            "expectedPort": None,
            "java": None,
            "javaHome": None,
            "javaWarning": None,
            "dir": str(self.ctx.root),
            "logFile": str(self.ctx.system_log.file) if self.ctx.system_log.file else None,
            "coord": None,
        }

    def profiles_for(self, r: ServiceRunner) -> list[str]:
        if r.name not in self.profile_cache:
            self.profile_cache[r.name] = available_profiles(r.service.dir)
        return self.profile_cache[r.name]

    def configure(self, r: ServiceRunner, data: object) -> None:
        if not isinstance(data, dict):
            raise SettingsError("settings: oczekiwano obiektu")
        settings = RunSettings.from_json(data)
        self.ctx.settings.set(r.name, settings)
        self.profile_cache.pop(r.name, None)
        parts = []
        if settings.profiles or r.cfg.profiles:
            parts.append(f"profile: {r.profiles}")
        if settings.memory_args() or settings.jvm_args:
            parts.append(" ".join(settings.memory_args() + settings.jvm_args))
        parts.append("bez testów" if skips_tests(r.build_args()) else "z testami")
        r.log.write(f"[jmr] Ustawienia zapisane: {', '.join(parts)}")
        hint = " Zastosują się po restarcie." if r.active else ""
        self.notice(f"Zapisano ustawienia {r.name}.{hint}")

    def hello(self) -> dict[str, Any]:
        return {
            "type": "hello",
            "protocol": PROTOCOL,
            "version": __version__,
            "root": str(self.ctx.root),
            "maven": str(self.ctx.maven) if self.ctx.maven else None,
            "localRepo": str(self.ctx.local_repo),
            "javas": [
                {"major": j.major, "version": j.version, "home": str(j.home), "source": j.source}
                for j in self.ctx.javas
            ],
            "errors": list(self.ctx.workspace.errors) + list(self.ctx.config.warnings),
            "entries": [self.entry(k) for k in self.keys()],
        }

    def flush(self) -> None:
        entries = [self.entry(k) for k in self.keys()]
        if entries != self.last_entries:
            self.last_entries = entries
            self.emit({"type": "entries", "entries": entries})
        for key in self.keys():
            buf = self.buffer(key)
            seen = self.shown.get(key, (0, -1))
            lines, total, reset = buf.since(*seen)
            self.shown[key] = (total, buf.generation)
            if lines or (reset and seen[1] != -1):
                self.emit({"type": "log", "key": key, "lines": lines, "reset": reset})

    def notice(self, text: str, level: str = "info") -> None:
        self.emit({"type": "notice", "level": level, "text": text})

    def _runner(self, key: str | None) -> ServiceRunner | None:
        if key and key.startswith("svc:"):
            return self.runners.get(key[4:])
        return None

    def build_library(self, name: str) -> None:
        st = self.libs.get(name)
        project = self.ctx.workspace.project_by_name(name)
        if st is None or project is None or st.state == BUILDING:
            return
        buf = self.buffer(f"lib:{name}")
        st.state = BUILDING
        st.message = ""

        def go() -> None:
            try:
                ok = self.ctx.builder.install_in_place(project, buf.write)
            except Exception as e:
                buf.write(f"[jmr] ✗ {e!r}")
                ok = False
            st.state = STOPPED if ok else FAILED
            st.message = "ok" if ok else "błąd"

        threading.Thread(target=go, daemon=True).start()

    def handle(self, msg: dict[str, Any]) -> None:
        cmd = msg.get("cmd")
        key = msg.get("key")
        if cmd not in COMMANDS:
            self.notice(f"Nieznana komenda: {cmd!r}", "error")
            return
        r = self._runner(key)
        if cmd == "configure":
            if r is None:
                self.notice(f"Ustawienia można zmieniać tylko dla serwisów ({key})", "error")
                return
            try:
                self.configure(r, msg.get("settings"))
            except SettingsError as e:
                self.notice(str(e), "error")
        elif cmd == "start" and r:
            if not r.start(build=bool(msg.get("build", True))):
                self.notice(f"{r.name} już działa", "warning")
        elif cmd == "stop" and r:
            r.stop()
        elif cmd == "restart" and r:
            r.restart(build=bool(msg.get("build", True)))
        elif cmd == "build":
            if r:
                if not r.build_only():
                    self.notice(f"{r.name} jest aktywny, najpierw go zatrzymaj", "warning")
            elif key and key.startswith("lib:"):
                self.build_library(key[4:])
        elif cmd == "test":
            if r is None:
                self.notice(f"Testy można uruchomić tylko dla serwisów ({key})", "error")
            elif not r.run_tests():
                self.notice(f"{r.name} jest aktywny, najpierw go zatrzymaj", "warning")
        elif cmd == "clear" and key:
            if key == "jmr" or key[4:] in self.runners or key[4:] in self.libs:
                self.buffer(key).clear()
        elif cmd == "start_all":
            for x in self.runners.values():
                if not x.active:
                    x.start(build=bool(msg.get("build", True)))
        elif cmd == "stop_all":
            for x in self.runners.values():
                x.stop()
        elif cmd == "ping":
            self.emit({"type": "pong"})
        elif cmd == "quit":
            self.stopping.set()

    def read_commands(self, inp: TextIO) -> None:
        for raw in inp:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise ValueError("oczekiwano obiektu JSON")
            except ValueError as e:
                self.notice(f"Niepoprawna komenda: {e}", "error")
                continue
            try:
                self.handle(msg)
            except Exception as e:
                self.notice(f"Błąd komendy {msg.get('cmd')}: {e!r}", "error")
            if self.stopping.is_set():
                return
        self.stopping.set()

    def shutdown(self, timeout: float = 30) -> None:
        active = [r for r in self.runners.values() if r.active]
        threads = [threading.Thread(target=r.stop, kwargs={"wait": True}, daemon=True) for r in active]
        for t in threads:
            t.start()
        deadline = time.time() + timeout
        for t in threads:
            t.join(timeout=max(0.1, deadline - time.time()))
        for r in active:
            if r.active:
                r.kill_now()

    def serve(self, inp: TextIO, on_ready: Callable[[], None] | None = None) -> int:
        for line in self.ctx.describe():
            self.ctx.system_log.write(line)
        hello = self.hello()
        self.emit(hello)
        self.last_entries = hello["entries"]
        self.flush()
        if on_ready:
            on_ready()
        reader = threading.Thread(target=self.read_commands, args=(inp,), daemon=True, name="jmr-stdin")
        reader.start()
        try:
            while not self.stopping.wait(self.tick):
                self.flush()
        except KeyboardInterrupt:
            pass
        self.notice("Zatrzymuję serwisy…")
        self.flush()
        self.shutdown()
        self.flush()
        self.emit({"type": "bye"})
        return 0


def run(ctx: Context) -> int:
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
    sys.stdout.flush()
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    return Server(ctx, out).serve(sys.stdin)
