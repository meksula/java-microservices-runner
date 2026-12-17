from __future__ import annotations

import os
import queue
import re
import signal
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable

from .private import open_private, redact, secure_dir

IS_WINDOWS = os.name == "nt"
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def strip_ansi(s: str) -> str:
    return _ANSI.sub("", s)


class LogBuffer:
    """In-memory tail of a log plus an optional file (0600, secrets masked, rotated at max_bytes)."""

    max_bytes = 10 * 1024 * 1024
    backups = 3

    def __init__(self, maxlen: int = 50_000, file: Path | None = None) -> None:
        self._lines: deque[str] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.total = 0
        self.generation = 0
        self.file = file
        self._fh = None
        self._written = 0
        if file:
            secure_dir(file.parent)
            try:
                self._written = file.stat().st_size
            except OSError:
                pass
            self._fh = open_private(file)
            self._rotate_if_needed()

    def _rotate_if_needed(self) -> None:
        if self.file is None or self._fh is None or self._written < self.max_bytes:
            return
        try:
            self._fh.close()
            for i in range(self.backups - 1, 0, -1):
                src = self.file.with_name(f"{self.file.name}.{i}")
                if src.exists():
                    os.replace(src, self.file.with_name(f"{self.file.name}.{i + 1}"))
            os.replace(self.file, self.file.with_name(f"{self.file.name}.1"))
        except OSError:
            pass
        try:
            self._fh = open_private(self.file)
            self._written = self.file.stat().st_size
        except OSError:
            self._fh = None

    def write(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            line = redact(strip_ansi(line).replace("\t", "    "))
            with self._lock:
                self._lines.append(line)
                self.total += 1
                if self._fh:
                    try:
                        self._fh.write(line + "\n")
                        self._written += len(line.encode("utf-8", "replace")) + 1
                        self._rotate_if_needed()
                    except (OSError, ValueError):
                        pass

    def since(self, seen_total: int, seen_generation: int) -> tuple[list[str], int, bool]:
        with self._lock:
            reset = seen_generation != self.generation
            new = self.total - (0 if reset else seen_total)
            if reset or new > len(self._lines):
                return list(self._lines), self.total, True
            if new <= 0:
                return [], self.total, False
            return list(self._lines)[-new:], self.total, False

    def text(self) -> str:
        with self._lock:
            return "\n".join(self._lines)

    def tail(self, n: int) -> list[str]:
        with self._lock:
            return list(self._lines)[-n:]

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
            self.total = 0
            self.generation += 1


def popen(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.Popen:
    kwargs: dict = dict(
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    if IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def kill_tree(proc: subprocess.Popen, timeout: float = 15.0) -> None:
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T"], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.wait(timeout=timeout)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


class Cancelled(Exception):
    pass


class ProcessHolder:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.cancelled = False
        self.lock = threading.Lock()

    def cancel(self) -> None:
        with self.lock:
            self.cancelled = True
            p = self.proc
        if p is not None:
            kill_tree(p)

    def reset(self) -> None:
        with self.lock:
            self.cancelled = False
            self.proc = None


EXIT_GRACE = 3.0
_EOF = object()


def _pump(proc: subprocess.Popen, on_line: Callable[[str], None], grace: float = EXIT_GRACE) -> int:
    """Streams the process's output until it exits.

    Does not wait for end of output: a background process started by the build (a compiler daemon,
    a server started by a plugin) inherits the pipe and would keep it open after Maven has finished.
    """
    lines: queue.Queue = queue.Queue()

    def reader() -> None:
        try:
            for line in proc.stdout:
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(_EOF)

    threading.Thread(target=reader, daemon=True, name="jmr-pipe").start()
    deadline = None
    while True:
        try:
            item = lines.get(timeout=0.2)
        except queue.Empty:
            item = None
        if item is _EOF:
            break
        if item is not None:
            on_line(item.rstrip("\r\n"))
            continue
        if deadline is None and proc.poll() is not None:
            deadline = time.monotonic() + grace
        if deadline is not None and time.monotonic() > deadline:
            on_line(f"[jmr] Proces zakończony (kod {proc.returncode}), ale jego wyjście trzyma otwarte inny proces "
                    "uruchomiony przez build (np. demon kompilatora), nie czekam na niego")
            break
    return proc.wait()


def run_streaming(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str],
    on_line: Callable[[str], None],
    holder: ProcessHolder | None = None,
) -> int:
    if holder and holder.cancelled:
        raise Cancelled()
    proc = popen(cmd, cwd, env)
    if holder:
        with holder.lock:
            holder.proc = proc
            if holder.cancelled:
                kill_tree(proc)
    assert proc.stdout is not None
    code = _pump(proc, on_line)
    if holder:
        with holder.lock:
            holder.proc = None
            if holder.cancelled:
                raise Cancelled()
    return code
