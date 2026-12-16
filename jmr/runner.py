from __future__ import annotations

import os
import re
import shutil
import threading
from contextlib import contextmanager
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .buildcache import BuildCache
from .config import Config, load_config
from .external import ExternalProcess, kill_external
from .deps import LibraryBuilder, parse_missing, parse_missing_package
from .pom import Coord
from .settings import RunSettings, SettingsStore, apply_skip_tests, bind_args, separate_management_port
from .private import secure_dir, state_dir
from .proc import Cancelled, LogBuffer, ProcessHolder, kill_tree, popen, run_streaming
from .toolchain import JavaInstall, MavenInstall, detect_javas, detect_maven, java_env, local_repository, maven_for_project, pick_java
from .workspace import Project, Service, Workspace, config_value, configured_port, scan

_PORT = re.compile(r"(?:Tomcat|Jetty|Netty|Undertow)\S* started on port(?:\(s\))?:?\s*(\d+)")
_STARTED = re.compile(r"Started \S+ in [\d.,]+ seconds")
_PORT_IN_USE = re.compile(r"Port (\d+) was already in use|Address already in use")
_TESTS_RUN = re.compile(r"Tests run:\s*(\d+),\s*Failures:\s*(\d+),\s*Errors:\s*(\d+),\s*Skipped:\s*(\d+)(.*)$")

STOPPED, BUILDING, STARTING, RUNNING, STOPPING, FAILED = "stopped", "building", "starting", "running", "stopping", "failed"
TESTING = "testing"
ACTIVE = {BUILDING, TESTING, STARTING, RUNNING, STOPPING}


class BuildFailed(Exception):
    pass


@dataclass
class TestSummary:
    run: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    seen: bool = False

    def feed(self, line: str) -> None:
        m = _TESTS_RUN.search(line)
        if not m or " in " in m.group(5) or "Time elapsed" in m.group(5):
            return
        self.seen = True
        self.run += int(m.group(1))
        self.failures += int(m.group(2))
        self.errors += int(m.group(3))
        self.skipped += int(m.group(4))

    @property
    def failed(self) -> int:
        return self.failures + self.errors

    @property
    def passed(self) -> int:
        return max(0, self.run - self.failed - self.skipped)

    def describe(self) -> str:
        if not self.seen:
            return "brak testów"
        parts = [f"{self.passed}/{self.run - self.skipped} zaliczonych"]
        if self.failures:
            parts.append(f"{self.failures} nieudanych")
        if self.errors:
            parts.append(f"{self.errors} błędów")
        if self.skipped:
            parts.append(f"{self.skipped} pominiętych")
        return ", ".join(parts)

    def to_json(self) -> dict:
        return {"run": self.run, "failures": self.failures, "errors": self.errors, "skipped": self.skipped}


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name)


@dataclass
class Context:
    root: Path
    config: Config
    workspace: Workspace
    javas: list[JavaInstall]
    maven: MavenInstall | None
    local_repo: Path
    log_dir: Path
    system_log: LogBuffer
    library_logs: dict[str, LogBuffer] = field(default_factory=dict)
    builder: LibraryBuilder | None = None
    settings: SettingsStore | None = None
    build_cache: BuildCache | None = None
    module_locks: dict[Path, threading.Lock] = field(default_factory=dict)
    _locks_guard: threading.Lock = field(default_factory=threading.Lock)

    def module_lock(self, module_dir: Path) -> threading.Lock:
        """One build at a time per module: run-configuration variants of a service share its target/."""
        with self._locks_guard:
            return self.module_locks.setdefault(module_dir, threading.Lock())

    @classmethod
    def create(cls, root: Path, log_to_files: bool = True) -> "Context":
        root = root.resolve()
        config = load_config(root)
        log_dir = root / ".jmr" / "logs"
        if log_to_files:
            state_dir(root)
        system = LogBuffer(file=(log_dir / "jmr.log") if log_to_files else None)
        ctx = cls(
            root=root,
            config=config,
            workspace=scan(root, config),
            javas=detect_javas(config.java_homes),
            maven=detect_maven(config.maven),
            local_repo=local_repository(),
            log_dir=log_dir if log_to_files else Path(),
            system_log=system,
        )
        ctx.builder = LibraryBuilder(ctx)
        ctx.settings = SettingsStore(root)
        if config.skip_unchanged:
            ctx.build_cache = BuildCache(root, ctx.local_repo, ctx.workspace)
        config.warnings.extend(ctx.settings.warnings)
        if log_to_files:
            for p in ctx.workspace.libraries:
                ctx.library_logs[p.name] = LogBuffer(file=log_dir / f"lib-{_safe(p.name)}.log")
        return ctx

    def library_log(self, name: str):
        buf = self.library_logs.get(name)
        return buf.write if buf else None

    def describe(self) -> list[str]:
        ws = self.workspace
        lines = [f"Katalog: {self.root}"]
        if self.config.path:
            lines.append(f"Konfiguracja: {self.config.path}")
        lines += [f"⚠ {w}" for w in self.config.warnings]
        lines.append(f"Maven: {self.maven} [{self.maven.source}]" if self.maven else "✗ Maven: nie znaleziono (ustaw [maven] home w jmr.toml)")
        lines.append(f"Lokalne repo Mavena: {self.local_repo}")
        if self.javas:
            lines.append("Znalezione JDK:")
            lines += [f"  • {j.major:>3}  {j.version:<14} {j.home}  [{j.source}]" for j in self.javas]
        else:
            lines.append("✗ Nie znaleziono żadnego JDK")
        lines.append(f"Serwisy ({len(ws.services)}):")
        shown_base: set[str] = set()
        for s in ws.services:
            if s.variant and s.base not in shown_base:
                shown_base.add(s.base)
                lines.append(f"  ▾ {s.base}: {len(ws.variants_of(s.base))} konfiguracji uruchomieniowych z IntelliJ")
            jv = s.project.java_version()
            java, warn = pick_java(self.javas, jv or self.config.default_java, self.config.java_homes)
            port = f":{s.config_port}" if s.config_port else ""
            lines.append(f"  • {s.name:<30} Java {jv or str(self.config.default_java) + ' (domyślnie)'}"
                         f" → {java.home if java else 'BRAK'} {port}" + (f"  ⚠ {warn}" if warn else ""))
            if s.variant and s.run_config:
                lines.append(f"      konfiguracja {s.run_config.describe(self.root)}"
                             + (f", profile {s.run_profiles}" if s.run_profiles else ""))
            elif s.run_config:
                lines.append(f"      profile {s.run_profiles} z IntelliJ: {s.run_config.describe(self.root)}")
        lines.append(f"Biblioteki ({len(ws.libraries)}):")
        for p in ws.libraries:
            lines.append(f"  • {p.name:<30} {p.root_pom.coord}  Java {p.java_version() or '?'}")
        lines += [f"⚠ {e}" for e in ws.errors]
        return lines


def find_runnable_jar(module_dir: Path) -> Path | None:
    target = module_dir / "target"
    if not target.is_dir():
        return None
    bad = ("-sources.jar", "-javadoc.jar", "-tests.jar", "-test-sources.jar", "-plain.jar")
    cands = []
    for p in list(target.glob("*.jar")) + list(target.glob("*.war")):
        if p.name.endswith(bad) or p.name.startswith("original-"):
            continue
        score = 0
        try:
            with zipfile.ZipFile(p) as z:
                mf = z.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
        except (KeyError, OSError, zipfile.BadZipFile):
            continue
        if "Start-Class:" in mf:
            score = 2
        elif "Main-Class:" in mf:
            score = 1
        if score:
            cands.append((score, p.stat().st_mtime, p))
    if not cands:
        return None
    cands.sort(reverse=True)
    return cands[0][2]


class ServiceRunner:
    def __init__(self, service: Service, ctx: Context) -> None:
        self.service = service
        self.ctx = ctx
        self.name = service.name
        self.cfg = ctx.config.service(service.name, service.base)
        self.variant = service.run_config if service.variant else None
        self.cache_name = service.base
        self.log = LogBuffer(file=(ctx.log_dir / f"{_safe(service.name)}.log") if ctx.log_dir != Path() else None)
        self.state = STOPPED
        self.ports: list[int] = []
        self.message = ""
        self.java: JavaInstall | None = None
        self.started_at: float | None = None
        self.tests: TestSummary | None = None
        self.external: ExternalProcess | None = None
        self.holder = ProcessHolder()
        self.thread: threading.Thread | None = None
        self.process = None
        self.lock = threading.Lock()

    @property
    def port(self) -> int | None:
        return self.ports[0] if self.ports else None

    @property
    def settings(self) -> RunSettings:
        return self.ctx.settings.get(self.name) if self.ctx.settings else RunSettings()

    @property
    def profiles(self) -> str | None:
        return self.settings.profiles or self.cfg.profiles or self.service.run_profiles

    @property
    def profiles_source(self) -> str | None:
        if self.settings.profiles:
            return "ustawienia"
        if self.cfg.profiles:
            return "jmr.toml"
        if self.service.run_profiles and self.service.run_config:
            return self.service.run_config.describe(self.ctx.root)
        return None

    @property
    def local_only(self) -> bool:
        for v in (self.settings.local_only, self.cfg.local_only):
            if v is not None:
                return v
        return self.ctx.config.local_only

    def run_config_jvm_args(self) -> list[str]:
        return self.variant.jvm_args(self.service.dir) if self.variant else []

    def jvm_args(self) -> list[str]:
        s = self.settings
        user = [*self.ctx.config.jvm_args, *self.cfg.jvm_args, *self.run_config_jvm_args(), *s.memory_args(), *s.jvm_args]
        env = {**os.environ, **self.env()}
        prog = self.program_args()
        mgmt = False
        if self.local_only:
            configured = config_value(self.service.dir, "management.server.port", self.profiles)
            mgmt = separate_management_port(user, prog, env, configured, self.expected_port)
        return [*bind_args(self.local_only, user, prog, env, mgmt), *user]

    def program_args(self) -> list[str]:
        own = self.variant.args(self.service.dir) if self.variant else []
        return [*own, *self.cfg.args, *self.settings.args]

    def env(self) -> dict[str, str]:
        out = self.variant.environment(self.service.dir) if self.variant else {}
        out.update(self.cfg.env)
        return out

    def workdir(self) -> Path:
        return (self.variant.cwd(self.service.dir) if self.variant else None) or self.service.dir

    def build_args(self) -> list[str]:
        return apply_skip_tests(self.ctx.config.build_args, self.settings.skip_tests)

    @property
    def expected_port(self) -> int | None:
        if self.cfg.port:
            return self.cfg.port
        if self.variant and self.variant.port:
            return self.variant.port
        return configured_port(self.service.dir, self.profiles) or self.service.config_port

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    def java_major(self) -> int:
        return self.cfg.java or self.service.project.java_version() or self.ctx.config.default_java

    def _say(self, msg: str) -> None:
        self.log.write(f"[jmr] {msg}")

    def set_external(self, ext: ExternalProcess | None) -> None:
        old = self.external
        self.external = ext
        if ext and (old is None or old.pid != ext.pid):
            self._say(f"Działa poza JMR: {ext.describe()}, wykryty po: {ext.reason}")
            self._say(f"  {ext.command[:400]}")
        elif old and ext is None:
            self._say(f"Proces spoza JMR (PID {old.pid}) już nie działa")

    def kill_external(self) -> tuple[bool, str]:
        ext = self.external
        if ext is None:
            return False, f"{self.name} nie działa poza JMR"
        self._say(f"☠ Ubijam PID {ext.pid} ({ext.source})…")
        ok, msg = kill_external(ext)
        self._say(f"{'✓' if ok else '✗'} PID {ext.pid}: {msg}")
        if ok:
            self.external = None
        return ok, msg

    def start(self, build: bool = True, force: bool = False) -> bool:
        with self.lock:
            if self.active:
                return False
            if self.external:
                self._say(f"⚠ {self.name} działa już poza JMR ({self.external.describe()}), port może być zajęty")
            self.state = BUILDING if build else STARTING
            self.holder.reset()
            self.ports = []
            self.message = ""
            self.thread = threading.Thread(target=self._run, args=(build, True, force), daemon=True, name=f"jmr-{self.name}")
            self.thread.start()
            return True

    def build_only(self) -> bool:
        with self.lock:
            if self.active:
                return False
            self.state = BUILDING
            self.holder.reset()
            self.message = ""
            self.thread = threading.Thread(target=self._run, args=(True, False, True), daemon=True)
            self.thread.start()
            return True

    def run_tests(self) -> bool:
        with self.lock:
            if self.active:
                return False
            self.state = TESTING
            self.holder.reset()
            self.message = ""
            self.tests = None
            self.thread = threading.Thread(target=self._run_tests, daemon=True, name=f"jmr-test-{self.name}")
            self.thread.start()
            return True

    def test_args(self) -> list[str]:
        return apply_skip_tests(self.ctx.config.build_args, False)

    def stop(self, wait: bool = False) -> None:
        if not self.active:
            return
        self.state = STOPPING
        self._say("Zatrzymuję…")
        t = threading.Thread(target=self.holder.cancel, daemon=True)
        t.start()
        if wait:
            t.join(timeout=25)
            if self.thread:
                self.thread.join(timeout=5)

    def restart(self, build: bool = True, force: bool = False) -> None:
        def go() -> None:
            self.stop(wait=True)
            if self.thread:
                self.thread.join(timeout=30)
            self.start(build, force)
        threading.Thread(target=go, daemon=True).start()

    def _run(self, build: bool, run: bool = True, force: bool = False) -> None:
        try:
            major = self.java_major()
            self.java, warn = pick_java(self.ctx.javas, major, self.ctx.config.java_homes)
            if warn:
                self._say(f"⚠ {warn}")
            if self.java is None:
                raise BuildFailed(f"Brak JDK {major}")
            if build:
                with self._module_build():
                    jar = self._build_if_needed(force)
            else:
                jar = find_runnable_jar(self.service.dir)
                if jar is None:
                    with self._module_build():
                        jar = self._build_if_needed(force=True)
            if not run:
                self.state = STOPPED
                self.message = "Zbudowano"
                return
            self._launch(jar)
        except Cancelled:
            self.state = STOPPED
            self.message = "Zatrzymano"
            self._say("Zatrzymano")
        except BuildFailed as e:
            self.state = FAILED
            self.message = str(e)
            self._say(f"✗ {e}")
        except Exception as e:
            self.state = FAILED
            self.message = f"Błąd: {e}"
            self._say(f"✗ Nieoczekiwany błąd: {e!r}")

    @contextmanager
    def _module_build(self):
        lock = self.ctx.module_lock(self.service.dir)
        if not lock.acquire(blocking=False):
            self._say("Czekam, aż skończy się build innej konfiguracji tego modułu…")
            while not lock.acquire(timeout=0.3):
                if self.holder.cancelled:
                    raise Cancelled()
        try:
            yield
        finally:
            lock.release()

    def _build_if_needed(self, force: bool) -> Path:
        jar, sources = (None, None) if force else self._up_to_date_jar()
        if jar is not None:
            return jar
        self.state = BUILDING
        cache = self.ctx.build_cache
        if cache:
            cache.forget(self.cache_name)
            if sources is None:
                sources = self._safe_digest(lambda: cache.sources_digest(self.service.project))
        self._build()
        jar = find_runnable_jar(self.service.dir)
        if jar is None:
            raise BuildFailed(f"Build OK, ale nie znalazłem wykonywalnego jara w {self.service.dir / 'target'}")
        if cache and sources is not None:
            inputs = self._safe_digest(lambda: cache.inputs(self.service.project, self._build_key(), sources))
            if inputs is not None:
                cache.record(self.cache_name, inputs, jar)
        return jar

    def _run_tests(self) -> None:
        summary = TestSummary()
        self.tests = summary
        try:
            major = self.java_major()
            self.java, warn = pick_java(self.ctx.javas, major, self.ctx.config.java_homes)
            if warn:
                self._say(f"⚠ {warn}")
            if self.java is None:
                raise BuildFailed(f"Brak JDK {major}")
            with self._module_build():
                self._build(goal="test", args=self.test_args(), on_line=summary.feed, label="Testy")
            self.state = STOPPED
            self.message = f"✓ Testy: {summary.describe()}"
            self._say(self.message)
        except Cancelled:
            self.state = STOPPED
            self.message = "Testy przerwane"
            self._say(self.message)
        except BuildFailed as e:
            self.state = FAILED
            self.message = f"✗ Testy: {summary.describe()}" if summary.failed else str(e)
            self._say(f"✗ {e}" if not summary.failed else self.message)
        except Exception as e:
            self.state = FAILED
            self.message = f"Błąd: {e}"
            self._say(f"✗ Nieoczekiwany błąd: {e!r}")

    def _build_key(self) -> list[str]:
        mvn = maven_for_project(self.service.project.root, self.ctx.maven)
        return [
            " ".join(mvn.command) if mvn else "-",
            "package", *self.build_args(), self.service.module.rel or ".",
            str(self.java.home) if self.java else "-", str(self.java.version) if self.java else "-",
        ]

    def _safe_digest(self, fn):
        try:
            return fn()
        except Exception as e:
            self._say(f"⚠ Nie udało się policzyć sumy kontrolnej ({e!r}), build bez pamięci podręcznej")
            return None

    def _up_to_date_jar(self) -> tuple[Path | None, str | None]:
        cache = self.ctx.build_cache
        if cache is None:
            return None, None
        inputs = self._safe_digest(lambda: cache.inputs(self.service.project, self._build_key()))
        if inputs is None:
            return None, None
        jar, changed = cache.check(self.cache_name, inputs)
        if jar is not None:
            at = cache.built_at(self.cache_name)
            when = time.strftime("%H:%M %d.%m", time.localtime(at)) if at else "?"
            self._say(f"⏭ Bez zmian od buildu z {when}, pomijam build ({jar.name})")
            self.message = "Bez zmian, build pominięty"
            return jar, inputs.sources
        self._say(f"Zmiany: {', '.join(changed)} → build")
        return None, inputs.sources

    def _maven(self) -> MavenInstall:
        mvn = maven_for_project(self.service.project.root, self.ctx.maven)
        if mvn is None:
            raise BuildFailed("Nie znaleziono Mavena (ustaw [maven] home w jmr.toml)")
        return mvn

    def _build(self, goal: str = "package", args: list[str] | None = None,
               on_line: Callable[[str], None] | None = None, label: str = "Build") -> None:
        project: Project = self.service.project
        builder = self.ctx.builder
        assert builder is not None
        mvn = self._maven()
        own = project.own_coords()
        pre = builder.local_missing([m.pom for m in project.modules], own)
        if pre:
            self._say(f"Brakujące lokalne biblioteki: {', '.join(map(str, pre))}")
            errs = builder.ensure(pre, self.log.write, self.holder)
            for e in errs:
                self._say(f"⚠ {e}")
        cmd = [*mvn.command, "-B", goal, *(self.build_args() if args is None else args)]
        if self.service.module.rel:
            cmd += ["-pl", self.service.module.rel, "-am"]
        env = java_env(self.java)
        rebuilt_for_packages = False
        for attempt in range(6):
            self._say(f"$ {' '.join(cmd)}  (JDK {self.java.major if self.java else '?'}, {project.root})")
            missing: list[Coord] = []
            packages: set[str] = set()

            def handle(line: str) -> None:
                self.log.write(line)
                if on_line:
                    on_line(line)
                missing.extend(parse_missing(line))
                pkg = parse_missing_package(line)
                if pkg:
                    packages.add(pkg)

            code = run_streaming(cmd, project.root, env, handle, self.holder)
            if code == 0:
                self._say(f"✓ {label} OK")
                return
            missing = [c for c in missing if c.ga not in own]
            if missing:
                self._say(f"Maven nie widzi: {', '.join(sorted(set(map(str, missing))))} → buduję z gita")
                errs = builder.ensure(missing, self.log.write, self.holder)
                if errs:
                    raise BuildFailed("; ".join(errs))
                continue
            if packages and not rebuilt_for_packages:
                libs = self._libs_for_packages(packages, own)
                if libs:
                    rebuilt_for_packages = True
                    self._say(f"Brakujące pakiety {', '.join(sorted(packages))} → przebudowuję {', '.join(map(str, libs))}")
                    errs = builder.ensure(libs, self.log.write, self.holder, force=True)
                    if errs:
                        raise BuildFailed("; ".join(errs))
                    continue
            raise BuildFailed(f"{label} nie powiódł się (kod {code}), szczegóły w logu")
        raise BuildFailed(f"{label} nie powiódł się po kilku próbach")

    def _libs_for_packages(self, packages: set[str], own: set) -> list[Coord]:
        out = []
        for m in self.service.project.modules:
            for c in m.pom.resolved_dependencies():
                if c.ga in own or not c.group_id or not c.version or "${" in c.version:
                    continue
                if self.ctx.workspace.find_artifact(c.group_id, c.artifact_id) is None:
                    continue
                if any(p == c.group_id or p.startswith(c.group_id + ".") for p in packages) and c not in out:
                    out.append(c)
        return out

    def _launch(self, jar: Path) -> None:
        java = self.java
        assert java is not None
        cmd = [str(java.java), *self.jvm_args()]
        if self.profiles:
            cmd.append(f"-Dspring.profiles.active={self.profiles}")
        if self.variant:
            jar = self._private_copy(jar)
        cmd += ["-jar", str(jar), *self.program_args()]
        env = java_env(java)
        env.update(self.env())
        self.state = STARTING
        self.started_at = time.time()
        if self.variant:
            self._say(f"Konfiguracja IntelliJ {self.variant.describe(self.ctx.root)}")
        elif self.profiles_source and self.profiles_source not in ("ustawienia", "jmr.toml"):
            self._say(f"Profile {self.profiles} z konfiguracji IntelliJ {self.profiles_source}")
        self._say(f"$ {' '.join(cmd)}")
        with self.holder.lock:
            if self.holder.cancelled:
                raise Cancelled()
            proc = popen(cmd, self.workdir(), env)
            self.holder.proc = proc
            self.process = proc
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            self.log.write(line)
            m = _PORT.search(line)
            if m:
                p = int(m.group(1))
                if p not in self.ports:
                    self.ports.append(p)
                if self.state == STARTING:
                    self.state = RUNNING
            elif self.state == STARTING and _STARTED.search(line):
                self.state = RUNNING
            elif _PORT_IN_USE.search(line):
                self.message = "Port zajęty"
        code = proc.wait()
        self.process = None
        with self.holder.lock:
            self.holder.proc = None
            cancelled = self.holder.cancelled
        if cancelled or code in (0, 130, 143, -15):
            self.state = STOPPED
            self.message = "Zatrzymano" if cancelled else f"Zakończony (kod {code})"
            self._say(self.message)
        else:
            self.state = FAILED
            self.message = self.message or f"Proces zakończył się kodem {code}"
            self._say(f"✗ {self.message}")
        self.ports = []

    def _private_copy(self, jar: Path) -> Path:
        """Each variant runs its own copy of the jar, so rebuilding the module for another configuration
        does not swap the file under a running JVM."""
        try:
            dest = secure_dir(state_dir(self.ctx.root) / "run") / f"{_safe(self.name)}{jar.suffix}"
            src = jar.stat()
            try:
                st = dest.stat()
                if st.st_size == src.st_size and st.st_mtime == src.st_mtime:
                    return dest
            except OSError:
                pass
            tmp = dest.with_name(dest.name + ".tmp")
            shutil.copy2(jar, tmp)
            tmp.replace(dest)
            return dest
        except OSError as e:
            self._say(f"⚠ Nie mogę skopiować jara ({e}), uruchamiam z {jar}")
            return jar

    def kill_now(self) -> None:
        p = self.holder.proc
        self.holder.cancelled = True
        if p is not None:
            kill_tree(p, timeout=8)
