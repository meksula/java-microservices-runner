from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Label, ListItem, ListView, Log, Static

from .proc import LogBuffer
from .vcs import FETCH, PULL, RepoSet, summarize
from .runner import ACTIVE, BUILDING, FAILED, RUNNING, STARTING, STOPPED, STOPPING, TESTING, Context, ServiceRunner

STATE_STYLE = {
    RUNNING: ("●", "green", "działa"),
    STARTING: ("◐", "yellow", "startuje"),
    BUILDING: ("⚒", "cyan", "buduje"),
    TESTING: ("⚗", "magenta", "testuje"),
    STOPPING: ("◑", "yellow", "zatrzymuje"),
    FAILED: ("✗", "red", "błąd"),
    STOPPED: ("○", "grey50", "zatrzymany"),
}


class LibState:
    def __init__(self) -> None:
        self.state = STOPPED
        self.message = ""


class EntryItem(ListItem):
    def __init__(self, key: str) -> None:
        self.key = key
        self.label = Label("")
        self.last: str | None = None
        super().__init__(self.label)


class SectionItem(ListItem):
    def __init__(self, title: str) -> None:
        super().__init__(Label(Text(title, style="bold")), disabled=True)
        self.key = None


def system_copy(text: str) -> bool:
    cmds = []
    if sys.platform == "darwin":
        cmds.append(["pbcopy"])
    elif os.name == "nt":
        cmds.append(["clip"])
    else:
        if os.environ.get("WAYLAND_DISPLAY"):
            cmds.append(["wl-copy"])
        cmds += [["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["clip.exe"]]
    for c in cmds:
        if shutil.which(c[0]):
            try:
                subprocess.run(c, input=text.encode("utf-8"), timeout=5, check=True)
                return True
            except (OSError, subprocess.SubprocessError):
                continue
    return False


class JmrApp(App):
    TITLE = "JMR · Java Microservices Runner"
    CSS = """
    #body { height: 1fr; }
    #sidebar { width: 46; border-right: tall $primary-background-lighten-1; }
    #list { height: 1fr; background: $surface; }
    #list > ListItem { padding: 0 1; }
    #list > ListItem.-disabled { color: $text-muted; padding-top: 1; background: $surface; }
    #details { height: auto; max-height: 14; padding: 0 1; border-top: solid $primary-background-lighten-1; color: $text-muted; }
    #main { width: 1fr; }
    #logtitle { height: 1; padding: 0 1; background: $primary-background; color: $text; }
    #log { height: 1fr; scrollbar-size-vertical: 1; }
    """
    BINDINGS = [
        Binding("s", "start", "Start"),
        Binding("S", "start_fast", "Start bez buildu"),
        Binding("x", "stop", "Stop"),
        Binding("r", "restart", "Restart"),
        Binding("b", "build", "Build"),
        Binding("t", "test", "Testy"),
        Binding("a", "start_all", "Start wszystkie"),
        Binding("X", "stop_all", "Stop wszystkie"),
        Binding("f", "git_fetch", "Fetch"),
        Binding("p", "git_pull", "Pull"),
        Binding("c", "copy_log", "Kopiuj log"),
        Binding("l", "clear_log", "Wyczyść"),
        Binding("q", "quit", "Wyjście"),
    ]

    def __init__(self, ctx: Context) -> None:
        super().__init__()
        self.ctx = ctx
        self.runners: dict[str, ServiceRunner] = {s.name: ServiceRunner(s, ctx) for s in ctx.workspace.services}
        self.libs: dict[str, LibState] = {p.name: LibState() for p in ctx.workspace.libraries}
        self.selected: str = "jmr"
        self.shown = (0, -1)
        self.quitting = False
        self.git = RepoSet(ctx.workspace)

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        items: list[ListItem] = [SectionItem(f"SERWISY ({len(self.runners)})")]
        items += [EntryItem(f"svc:{n}") for n in self.runners]
        if self.libs:
            items.append(SectionItem(f"BIBLIOTEKI ({len(self.libs)})"))
            items += [EntryItem(f"lib:{n}") for n in self.libs]
        items.append(SectionItem("JMR"))
        items.append(EntryItem("jmr"))
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield ListView(*items, id="list")
                yield Static("", id="details")
            with Vertical(id="main"):
                yield Static("", id="logtitle")
                yield Log(id="log", highlight=False, max_lines=50_000, auto_scroll=True)
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = str(self.ctx.root)
        for line in self.ctx.describe():
            self.ctx.system_log.write(line)
        self.ctx.system_log.write("")
        self.ctx.system_log.write("Zaznacz tekst myszką i naciśnij Ctrl+C, albo 'c' żeby skopiować cały log wybranej pozycji.")
        lv = self.query_one("#list", ListView)
        first = next((i for i, it in enumerate(lv.children) if isinstance(it, EntryItem)), None)
        if first is not None:
            lv.index = first
            self.selected = lv.children[first].key
        lv.focus()
        threading.Thread(target=self.git.refresh_all, kwargs={"jobs": self.ctx.config.git_jobs}, daemon=True).start()
        self.set_interval(0.15, self._tick)
        self._tick()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, EntryItem):
            self.selected = event.item.key
            self.shown = (0, -1)
            self._tick()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, EntryItem) and event.item.key.startswith("svc:"):
            r = self.runners[event.item.key[4:]]
            if r.active:
                r.stop()
            else:
                r.start(build=True)

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)
        system_copy(text)

    def _buffer(self, key: str) -> LogBuffer:
        if key.startswith("svc:"):
            return self.runners[key[4:]].log
        if key.startswith("lib:"):
            buf = self.ctx.library_logs.get(key[4:])
            if buf is None:
                buf = self.ctx.library_logs[key[4:]] = LogBuffer()
            return buf
        return self.ctx.system_log

    def _render_entry(self, key: str) -> Text:
        if key.startswith("svc:"):
            r = self.runners[key[4:]]
            icon, color, _ = STATE_STYLE[r.state]
            t = Text()
            t.append(f"{icon} ", style=color)
            t.append(f"{r.name[:28]:<28}", style="bold" if r.state == RUNNING else "")
            if r.port:
                t.append(f" :{r.port}", style="bold green")
            elif r.expected_port:
                t.append(f" :{r.expected_port}", style="grey50")
            return t
        if key.startswith("lib:"):
            st = self.libs[key[4:]]
            icon, color, _ = STATE_STYLE[st.state] if st.state != STOPPED else ("◇", "grey50", "")
            if st.state == STOPPED and st.message == "ok":
                icon, color = "◆", "green"
            t = Text()
            t.append(f"{icon} ", style=color)
            t.append(key[4:][:34], style="grey70")
            return t
        return Text("⚙ diagnostyka / log JMR", style="grey70")

    def _details(self) -> Text:
        key = self.selected
        t = Text()
        if key.startswith("svc:"):
            r = self.runners[key[4:]]
            _, color, label = STATE_STYLE[r.state]
            t.append("Stan: ")
            t.append(label, style=f"bold {color}")
            if r.message:
                t.append(f"  ({r.message})", style=color if r.state == FAILED else "")
            t.append(f"\nJava: {r.java_major()}")
            if r.java:
                t.append(f"  {r.java.home}", style="grey50")
            ports = ", ".join(map(str, r.ports)) or (f"{r.expected_port} (z konfiguracji)" if r.expected_port else "—")
            t.append(f"\nPort: {ports}")
            t.append(f"\nKatalog: {r.service.dir}", style="grey50")
            if r.log.file:
                t.append(f"\nLog: {r.log.file}", style="grey50")
            self._git_details(t, r.service.project.name)
        elif key.startswith("lib:"):
            p = self.ctx.workspace.project_by_name(key[4:])
            if p:
                st = self.libs[p.name]
                t.append(f"{p.root_pom.coord}\n")
                t.append(f"Java: {p.java_version() or '?'}\n")
                t.append(f"Katalog: {p.root}", style="grey50")
                self._git_details(t, p.name)
                if st.state == BUILDING:
                    t.append("\nbuduje…", style="cyan")
                t.append("\n'b' = mvn install z bieżącego stanu katalogu", style="grey50")
        else:
            t.append(f"Maven: {self.ctx.maven or 'BRAK'}\n")
            t.append(f"JDK: {', '.join(str(j.major) for j in self.ctx.javas) or 'BRAK'}")
        return t

    def _git_details(self, t: Text, project: str) -> None:
        repo = self.git.for_project(project)
        if repo is None:
            return
        t.append("\nGit: ")
        t.append(repo.status.summary() if repo.status else "…", style="bold" if repo.status and repo.status.behind else "")
        if repo.state in ("fetching", "pulling"):
            t.append(f"  ({repo.state})", style="cyan")
        elif repo.message:
            t.append(f"  ({repo.message})", style="red" if repo.state == "failed" else "grey50")

    def _git_run(self, op: str) -> None:
        if not self.git.repos:
            self.notify("Brak repozytoriów gita w tym katalogu", severity="warning")
            return
        log = self.ctx.system_log
        jobs = self.ctx.config.git_jobs
        log.write(f"[git] {op} dla {len(self.git.repos)} repozytoriów ({'po kolei' if jobs <= 1 else f'do {jobs} naraz'})")
        self.notify(f"git {op}…")

        def writer(repo):
            bufs = [log] + [r.log for r in self.runners.values() if r.service.project.name in repo.projects]
            bufs += [self._buffer(f"lib:{n}") for n in repo.projects if n in self.libs]
            return lambda line: [b.write(line) for b in bufs]

        def go() -> None:
            results = self.git.run(op, None, jobs, writer)
            level, text = summarize(op, results)
            log.write(f"[git] {text}")
            severity = {"info": "information"}.get(level, level)
            self.call_from_thread(self.notify, text, severity=severity, timeout=8)

        threading.Thread(target=go, daemon=True).start()

    def action_git_fetch(self) -> None:
        self._git_run(FETCH)

    def action_git_pull(self) -> None:
        self._git_run(PULL)

    def _tick(self) -> None:
        try:
            self._refresh_view()
        except NoMatches:
            pass

    def _refresh_view(self) -> None:
        lv = self.query_one("#list", ListView)
        for item in lv.children:
            if isinstance(item, EntryItem):
                txt = self._render_entry(item.key)
                if txt.plain != item.last or item.key.startswith("svc:"):
                    item.label.update(txt)
                    item.last = txt.plain
        self.query_one("#details", Static).update(self._details())
        buf = self._buffer(self.selected)
        title = self.selected.split(":", 1)[-1] if ":" in self.selected else "JMR"
        file = f"   {buf.file}" if buf.file else ""
        self.query_one("#logtitle", Static).update(Text.assemble((f" {title} ", "bold reverse"), (file, "grey50")))
        log = self.query_one("#log", Log)
        lines, total, reset = buf.since(*self.shown)
        if reset:
            log.clear()
        if lines:
            log.write_lines(lines)
        self.shown = (total, buf.generation)

    def _current_runner(self) -> ServiceRunner | None:
        if self.selected.startswith("svc:"):
            return self.runners[self.selected[4:]]
        return None

    def action_start(self) -> None:
        r = self._current_runner()
        if r and not r.start(build=True):
            self.notify(f"{r.name} już działa", severity="warning")

    def action_start_fast(self) -> None:
        r = self._current_runner()
        if r and not r.start(build=False):
            self.notify(f"{r.name} już działa", severity="warning")

    def action_stop(self) -> None:
        r = self._current_runner()
        if r:
            r.stop()

    def action_restart(self) -> None:
        r = self._current_runner()
        if r:
            r.restart(build=True)

    def action_build(self) -> None:
        r = self._current_runner()
        if r:
            if not r.build_only():
                self.notify(f"{r.name} jest aktywny, najpierw zatrzymaj", severity="warning")
            return
        if self.selected.startswith("lib:"):
            name = self.selected[4:]
            st = self.libs[name]
            if st.state == BUILDING:
                return
            project = self.ctx.workspace.project_by_name(name)
            buf = self._buffer(self.selected)

            def go() -> None:
                st.state = BUILDING
                try:
                    ok = self.ctx.builder.install_in_place(project, buf.write)
                except Exception as e:
                    buf.write(f"[jmr] ✗ {e!r}")
                    ok = False
                st.state = STOPPED if ok else FAILED
                st.message = "ok" if ok else "błąd"

            threading.Thread(target=go, daemon=True).start()

    def action_test(self) -> None:
        r = self._current_runner()
        if r and not r.run_tests():
            self.notify(f"{r.name} jest aktywny, najpierw zatrzymaj", severity="warning")

    def action_start_all(self) -> None:
        for r in self.runners.values():
            if not r.active:
                r.start(build=True)

    def action_stop_all(self) -> None:
        for r in self.runners.values():
            r.stop()

    def action_copy_log(self) -> None:
        text = self._buffer(self.selected).text()
        self.copy_to_clipboard(text)
        self.notify(f"Skopiowano {text.count(chr(10)) + 1 if text else 0} linii")

    def action_clear_log(self) -> None:
        self._buffer(self.selected).clear()

    async def action_quit(self) -> None:
        if self.quitting:
            self.exit()
            return
        active = [r for r in self.runners.values() if r.active]
        if not active:
            self.exit()
            return
        self.quitting = True
        self.notify(f"Zatrzymuję {len(active)} serwis(y)… (q jeszcze raz = wyjdź natychmiast)")

        def stop_all() -> None:
            ts = [threading.Thread(target=r.stop, kwargs={"wait": True}) for r in active]
            for t in ts:
                t.start()
            for t in ts:
                t.join(timeout=30)
            self.call_from_thread(self.exit)

        threading.Thread(target=stop_all, daemon=True).start()

    def shutdown_all(self) -> None:
        for r in self.runners.values():
            if r.active:
                r.kill_now()
