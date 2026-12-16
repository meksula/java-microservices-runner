from __future__ import annotations

import argparse
import atexit
import sys
from pathlib import Path

from . import __version__
from .proc import Cancelled


def _ctx(path: str, log_to_files: bool = True):
    from .runner import Context

    root = Path(path).expanduser()
    if not root.is_dir():
        print(f"Katalog nie istnieje: {root}", file=sys.stderr)
        raise SystemExit(2)
    return Context.create(root, log_to_files=log_to_files)


def cmd_ui(args) -> int:
    from .tui import JmrApp

    ctx = _ctx(args.dir)
    app = JmrApp(ctx)
    atexit.register(app.shutdown_all)
    try:
        app.run()
    finally:
        app.shutdown_all()
    return 0


def cmd_doctor(args) -> int:
    ctx = _ctx(args.dir, log_to_files=False)
    for line in ctx.describe():
        print(line)
    return 0 if ctx.maven and ctx.javas else 1


def cmd_build(args) -> int:
    from .runner import ServiceRunner

    ctx = _ctx(args.dir, log_to_files=False)
    ctx.system_log.write = lambda text: print(text, flush=True)
    svc = ctx.workspace.service_by_name(args.service)
    if svc is None:
        lib = ctx.workspace.project_by_name(args.service)
        if lib is None:
            print(f"Nie ma serwisu ani biblioteki '{args.service}'. Dostępne: "
                  + ", ".join([s.name for s in ctx.workspace.services] + [p.name for p in ctx.workspace.libraries]))
            return 2
        return 0 if ctx.builder.install_in_place(lib, lambda l: print(l, flush=True)) else 1
    r = ServiceRunner(svc, ctx)
    r.log.write = lambda text: print(text, flush=True)
    if args.run:
        r.start(build=True)
        try:
            while r.thread and r.thread.is_alive():
                r.thread.join(0.5)
        except KeyboardInterrupt:
            r.stop(wait=True)
        return 0 if r.state != "failed" else 1
    r._run(build=True, run=False)
    print(f"[jmr] stan: {r.state} {r.message}")
    return 0 if r.state != "failed" else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jmr", description="Java Microservices Runner: uruchamia mikroserwisy Spring Boot z katalogu, bez IDE.")
    p.add_argument("--version", action="version", version=f"jmr {__version__}")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("doctor", help="pokaż wykryte JDK, Mavena, serwisy i biblioteki")
    d.add_argument("dir", nargs="?", default=".")
    b = sub.add_parser("build", help="zbuduj serwis (z automatycznym budowaniem brakujących bibliotek) bez TUI")
    b.add_argument("service")
    b.add_argument("dir", nargs="?", default=".")
    b.add_argument("--run", action="store_true", help="po buildzie uruchom serwis w tym terminalu")
    u = sub.add_parser("ui", help="interfejs terminalowy (domyślnie)")
    u.add_argument("dir", nargs="?", default=".")
    argv = sys.argv[1:] if argv is None else argv
    if not argv or (argv[0] not in ("doctor", "build", "ui", "-h", "--help", "--version")):
        argv = ["ui", *argv]
    args = p.parse_args(argv)
    try:
        return {"doctor": cmd_doctor, "build": cmd_build, "ui": cmd_ui}[args.cmd](args)
    except Cancelled:
        return 130
