from __future__ import annotations

import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .deps import _git_env, git, git_toplevel
from .workspace import Project, Workspace

IDLE = "idle"
FETCHING = "fetching"
PULLING = "pulling"
FAILED = "failed"

FETCH = "fetch"
PULL = "pull"
OPS = (FETCH, PULL)

Writer = Callable[[str], None]


@dataclass
class GitStatus:
    branch: str | None = None
    upstream: str | None = None
    ahead: int = 0
    behind: int = 0
    dirty: int = 0
    head: str | None = None

    @property
    def detached(self) -> bool:
        return self.branch is None

    def summary(self) -> str:
        parts = [self.branch or f"odłączony HEAD {self.head or ''}".strip()]
        if self.upstream:
            if self.behind:
                parts.append(f"↓{self.behind}")
            if self.ahead:
                parts.append(f"↑{self.ahead}")
        elif self.branch:
            parts.append("bez upstreamu")
        if self.dirty:
            parts.append(f"✎{self.dirty}")
        return " ".join(parts)


def parse_status(text: str) -> GitStatus:
    st = GitStatus()
    for line in text.splitlines():
        if line.startswith("# branch.oid "):
            oid = line.split(" ", 2)[2]
            st.head = None if oid.startswith("(") else oid[:8]
        elif line.startswith("# branch.head "):
            head = line.split(" ", 2)[2]
            st.branch = None if head == "(detached)" else head
        elif line.startswith("# branch.upstream "):
            st.upstream = line.split(" ", 2)[2]
        elif line.startswith("# branch.ab "):
            for tok in line.split()[2:]:
                n = int(tok[1:]) if tok[1:].isdigit() else 0
                if tok.startswith("+"):
                    st.ahead = n
                elif tok.startswith("-"):
                    st.behind = n
        elif line and not line.startswith("#"):
            st.dirty += 1
    return st


def read_status(path: Path) -> GitStatus | None:
    out = git(path, "status", "--porcelain=v2", "--branch", "--untracked-files=no", timeout=30)
    return parse_status(out) if out is not None else None


def run_git(path: Path, args: list[str], timeout: float) -> tuple[int, list[str]]:
    try:
        r = subprocess.run(["git", *args], cwd=str(path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=_git_env(), encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return 124, [f"przekroczono limit czasu ({int(timeout)} s)"]
    except (OSError, subprocess.SubprocessError) as e:
        return 127, [str(e)]
    lines = [ln.rsplit("\r", 1)[-1].rstrip() for ln in r.stdout.splitlines()]
    return r.returncode, [ln for ln in lines if ln]


@dataclass(eq=False)
class Repo:
    path: Path
    name: str
    projects: list[str] = field(default_factory=list)
    state: str = IDLE
    message: str = ""
    status: GitStatus | None = None
    updated: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def refresh(self) -> None:
        self.status = read_status(self.path)

    def to_json(self) -> dict:
        st = self.status
        return {
            "repo": self.name,
            "path": str(self.path),
            "state": self.state,
            "message": self.message,
            "branch": st.branch if st else None,
            "head": st.head if st else None,
            "upstream": st.upstream if st else None,
            "ahead": st.ahead if st else 0,
            "behind": st.behind if st else 0,
            "dirty": st.dirty if st else 0,
            "summary": st.summary() if st else None,
        }


def discover(workspace: Workspace) -> list[Repo]:
    repos: dict[Path, Repo] = {}
    for p in workspace.projects:
        top = git_toplevel(p.root)
        if top is None:
            continue
        top = top.resolve()
        repo = repos.get(top)
        if repo is None:
            try:
                name = str(top.relative_to(workspace.root.resolve())) or top.name
            except ValueError:
                name = top.name
            if name == ".":
                name = top.name
            repo = repos[top] = Repo(path=top, name=name)
        repo.projects.append(p.name)
    return sorted(repos.values(), key=lambda r: r.name.lower())


@dataclass
class OpResult:
    repo: Repo
    ok: bool
    skipped: bool = False
    changed: bool = False


class RepoSet:
    """Git repositories of the workspace's projects, with fetch/pull run sequentially or in parallel."""

    def __init__(self, workspace: Workspace, fetch_timeout: float = 180, pull_timeout: float = 300) -> None:
        self.repos = discover(workspace)
        self.fetch_timeout = fetch_timeout
        self.pull_timeout = pull_timeout
        self.by_project: dict[str, Repo] = {n: r for r in self.repos for n in r.projects}

    def for_project(self, project: Project | str | None) -> Repo | None:
        if project is None:
            return None
        return self.by_project.get(project if isinstance(project, str) else project.name)

    def get(self, name: str) -> Repo | None:
        return next((r for r in self.repos if r.name == name), None)

    def refresh_all(self, jobs: int = 4) -> None:
        with ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
            list(ex.map(lambda r: r.refresh(), self.repos))

    def run(self, op: str, repos: Iterable[Repo] | None, jobs: int,
            writer: Callable[[Repo], Writer]) -> list[OpResult]:
        if op not in OPS:
            raise ValueError(f"nieznana operacja gita: {op}")
        targets = list(self.repos if repos is None else repos)
        fn = self.fetch if op == FETCH else self.pull
        if jobs <= 1 or len(targets) <= 1:
            return [fn(r, writer(r)) for r in targets]
        with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix=f"jmr-git-{op}") as ex:
            return list(ex.map(lambda r: fn(r, writer(r)), targets))

    def _begin(self, repo: Repo, state: str, log: Writer) -> bool:
        if not repo.lock.acquire(blocking=False):
            log(f"[git] {repo.name}: inna operacja gita jeszcze trwa, pomijam")
            return False
        repo.state = state
        repo.message = ""
        return True

    def _end(self, repo: Repo, ok: bool, message: str) -> None:
        repo.refresh()
        repo.state = IDLE if ok else FAILED
        repo.message = message
        repo.lock.release()

    def fetch(self, repo: Repo, log: Writer) -> OpResult:
        if not self._begin(repo, FETCHING, log):
            return OpResult(repo, ok=True, skipped=True)
        t0 = time.monotonic()
        log(f"[git] {repo.name}: git fetch --all --prune")
        try:
            code, lines = run_git(repo.path, ["fetch", "--all", "--prune"], self.fetch_timeout)
            for ln in lines:
                log(f"[git] {repo.name}:   {ln}")
            ok = code == 0
            message = "" if ok else (lines[-1] if lines else f"kod {code}")
        except Exception as e:
            ok, message = False, repr(e)
        self._end(repo, ok, message)
        if ok:
            behind = repo.status.behind if repo.status and repo.status.upstream else 0
            extra = f", do pobrania: {behind} commit(ów), zrób pull" if behind else ""
            log(f"[git] {repo.name}: ✓ fetch ({time.monotonic() - t0:.1f} s){extra}")
        else:
            log(f"[git] {repo.name}: ✗ fetch nie powiódł się: {message}")
        return OpResult(repo, ok=ok)

    def pull(self, repo: Repo, log: Writer) -> OpResult:
        if not self._begin(repo, PULLING, log):
            return OpResult(repo, ok=True, skipped=True)
        t0 = time.monotonic()
        try:
            st = read_status(repo.path)
            if st is None:
                self._end(repo, False, "nie mogę odczytać stanu repozytorium")
                log(f"[git] {repo.name}: ✗ nie mogę odczytać stanu repozytorium")
                return OpResult(repo, ok=False)
            if st.detached:
                self._end(repo, True, "odłączony HEAD, pominięto")
                log(f"[git] {repo.name}: pomijam pull, odłączony HEAD ({st.head})")
                return OpResult(repo, ok=True, skipped=True)
            if not st.upstream:
                self._end(repo, True, "brak upstreamu, pominięto")
                log(f"[git] {repo.name}: pomijam pull, gałąź {st.branch} nie śledzi gałęzi zdalnej")
                return OpResult(repo, ok=True, skipped=True)
            before = (git(repo.path, "rev-parse", "HEAD", timeout=15) or "").strip()
            log(f"[git] {repo.name}: git pull --ff-only ({st.branch} ← {st.upstream})")
            code, lines = run_git(repo.path, ["pull", "--ff-only", "--no-rebase"], self.pull_timeout)
            for ln in lines:
                log(f"[git] {repo.name}:   {ln}")
            after = (git(repo.path, "rev-parse", "HEAD", timeout=15) or "").strip()
            ok = code == 0
            changed = ok and bool(before) and before != after
            if ok:
                if changed:
                    n = (git(repo.path, "rev-list", "--count", f"{before}..{after}", timeout=15) or "?").strip()
                    message = f"pobrano {n} commit(ów)"
                else:
                    message = "aktualne"
            else:
                message = _pull_hint(lines, st) or (lines[-1] if lines else f"kod {code}")
        except Exception as e:
            ok, changed, message = False, False, repr(e)
        repo.updated = repo.updated or changed
        self._end(repo, ok, message)
        if ok:
            log(f"[git] {repo.name}: ✓ pull ({time.monotonic() - t0:.1f} s): {message}")
        else:
            log(f"[git] {repo.name}: ✗ pull nie powiódł się: {message}")
        return OpResult(repo, ok=ok, changed=changed)


def _pull_hint(lines: list[str], st: GitStatus) -> str | None:
    text = "\n".join(lines).lower()
    if "not possible to fast-forward" in text or "diverg" in text:
        return f"gałąź {st.branch} rozjechała się z {st.upstream} (↑{st.ahead} ↓{st.behind}), zrób merge/rebase ręcznie"
    if "would be overwritten" in text or "commit your changes or stash" in text:
        return "lokalne zmiany kolidują z przychodzącymi, zrób commit albo stash"
    if "could not read from remote" in text or "authentication" in text or "permission denied" in text:
        return "brak dostępu do zdalnego repozytorium (klucz SSH / token)"
    return None


def summarize(op: str, results: list[OpResult]) -> tuple[str, str]:
    """Returns (level, text) for a notice after a batch operation."""
    failed = [r.repo.name for r in results if not r.ok]
    skipped = sum(1 for r in results if r.skipped)
    changed = [r.repo.name for r in results if r.changed]
    total = len(results)
    if not total:
        return "warning", "Brak repozytoriów gita w tym katalogu"
    parts = [f"{op}: {total - len(failed)}/{total} OK"]
    if op == PULL and changed:
        parts.append(f"zaktualizowane: {', '.join(changed)}")
    if skipped:
        parts.append(f"pominięte: {skipped}")
    if failed:
        parts.append(f"błędy: {', '.join(failed)}")
        return "error", ", ".join(parts)
    return "info", ", ".join(parts)
