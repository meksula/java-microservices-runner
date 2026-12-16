from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Callable

IS_WINDOWS = os.name == "nt"
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def strip_ansi(s: str) -> str:
    return _ANSI.sub("", s)


class LogBuffer:
    def __init__(self, maxlen: int = 50_000, file: Path | None = None) -> None:
        self._lines: deque[str] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.total = 0
        self.generation = 0
        self.file = file
        self._fh = None
        if file:
            file.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(file, "a", encoding="utf-8", buffering=1)

    def write(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            line = strip_ansi(line).replace("\t", "    ")
            with self._lock:
                self._lines.append(line)
                self.total += 1
            if self._fh:
                try:
                    self._fh.write(line + "\n")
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
    for line in proc.stdout:
        on_line(line.rstrip("\r\n"))
    code = proc.wait()
    if holder:
        with holder.lock:
            holder.proc = None
            if holder.cancelled:
                raise Cancelled()
    return code
