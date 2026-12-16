from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .private import redact
from .proc import IS_WINDOWS
from .workspace import Service, spring_boot_main_class

SCAN_INTERVAL = 3.0
_IGNORED = ("surefire", "failsafe", "org.codehaus.plexus.classworlds", "jdk.jcmd", "sun.tools.jps")
_SS_PID = re.compile(r"pid=(\d+)")
_JAVA_EXE = re.compile(r"^(?:(?:\S|\s(?!-))*?[/\\])?javaw?(?:\.exe)?(?:\s|$)")


@dataclass(frozen=True)
class OsProcess:
    pid: int
    ppid: int
    command: str

    @property
    def is_java(self) -> bool:
        return _JAVA_EXE.match(self.command) is not None


@dataclass
class ExternalProcess:
    """A process of a service that JMR did not start (IntelliJ, a terminal, an agent, another JMR)."""
    pid: int
    command: str
    source: str
    reason: str
    ports: list[int] = field(default_factory=list)

    def describe(self) -> str:
        ports = f" na :{', :'.join(map(str, self.ports))}" if self.ports else ""
        return f"PID {self.pid} ({self.source}){ports}"

    @property
    def display_command(self) -> str:
        return redact(self.command)

    def to_json(self) -> dict:
        return {"pid": self.pid, "source": self.source, "reason": self.reason, "ports": list(self.ports),
                "command": self.display_command}


def _run(cmd: list[str], timeout: float = 5.0) -> str | None:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout


def list_processes() -> list[OsProcess]:
    if IS_WINDOWS:
        return []
    out = _run(["ps", "-axww", "-o", "pid=,ppid=,command="])
    procs = []
    for line in (out or "").splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3 or not parts[0].isdigit() or not parts[1].isdigit():
            continue
        procs.append(OsProcess(int(parts[0]), int(parts[1]), parts[2]))
    return procs


def parse_lsof(out: str) -> dict[int, list[int]]:
    ports: dict[int, list[int]] = {}
    pid = None
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("n") and pid is not None:
            port = line.rsplit(":", 1)[-1]
            if port.isdigit() and int(port) not in ports.setdefault(pid, []):
                ports[pid].append(int(port))
    return ports


def parse_ss(out: str) -> dict[int, list[int]]:
    ports: dict[int, list[int]] = {}
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        local = next((c for c in cols if ":" in c and c.rsplit(":", 1)[-1].isdigit()), None)
        if local is None:
            continue
        port = int(local.rsplit(":", 1)[-1])
        for pid in map(int, _SS_PID.findall(line)):
            if port not in ports.setdefault(pid, []):
                ports[pid].append(port)
    return ports


def listening_ports() -> dict[int, list[int]]:
    """pid -> TCP ports it listens on (lsof on macOS/Linux, ss as a Linux fallback)."""
    if IS_WINDOWS:
        return {}
    out = _run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpn"])
    if out:
        return parse_lsof(out)
    out = _run(["ss", "-ltnpH"])
    return parse_ss(out) if out else {}


def process_cwd(pid: int) -> Path | None:
    proc = Path(f"/proc/{pid}/cwd")
    if proc.exists():
        try:
            return Path(os.readlink(proc))
        except OSError:
            return None
    out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in (out or "").splitlines():
        if line.startswith("n/"):
            return Path(line[1:])
    return None


def guess_source(proc: OsProcess, parents: dict[int, OsProcess]) -> str:
    chain = [proc.command]
    p = parents.get(proc.ppid)
    for _ in range(6):
        if p is None:
            break
        chain.append(p.command)
        p = parents.get(p.ppid)
    text = " ".join(chain)
    if "idea_rt" in text or "IntelliJ" in text or "JetBrains" in text:
        return "IntelliJ IDEA"
    if "spring-boot:run" in text or "plexus-classworlds" in text:
        return "Maven (spring-boot:run)"
    if " -m jmr" in text or "jmr.sh" in text or "/jmr " in text:
        return "inny JMR"
    if "claude" in text.lower() or "codex" in text.lower() or "cursor" in text.lower():
        return "agent"
    return "terminal / inny proces"


def _within(path: str, root: Path) -> bool:
    root_s = str(root)
    return path == root_s or path.startswith(root_s + os.sep)


class Matcher:
    """Decides which service a foreign java process belongs to."""

    def __init__(self, services: Iterable[Service]) -> None:
        self.services = list(services)
        self.main: dict[str, str | None] = {s.name: spring_boot_main_class(s.dir) for s in self.services}
        dirs: dict[str, set] = {}
        for s in self.services:
            m = self.main.get(s.name)
            if m:
                dirs.setdefault(m, set()).add(s.dir)
        self.unique_main = {m for m, d in dirs.items() if len(d) == 1}

    def match(self, proc: OsProcess, cwd: Callable[[int], Path | None] = process_cwd) -> tuple[Service, str] | None:
        if not proc.is_java or any(x in proc.command for x in _IGNORED):
            return None
        best: list[Service] = []
        best_depth = -1
        for s in self.services:
            target = s.dir / "target"
            if re.search(r"(?:^|[\s:;=])" + re.escape(str(target)) + r"(?:[/\\:;\s]|$)", proc.command):
                depth = len(target.parts)
                if depth > best_depth:
                    best, best_depth = [s], depth
                elif depth == best_depth:
                    best.append(s)
        if best:
            return self.pick_variant(best, proc.command), "classpath"
        candidates = [s for s in self.services
                      if self.main.get(s.name) and re.search(r"(?:^|\s)" + re.escape(self.main[s.name]) + r"(?:\s|$)", proc.command)]
        if candidates and len({s.dir for s in candidates}) == 1 and self.main[candidates[0].name] in self.unique_main:
            return self.pick_variant(candidates, proc.command), "klasa main"
        if candidates:
            wd = cwd(proc.pid)
            if wd is not None:
                for s in sorted(candidates, key=lambda s: len(s.dir.parts), reverse=True):
                    if _within(str(wd), s.dir):
                        return self.pick_variant([c for c in candidates if c.dir == s.dir], proc.command), "klasa main + katalog"
        return None

    @staticmethod
    def pick_variant(services: list[Service], command: str) -> Service:
        """Run-configuration variants share a module: tell them apart by the profiles on the command line."""
        if len(services) == 1:
            return services[0]
        m = re.search(r"(?:-D|--)spring\.profiles\.active=(\S+)", command)
        active = m.group(1).strip("'\"") if m else None
        for s in services:
            if active and s.run_profiles == active:
                return s
        return services[0]


def own_descendants(procs: Iterable[OsProcess], root_pid: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for p in procs:
        children.setdefault(p.ppid, []).append(p.pid)
    out: set[int] = set()
    stack = [root_pid]
    while stack:
        pid = stack.pop()
        for c in children.get(pid, []):
            if c not in out:
                out.add(c)
                stack.append(c)
    return out


def scan(matcher: Matcher, port_owner: Callable[[], dict[int, list[int]]] = listening_ports,
         processes: Callable[[], list[OsProcess]] = list_processes,
         expected_ports: dict[str, int | None] | None = None,
         own_pid: int | None = None) -> dict[str, ExternalProcess]:
    procs = processes()
    if not procs:
        return {}
    by_pid = {p.pid: p for p in procs}
    mine = own_descendants(procs, os.getpid() if own_pid is None else own_pid)
    mine.add(os.getpid() if own_pid is None else own_pid)
    ports = port_owner()
    found: dict[str, ExternalProcess] = {}
    for p in procs:
        if p.pid in mine:
            continue
        hit = matcher.match(p)
        if hit is None:
            continue
        svc, reason = hit
        ext = ExternalProcess(p.pid, p.command, guess_source(p, by_pid), reason, sorted(ports.get(p.pid, [])))
        prev = found.get(svc.name)
        if prev is None or (ext.ports and not prev.ports):
            found[svc.name] = ext
    for name, port in (expected_ports or {}).items():
        if name in found or not port:
            continue
        taken = {e.pid for e in found.values()}
        for pid, plist in ports.items():
            p = by_pid.get(pid)
            if port in plist and p is not None and pid not in mine and pid not in taken and p.is_java:
                found[name] = ExternalProcess(pid, p.command, guess_source(p, by_pid), "port", sorted(plist))
                break
    return found


def command_of(pid: int) -> str | None:
    """The command line of a live process; None if it is gone (or a zombie)."""
    if IS_WINDOWS:
        return None
    out = _run(["ps", "-ww", "-o", "stat=,command=", "-p", str(pid)])
    parts = (out or "").strip().split(None, 1)
    if len(parts) < 2 or parts[0].startswith("Z"):
        return None
    return parts[1]


def kill_external(ext: ExternalProcess, grace: float = 5.0) -> tuple[bool, str]:
    """SIGTERM, then SIGKILL after `grace` seconds. Refuses if the PID now runs a different command."""
    if IS_WINDOWS:
        res = subprocess.run(["taskkill", "/PID", str(ext.pid), "/T", "/F"], capture_output=True)
        return res.returncode == 0, "ubity" if res.returncode == 0 else "taskkill nie powiódł się"
    current = command_of(ext.pid)
    if current is None:
        return True, "proces już nie działa"
    if current != ext.command:
        return False, f"PID {ext.pid} to teraz inny proces, nie ubijam"
    try:
        os.kill(ext.pid, signal.SIGTERM)
    except ProcessLookupError:
        return True, "proces już nie działa"
    except PermissionError:
        return False, f"brak uprawnień do ubicia PID {ext.pid}"
    deadline = time.time() + grace
    while time.time() < deadline:
        if command_of(ext.pid) is None:
            return True, "zakończony (SIGTERM)"
        time.sleep(0.2)
    try:
        os.kill(ext.pid, signal.SIGKILL)
    except ProcessLookupError:
        return True, "zakończony (SIGTERM)"
    except PermissionError:
        return False, f"brak uprawnień do ubicia PID {ext.pid}"
    for _ in range(25):
        if command_of(ext.pid) is None:
            return True, "ubity (SIGKILL)"
        time.sleep(0.2)
    return False, f"PID {ext.pid} wciąż działa"


class ExternalWatch:
    """Background scan every few seconds; sets `runner.external` on services JMR is not running itself."""

    def __init__(self, runners: dict, interval: float = SCAN_INTERVAL) -> None:
        self.runners = runners
        self.interval = interval
        self.matcher: Matcher | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if IS_WINDOWS or not self.runners or self._thread:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="jmr-external")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        self._wake.set()

    def refresh(self) -> None:
        expected = {r.name: r.expected_port for r in self.runners.values()}
        try:
            if self.matcher is None:
                self.matcher = Matcher(r.service for r in self.runners.values())
            found = scan(self.matcher, expected_ports=expected)
        except Exception:
            return
        for r in self.runners.values():
            r.set_external(found.get(r.name))

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.refresh()
            self._wake.wait(self.interval)
            self._wake.clear()
