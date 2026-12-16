from __future__ import annotations

import json
import os
import sys
import threading
import time
from typing import Any, Callable, TextIO

from . import __version__
from .external import ExternalWatch
from .groups import GroupView, start_all_targets
from .proc import LogBuffer
from .runner import BUILDING, FAILED, STOPPED, Context, ServiceRunner
from .settings import RunSettings, SettingsError, SettingsStore, skips_tests
from .toolchain import pick_java
from .vcs import FETCH, PULL, Repo, RepoSet, summarize
from .workspace import available_profiles

PROTOCOL = 1
COMMANDS = {"configure", "start", "stop", "restart", "build", "test", "clear", "start_all", "stop_all", "ping", "quit",
            "git_fetch", "git_pull", "git_status", "kill_external",
            "group_save", "group_delete", "group_start", "group_stop", "group_restart", "group_membership"}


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
        self.last_groups: list[dict] | None = None
        if ctx.settings is None:
            ctx.settings = SettingsStore(ctx.root, persist=False)
        self.stopping = threading.Event()
        self.planned: dict[int, tuple[str | None, str | None]] = {}
        self.profile_cache: dict[str, list[str]] = {}
        self.reported: set[str] = set()
        self.git = RepoSet(ctx.workspace)
        self.external = ExternalWatch(self.runners)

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
                "base": r.service.base,
                "variant": r.service.variant,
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
                "git": self.git_info(r.service.project.name),
                "availableProfiles": self.profiles_for(r),
                "settings": r.settings.to_json(),
                "tests": r.tests.to_json() if r.tests and r.tests.seen else None,
                "external": r.external.to_json() if r.external else None,
                "groups": self.ctx.settings.groups_of(r.name),
                "effective": {
                    "profiles": r.profiles,
                    "tomlProfiles": r.cfg.profiles,
                    "runProfiles": r.service.run_profiles,
                    "runConfig": r.service.run_config.describe(self.ctx.root) if r.service.run_config else None,
                    "jvmArgs": r.jvm_args(),
                    "args": r.program_args(),
                    "runConfigJvmArgs": r.run_config_jvm_args(),
                    "env": sorted(r.env()),
                    "workDir": str(r.workdir()),
                    "buildArgs": r.build_args(),
                    "skipTests": skips_tests(r.build_args()),
                    "localOnly": r.local_only,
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
                "git": self.git_info(name),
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

    def group(self, name: object) -> GroupView | None:
        if not isinstance(name, str) or name not in self.ctx.settings.groups:
            self.notice(f"Nie ma grupy {name!r}", "error")
            return None
        return GroupView.resolve(name, self.ctx.settings.groups[name], self.runners)

    def groups(self) -> list[dict[str, Any]]:
        return [GroupView.resolve(n, m, self.runners).to_json() for n, m in list(self.ctx.settings.groups.items())]

    def group_cmd(self, cmd: str, msg: dict[str, Any]) -> None:
        store = self.ctx.settings
        if cmd == "group_save":
            old = msg.get("oldName")
            name = store.save_group(msg.get("name"), msg.get("services"), old)
            g = GroupView.resolve(name, store.groups[name], self.runners)
            renamed = f" (było: {old})" if old and old != name else ""
            self.ctx.system_log.write(f"[grupy] {name}{renamed}: {', '.join(g.members) or 'pusta'}")
            hint = f" Brak w katalogu: {', '.join(g.missing)}" if g.missing else ""
            self.notice(f"Zapisano grupę {name} ({len(g.members)} serwisów).{hint}", "warning" if g.missing else "info")
        elif cmd == "group_delete":
            name = msg.get("name")
            if store.delete_group(name):
                self.ctx.system_log.write(f"[grupy] usunięto {name}")
                self.notice(f"Usunięto grupę {name}")
            else:
                self.notice(f"Nie ma grupy {name!r}", "error")
        elif cmd == "group_membership":
            r = self._runner(msg.get("key"))
            groups = msg.get("groups")
            if r is None or not isinstance(groups, list):
                raise SettingsError("group_membership: oczekiwano key serwisu i listy grup")
            store.set_membership(r.name, groups)
            self.notice(f"{r.name}: " + (f"w grupach {', '.join(store.groups_of(r.name))}" if groups else "bez grup"))
        else:
            g = self.group(msg.get("name"))
            if g is None:
                return
            if not g.runners:
                self.notice(f"Grupa {g.name} nie ma serwisów z tego katalogu", "warning")
                return
            build = bool(msg.get("build", True))
            if cmd == "group_start":
                if msg.get("exclusive"):
                    started, stopped = g.start_exclusive(self.runners, build)
                else:
                    started, stopped = g.start(build), []
                self.ctx.system_log.write(f"[grupy] start {g.name}: {', '.join(started) or 'wszystko już działa'}"
                                          + (f"; zatrzymuję spoza grupy: {', '.join(stopped)}" if stopped else ""))
                self.notice(f"Grupa {g.name}: startuje {len(started)}" + (f", zatrzymuję {len(stopped)} spoza grupy" if stopped else "")
                            if started or stopped else f"Grupa {g.name} już działa")
            elif cmd == "group_stop":
                stopped = g.stop()
                self.ctx.system_log.write(f"[grupy] stop {g.name}: {', '.join(stopped) or 'nic nie działało'}")
            elif cmd == "group_restart":
                self.ctx.system_log.write(f"[grupy] restart {g.name}: {', '.join(g.restart(build))}")

    def git_info(self, project: str) -> dict[str, Any] | None:
        repo = self.git.for_project(project)
        return repo.to_json() if repo else None

    def git_writer(self, repo: Repo) -> Callable[[str], None]:
        bufs = [self.ctx.system_log]
        for name in repo.projects:
            if name in self.libs:
                bufs.append(self.buffer(f"lib:{name}"))
        bufs += [r.log for r in self.runners.values() if r.service.project.name in repo.projects]

        def write(line: str) -> None:
            for b in bufs:
                b.write(line)

        return write

    def git_targets(self, msg: dict[str, Any]) -> list[Repo] | None:
        keys = msg.get("keys")
        if keys is None and msg.get("key"):
            keys = [msg["key"]]
        if keys is None:
            return None
        out: list[Repo] = []
        for key in keys:
            if not isinstance(key, str):
                continue
            if key.startswith("svc:") and key[4:] in self.runners:
                repo = self.git.for_project(self.runners[key[4:]].service.project.name)
            elif key.startswith("lib:"):
                repo = self.git.for_project(key[4:])
            elif key.startswith("repo:"):
                repo = self.git.get(key[5:])
            else:
                repo = None
            if repo is None:
                self.notice(f"{key} nie jest w repozytorium gita", "warning")
            elif repo not in out:
                out.append(repo)
        return out

    def git_jobs(self, msg: dict[str, Any]) -> int:
        if msg.get("parallel") is False:
            return 1
        jobs = msg.get("jobs")
        return jobs if isinstance(jobs, int) and jobs > 0 else self.ctx.config.git_jobs

    def git_op(self, op: str, msg: dict[str, Any]) -> None:
        targets = self.git_targets(msg)
        if targets is not None and not targets:
            return
        if not self.git.repos:
            self.notice("Brak repozytoriów gita w tym katalogu", "warning")
            return
        jobs = self.git_jobs(msg)
        n = len(self.git.repos if targets is None else targets)
        mode = "po kolei" if jobs <= 1 or n <= 1 else f"równolegle, {min(jobs, n)} naraz"
        self.ctx.system_log.write(f"[git] {op} dla {n} repozytoriów ({mode})")

        def go() -> None:
            results = self.git.run(op, targets, jobs, self.git_writer)
            level, text = summarize(op, results)
            if op == PULL:
                restart = sorted(r.name for r in self.runners.values()
                                 if r.active and self.git.for_project(r.service.project.name) in
                                 [x.repo for x in results if x.changed])
                if restart:
                    text += f". Zrestartuj, żeby użyć nowego kodu: {', '.join(restart)}"
            self.ctx.system_log.write(f"[git] {text}")
            self.notice(text, level)

        threading.Thread(target=go, daemon=True, name=f"jmr-git-{op}").start()

    def git_refresh(self) -> None:
        threading.Thread(target=self.git.refresh_all, kwargs={"jobs": self.ctx.config.git_jobs},
                         daemon=True, name="jmr-git-status").start()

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
        parts.append("tylko localhost" if r.local_only else "dostępny w sieci (0.0.0.0)")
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
            "groups": self.groups(),
        }

    def safe_entry(self, key: str) -> dict[str, Any]:
        """entry(), but one broken service must not stop events (and logs) for all the others."""
        try:
            return self.entry(key)
        except Exception as e:
            self._report(f"Nie mogę odświeżyć stanu {key}: {e!r}")
            old = next((x for x in self.last_entries or [] if x.get("key") == key), None)
            return old or {"key": key, "kind": "service" if key.startswith("svc:") else "library",
                           "name": key[4:], "state": FAILED, "message": f"Błąd: {e}", "ports": []}

    def _report(self, text: str) -> None:
        if text not in self.reported:
            self.reported.add(text)
            self.ctx.system_log.write(f"[jmr] ⚠ {text}")

    def flush(self) -> None:
        entries = [self.safe_entry(k) for k in self.keys()]
        if entries != self.last_entries:
            self.last_entries = entries
            self.emit({"type": "entries", "entries": entries})
        try:
            groups = self.groups()
        except Exception as e:
            self._report(f"Nie mogę odświeżyć grup: {e!r}")
            groups = self.last_groups
        if groups != self.last_groups:
            self.last_groups = groups
            self.emit({"type": "groups", "groups": groups})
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

    def kill_external(self, r: ServiceRunner, pid: object = None) -> None:
        ext = r.external
        if ext is None:
            self.notice(f"{r.name} nie działa poza JMR", "warning")
            return
        if isinstance(pid, int) and pid != ext.pid:
            self.notice(f"{r.name}: proces się zmienił (PID {ext.pid}), spróbuj ponownie", "warning")
            return

        def go() -> None:
            ok, text = r.kill_external()
            self.notice(f"{r.name}: PID {ext.pid} {text}" if ok else f"{r.name}: {text}", "info" if ok else "error")
            self.external.poke()

        threading.Thread(target=go, daemon=True, name=f"jmr-kill-{r.name}").start()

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
            if not r.start(build=bool(msg.get("build", True)), force=bool(msg.get("force", False))):
                self.notice(f"{r.name} już działa", "warning")
        elif cmd == "stop" and r:
            r.stop()
        elif cmd == "restart" and r:
            r.restart(build=bool(msg.get("build", True)), force=bool(msg.get("force", False)))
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
            for x in start_all_targets(self.runners):
                x.start(build=bool(msg.get("build", True)))
        elif cmd == "stop_all":
            for x in self.runners.values():
                x.stop()
        elif cmd.startswith("group_"):
            try:
                self.group_cmd(cmd, msg)
            except SettingsError as e:
                self.notice(str(e), "error")
        elif cmd == "kill_external":
            if r is None:
                self.notice(f"Ubić można tylko proces serwisu ({key})", "error")
            else:
                self.kill_external(r, msg.get("pid"))
        elif cmd == "git_fetch":
            self.git_op(FETCH, msg)
        elif cmd == "git_pull":
            self.git_op(PULL, msg)
        elif cmd == "git_status":
            self.git_refresh()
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
        self.last_groups = hello["groups"]
        self.flush()
        self.git_refresh()
        self.external.start()
        if on_ready:
            on_ready()
        reader = threading.Thread(target=self.read_commands, args=(inp,), daemon=True, name="jmr-stdin")
        reader.start()
        try:
            while not self.stopping.wait(self.tick):
                try:
                    self.flush()
                except Exception as e:
                    self._report(f"Błąd odświeżania: {e!r}")
        except KeyboardInterrupt:
            pass
        self.external.stop()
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
