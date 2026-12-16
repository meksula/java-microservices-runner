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


def _service(ctx, name: str, run: bool):
    """A service by name; a service split into run-configuration variants builds and tests as its first variant."""
    svc = ctx.workspace.service_by_name(name)
    if svc is not None:
        return svc
    variants = ctx.workspace.variants_of(name)
    if not variants:
        return None
    if run:
        print(f"'{name}' ma kilka konfiguracji uruchomieniowych, wybierz jedną: "
              + ", ".join(f"'{v.name}'" for v in variants))
        raise SystemExit(2)
    return variants[0]


def cmd_ui(args) -> int:
    from .tui import JmrApp

    ctx = _ctx(args.dir)
    app = JmrApp(ctx)
    if args.group:
        app.autostart = (args.group, args.only)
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
    svc = _service(ctx, args.service, run=args.run)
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
        r.start(build=True, force=args.force)
        try:
            while r.thread and r.thread.is_alive():
                r.thread.join(0.5)
        except KeyboardInterrupt:
            r.stop(wait=True)
        return 0 if r.state != "failed" else 1
    r._run(build=True, run=False, force=args.force or not args.run)
    print(f"[jmr] stan: {r.state} {r.message}")
    return 0 if r.state != "failed" else 1


def cmd_test(args) -> int:
    from .runner import TESTING, ServiceRunner

    ctx = _ctx(args.dir, log_to_files=False)
    ctx.system_log.write = lambda text: print(text, flush=True)
    svc = _service(ctx, args.service, run=False)
    if svc is None:
        print(f"Nie ma serwisu '{args.service}'. Dostępne: " + ", ".join(s.name for s in ctx.workspace.services))
        return 2
    r = ServiceRunner(svc, ctx)
    r.log.write = lambda text: print(text, flush=True)
    r.state = TESTING
    r._run_tests()
    return 0 if r.state != "failed" else 1


def cmd_env(args) -> int:
    import json

    from .config import load_config
    from .toolchain import detect_javas, detect_maven, local_repository, python_info

    root = Path(args.dir).expanduser() if args.dir else None
    config = load_config(root) if root and root.is_dir() else None
    javas = detect_javas(config.java_homes if config else None)
    maven = detect_maven(config.maven if config else None)
    data = {
        "javas": [{"major": j.major, "version": j.version, "home": str(j.home), "source": j.source} for j in javas],
        "maven": {"command": list(maven.command), "version": maven.version, "source": maven.source, "label": str(maven)} if maven else None,
        "localRepo": str(local_repository()),
        "python": python_info(),
        "jmr": __version__,
    }
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(f"JMR {__version__}, Python {data['python']}")
        print(f"Maven: {maven} [{maven.source}]" if maven else "Maven: nie znaleziono")
        print(f"Lokalne repo Mavena: {data['localRepo']}")
        for j in javas:
            print(f"  • {j.major:>3}  {j.version:<14} {j.home}  [{j.source}]")
    return 0 if maven and javas else 1


def _repos(args):
    from .config import load_config
    from .vcs import RepoSet
    from .workspace import scan

    root = Path(args.dir).expanduser().resolve()
    if not root.is_dir():
        print(f"Katalog nie istnieje: {root}", file=sys.stderr)
        raise SystemExit(2)
    config = load_config(root)
    return config, RepoSet(scan(root, config))


def cmd_git(args) -> int:
    import threading

    from .vcs import summarize

    config, repos = _repos(args)
    if not repos.repos:
        print("Brak repozytoriów gita w tym katalogu.")
        return 1
    if args.cmd == "status":
        repos.refresh_all(config.git_jobs)
        width = max(len(r.name) for r in repos.repos)
        for r in repos.repos:
            print(f"{r.name:<{width}}  {r.status.summary() if r.status else '?'}")
        return 0
    jobs = 1 if args.seq else (args.jobs or config.git_jobs)
    lock = threading.Lock()

    def writer(_repo):
        def write(line: str) -> None:
            with lock:
                print(line, flush=True)
        return write

    results = repos.run(args.cmd, None, jobs, writer)
    level, text = summarize(args.cmd, results)
    print(f"[git] {text}")
    return 1 if level == "error" else 0


def cmd_groups(args) -> int:
    from .config import load_config
    from .settings import SettingsStore
    from .workspace import scan

    root = Path(args.dir).expanduser().resolve()
    if not root.is_dir():
        print(f"Katalog nie istnieje: {root}", file=sys.stderr)
        return 2
    store = SettingsStore(root)
    for w in store.warnings:
        print(f"⚠ {w}", file=sys.stderr)
    if not store.groups:
        print("Brak grup. Utwórz je w TUI (g / n) albo w aplikacji macOS; zapisują się w .jmr/settings.json.")
        return 0
    services = {s.name for s in scan(root, load_config(root)).services}
    for name, members in store.groups.items():
        listed = ", ".join(m if m in services else f"{m} (brak)" for m in members) or "pusta"
        print(f"{name}: {listed}")
    return 0


def cmd_serve(args) -> int:
    from .server import run

    return run(_ctx(args.dir))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jmr", description="Java Microservices Runner: uruchamia mikroserwisy Spring Boot z katalogu, bez IDE.")
    p.add_argument("--version", action="version", version=f"jmr {__version__}")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("doctor", help="pokaż wykryte JDK, Mavena, serwisy i biblioteki")
    d.add_argument("dir", nargs="?", default=".")
    b = sub.add_parser("build", help="zbuduj serwis (z automatycznym budowaniem brakujących bibliotek) bez TUI")
    b.add_argument("service")
    b.add_argument("dir", nargs="?", default=".")
    b.add_argument("--run", action="store_true", help="po buildzie uruchom serwis w tym terminalu (build pomijany, gdy kod się nie zmienił)")
    b.add_argument("--force", action="store_true", help="z --run: buduj zawsze, nawet gdy nic się nie zmieniło")
    t = sub.add_parser("test", help="uruchom same testy serwisu (mvn test) bez TUI")
    t.add_argument("service")
    t.add_argument("dir", nargs="?", default=".")
    u = sub.add_parser("ui", help="interfejs terminalowy (domyślnie)")
    u.add_argument("dir", nargs="?", default=".")
    u.add_argument("-g", "--group", help="od razu uruchom grupę serwisów o tej nazwie")
    u.add_argument("--only", action="store_true", help="razem z --group: zatrzymaj serwisy spoza grupy")
    gr = sub.add_parser("groups", help="pokaż grupy serwisów zapisane w .jmr/settings.json")
    gr.add_argument("dir", nargs="?", default=".")
    e = sub.add_parser("env", help="pokaż wykryte JDK i Mavena (bez skanowania projektów)")
    e.add_argument("dir", nargs="?", default=None)
    e.add_argument("--json", action="store_true")
    sv = sub.add_parser("serve", help="tryb bez interfejsu: komendy i zdarzenia JSON na stdin/stdout (dla aplikacji macOS)")
    sv.add_argument("dir", nargs="?", default=".")
    for name, help_ in (("fetch", "git fetch --all --prune we wszystkich repozytoriach z katalogu"),
                        ("pull", "git pull --ff-only we wszystkich repozytoriach z katalogu"),
                        ("status", "gałąź i stan (↓ do pobrania, ↑ do wypchnięcia, ✎ zmiany) każdego repozytorium")):
        g = sub.add_parser(name, help=help_)
        g.add_argument("dir", nargs="?", default=".")
        if name != "status":
            g.add_argument("-j", "--jobs", type=int, default=None, help="ile repozytoriów naraz (domyślnie git_jobs z jmr.toml, czyli 4)")
            g.add_argument("--seq", action="store_true", help="po kolei, jedno repozytorium naraz")
    argv = sys.argv[1:] if argv is None else argv
    if not argv or (argv[0] not in ("doctor", "build", "test", "ui", "groups", "serve", "env", "fetch", "pull", "status", "-h", "--help", "--version")):
        argv = ["ui", *argv]
    args = p.parse_args(argv)
    try:
        return {"doctor": cmd_doctor, "build": cmd_build, "test": cmd_test, "ui": cmd_ui, "groups": cmd_groups, "serve": cmd_serve, "env": cmd_env,
                "fetch": cmd_git, "pull": cmd_git, "status": cmd_git}[args.cmd](args)
    except Cancelled:
        return 130
