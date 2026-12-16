from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.css.query import NoMatches
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Footer, Header, Label, ListItem, ListView, Log, Static

from .external import ExternalWatch
from .groups import GroupView, start_all_targets
from .proc import LogBuffer
from .vcs import FETCH, PULL, RepoSet, summarize
from .settings import SettingsError
from .tui_groups import GroupEditor, MembershipEditor
from .runner import ACTIVE, BUILDING, FAILED, RUNNING, STARTING, STOPPED, STOPPING, TESTING, Context, ServiceRunner

EXTERNAL_STYLE = ("☠", "magenta", "działa poza JMR")
KILL_CONFIRM_SECONDS = 4.0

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
        Binding("R", "rebuild", "Przebuduj i restart", show=False),
        Binding("b", "build", "Build"),
        Binding("t", "test", "Testy"),
        Binding("o", "start_only", "Tylko ta grupa"),
        Binding("g", "group", "Grupy"),
        Binding("n", "new_group", "Nowa grupa", show=False),
        Binding("d", "delete_group", "Usuń grupę", show=False),
        Binding("k", "kill_external", "Ubij obcy proces"),
        Binding("a", "start_all", "Start wszystkie"),
        Binding("X", "stop_all", "Stop wszystkie"),
        Binding("f", "git_fetch", "Fetch"),
        Binding("p", "git_pull", "Pull"),
        Binding("c", "copy_log", "Kopiuj log"),
        Binding("l", "clear_log", "Wyczyść"),
        Binding("q", "quit", "Wyjście"),
        Binding("right", "expand", "Rozwiń konfiguracje", show=False),
        Binding("left", "collapse", "Zwiń konfiguracje", show=False),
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
        self.external = ExternalWatch(self.runners)
        self.kill_armed: tuple[str, int, float] | None = None
        self.delete_armed: tuple[str, float] | None = None
        self.group_names: list[str] = []
        self.autostart: tuple[str, bool] | None = None
        self.expanded: set[str] = set()

    def variants(self, base: str) -> list[ServiceRunner]:
        return [r for r in self.runners.values() if r.service.base == base and r.service.variant]

    @property
    def store(self):
        return self.ctx.settings

    def group(self, name: str) -> GroupView | None:
        members = self.store.groups.get(name) if self.store else None
        return None if members is None else GroupView.resolve(name, members, self.runners)

    def _items(self) -> list[ListItem]:
        self.group_names = list(self.store.groups) if self.store else []
        items: list[ListItem] = []
        if self.group_names:
            items.append(SectionItem(f"GRUPY ({len(self.group_names)})  g = edytuj, n = nowa"))
            items += [EntryItem(f"grp:{n}") for n in self.group_names]
        items.append(SectionItem(f"SERWISY ({len(self.runners)})"))
        seen: set[str] = set()
        for name, r in self.runners.items():
            if not r.service.variant:
                items.append(EntryItem(f"svc:{name}"))
            elif r.service.base not in seen:
                seen.add(r.service.base)
                items.append(EntryItem(f"var:{r.service.base}"))
                if r.service.base in self.expanded:
                    items += [EntryItem(f"svc:{v.name}") for v in self.variants(r.service.base)]
        if self.libs:
            items.append(SectionItem(f"BIBLIOTEKI ({len(self.libs)})"))
            items += [EntryItem(f"lib:{n}") for n in self.libs]
        items.append(SectionItem("JMR"))
        items.append(EntryItem("jmr"))
        return items

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        items = self._items()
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
        if self.autostart:
            name, exclusive = self.autostart
            if self.group(name) is None:
                self.notify(f"Nie ma grupy '{name}'. Dostępne: {', '.join(self.group_names) or 'brak'}", severity="error")
            else:
                self._select(f"grp:{name}")
                self._group_start(name, build=True, exclusive=exclusive)
        threading.Thread(target=self.git.refresh_all, kwargs={"jobs": self.ctx.config.git_jobs}, daemon=True).start()
        self.external.start()
        self.set_interval(0.15, self._tick)
        self._tick()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if isinstance(event.item, EntryItem):
            self.selected = event.item.key
            self.shown = (0, -1)
            self._tick()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if isinstance(event.item, EntryItem) and event.item.key.startswith("var:"):
            self.toggle_variants(event.item.key[4:])
        elif isinstance(event.item, EntryItem) and event.item.key.startswith("svc:"):
            r = self.runners[event.item.key[4:]]
            if r.active:
                r.stop()
            else:
                r.start(build=True)
        elif isinstance(event.item, EntryItem) and event.item.key.startswith("grp:"):
            g = self.group(event.item.key[4:])
            if g and g.active:
                g.stop()
            elif g:
                self._group_start(g.name, build=True)

    def toggle_variants(self, base: str, expand: bool | None = None) -> None:
        if expand is None:
            expand = base not in self.expanded
        if expand == (base in self.expanded):
            return
        (self.expanded.add if expand else self.expanded.discard)(base)
        self.run_worker(self._rebuild_list(f"var:{base}"))

    def action_expand(self) -> None:
        r = self._current_runner()
        base = self.selected[4:] if self.selected.startswith("var:") else (r.service.base if r and r.service.variant else None)
        if base:
            self.toggle_variants(base, expand=True)

    def action_collapse(self) -> None:
        r = self._current_runner()
        base = self.selected[4:] if self.selected.startswith("var:") else (r.service.base if r and r.service.variant else None)
        if base:
            self.toggle_variants(base, expand=False)

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if isinstance(self.screen, ModalScreen) and action in {b.action for b in self.BINDINGS}:
            return False
        return True

    def _select(self, key: str) -> None:
        lv = self.query_one("#list", ListView)
        for i, item in enumerate(lv.children):
            if isinstance(item, EntryItem) and item.key == key:
                lv.index = i
                self.selected = key
                self.shown = (0, -1)
                return

    async def _rebuild_list(self, select: str | None = None) -> None:
        lv = self.query_one("#list", ListView)
        keep = select or self.selected
        await lv.clear()
        await lv.extend(self._items())
        if keep.startswith("grp:") and keep[4:] not in self.group_names:
            keep = "jmr"
        self._select(keep)
        self._tick()

    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)
        system_copy(text)

    def _buffer(self, key: str) -> LogBuffer:
        if key.startswith("var:"):
            variants = self.variants(key[4:])
            return next((v.log for v in variants if v.active), variants[0].log) if variants else self.ctx.system_log
        if key.startswith("svc:"):
            return self.runners[key[4:]].log
        if key.startswith("lib:"):
            buf = self.ctx.library_logs.get(key[4:])
            if buf is None:
                buf = self.ctx.library_logs[key[4:]] = LogBuffer()
            return buf
        return self.ctx.system_log

    def _render_entry(self, key: str) -> Text:
        if key.startswith("grp:"):
            g = self.group(key[4:])
            t = Text()
            if g is None:
                return t
            if g.failed:
                icon, color = "✗", "red"
            elif g.runners and g.running == len(g.runners):
                icon, color = "●", "green"
            elif g.active:
                icon, color = "◐", "yellow"
            else:
                icon, color = "▶", "grey50"
            t.append(f"{icon} ", style=color)
            t.append(f"{g.name[:26]:<26}", style="bold")
            t.append(f" {g.running}/{len(g.runners)}", style="green" if g.running else "grey50")
            if g.missing:
                t.append(" ?", style="yellow")
            return t
        if key.startswith("var:"):
            base = key[4:]
            variants = self.variants(base)
            running = sum(v.state == RUNNING for v in variants)
            if any(v.state == FAILED for v in variants):
                icon, color = "✗", "red"
            elif running:
                icon, color = "●", "green"
            elif any(v.active for v in variants):
                icon, color = "◐", "yellow"
            elif any(v.external for v in variants):
                icon, color = EXTERNAL_STYLE[:2]
            else:
                icon, color = "○", "grey50"
            t = Text()
            t.append("▾ " if base in self.expanded else "▸ ", style="bold")
            t.append(f"{icon} ", style=color)
            t.append(f"{base[:24]:<24}", style="bold" if running else "")
            t.append(f" {running}/{len(variants)} konf.", style="green" if running else "grey50")
            return t
        if key.startswith("svc:"):
            r = self.runners[key[4:]]
            foreign = r.external is not None and not r.active
            icon, color, _ = EXTERNAL_STYLE if foreign else STATE_STYLE[r.state]
            t = Text()
            if r.service.variant:
                t.append("  ↳ ", style="grey50")
                t.append(f"{icon} ", style=color)
                t.append(f"{r.service.variant[:24]:<24}", style="bold" if r.state == RUNNING else "")
            else:
                t.append(f"{icon} ", style=color)
                t.append(f"{r.name[:28]:<28}", style="bold" if r.state == RUNNING else "")
            if r.port:
                t.append(f" :{r.port}", style="bold green")
            elif foreign and r.external.ports:
                t.append(f" :{r.external.ports[0]}", style="bold magenta")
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
        if key.startswith("grp:"):
            g = self.group(key[4:])
            if g is None:
                return t
            t.append(f"Grupa {g.name}: ", style="bold")
            t.append(g.summary())
            for r in g.runners:
                icon, color, label = EXTERNAL_STYLE if r.external and not r.active else STATE_STYLE[r.state]
                t.append(f"\n {icon} ", style=color)
                t.append(f"{r.name}  ")
                t.append(label + (f" :{r.port}" if r.port else ""), style="grey50")
            for m in g.missing:
                t.append(f"\n ? {m}  ", style="yellow")
                t.append("brak w tym katalogu", style="grey50")
            if not g.members:
                t.append("\n'g' = dodaj serwisy", style="grey50")
            t.append("\ns/x/r = start/stop/restart grupy, o = tylko ta grupa, g = edytuj, d d = usuń", style="grey50")
            return t
        if key.startswith("var:"):
            variants = self.variants(key[4:])
            t.append(f"{key[4:]}: ", style="bold")
            t.append(f"{len(variants)} konfiguracji uruchomieniowych z IntelliJ (.run/)")
            for v in variants:
                icon, color, label = EXTERNAL_STYLE if v.external and not v.active else STATE_STYLE[v.state]
                t.append(f"\n {icon} ", style=color)
                t.append(f"{v.service.variant}  ")
                port = v.port or v.expected_port
                t.append(label + (f" :{port}" if port else "") + (f"  profile: {v.profiles}" if v.profiles else ""),
                         style="grey50")
            t.append("\nEnter/→ = rozwiń, ← = zwiń. Start, ustawienia i grupy osobno dla każdej konfiguracji.",
                     style="grey50")
            t.append("\nx = zatrzymaj wszystkie konfiguracje", style="grey50")
            return t
        if key.startswith("svc:"):
            r = self.runners[key[4:]]
            _, color, label = EXTERNAL_STYLE if r.external and not r.active else STATE_STYLE[r.state]
            if r.variant:
                t.append("Konfiguracja: ", style="bold")
                t.append(r.variant.describe(self.ctx.root))
                t.append("\n")
            t.append("Stan: ")
            t.append(label, style=f"bold {color}")
            if r.message:
                t.append(f"  ({r.message})", style=color if r.state == FAILED else "")
            if r.external:
                ext = r.external
                t.append("\nPoza JMR: ", style="bold magenta")
                t.append(ext.describe(), style="magenta")
                t.append(f"\n  {ext.display_command[:160]}", style="grey50")
                armed = (self.kill_armed is not None and self.kill_armed[:2] == (r.name, ext.pid)
                         and time.monotonic() - self.kill_armed[2] < KILL_CONFIRM_SECONDS)
                t.append("\n  'k' jeszcze raz = ubij ☠" if armed else "\n  'k' = ubij ten proces ☠",
                         style="bold red" if armed else "grey50")
            t.append(f"\nJava: {r.java_major()}")
            if r.java:
                t.append(f"  {r.java.home}", style="grey50")
            ports = ", ".join(map(str, r.ports)) or (f"{r.expected_port} (z konfiguracji)" if r.expected_port else "—")
            t.append(f"\nPort: {ports}")
            t.append(f"\nKatalog: {r.service.dir}", style="grey50")
            groups = self.store.groups_of(r.name) if self.store else []
            t.append(f"\nGrupy: {', '.join(groups) if groups else '— (g = dodaj do grupy)'}", style="grey50")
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
        if self.selected.startswith("var:"):
            title = f"{title} · log {next((v.service.variant for v in self.variants(title) if v.log is buf), '')}"
        if self.selected.startswith("grp:"):
            title = f"grupa {title} · log JMR"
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

    def _need_variant(self) -> bool:
        if self.selected.startswith("var:"):
            self.notify("Wybierz konfigurację (Enter rozwija listę)", severity="warning")
            return True
        return False

    def _current_group(self) -> GroupView | None:
        return self.group(self.selected[4:]) if self.selected.startswith("grp:") else None

    def _group_start(self, name: str, build: bool, exclusive: bool = False) -> None:
        g = self.group(name)
        if g is None:
            return
        if not g.runners:
            self.notify(f"Grupa {g.name} nie ma serwisów z tego katalogu (g = edytuj)", severity="warning")
            return
        started, stopped = g.start_exclusive(self.runners, build) if exclusive else (g.start(build), [])
        log = f"[grupy] start {g.name}: {', '.join(started) or 'wszystko już działa'}"
        if stopped:
            log += f"; zatrzymuję spoza grupy: {', '.join(stopped)}"
        self.ctx.system_log.write(log)
        if started or stopped:
            self.notify(f"Grupa {g.name}: startuje {len(started)}" + (f", zatrzymuję {len(stopped)} spoza grupy" if stopped else ""))
        else:
            self.notify(f"Grupa {g.name} już działa", severity="warning")

    def action_start(self) -> None:
        if self._need_variant():
            return
        if self.selected.startswith("grp:"):
            self._group_start(self.selected[4:], build=True)
            return
        r = self._current_runner()
        if r and not r.start(build=True):
            self.notify(f"{r.name} już działa", severity="warning")

    def action_start_fast(self) -> None:
        if self._need_variant():
            return
        if self.selected.startswith("grp:"):
            self._group_start(self.selected[4:], build=False)
            return
        r = self._current_runner()
        if r and not r.start(build=False):
            self.notify(f"{r.name} już działa", severity="warning")

    def action_rebuild(self) -> None:
        r = self._current_runner()
        if r is None:
            self.notify("'R' działa na serwisie: build bez sprawdzania zmian i (re)start", severity="warning")
            return
        r.restart(build=True, force=True)

    def action_start_only(self) -> None:
        if self.selected.startswith("grp:"):
            self._group_start(self.selected[4:], build=True, exclusive=True)
        else:
            self.notify("'o' działa na grupie: uruchamia ją i zatrzymuje resztę", severity="warning")

    def action_stop(self) -> None:
        if self.selected.startswith("var:"):
            for v in self.variants(self.selected[4:]):
                v.stop()
            return
        g = self._current_group()
        if g:
            stopped = g.stop()
            self.ctx.system_log.write(f"[grupy] stop {g.name}: {', '.join(stopped) or 'nic nie działało'}")
            return
        r = self._current_runner()
        if r:
            r.stop()

    def action_restart(self) -> None:
        g = self._current_group()
        if g:
            self.ctx.system_log.write(f"[grupy] restart {g.name}: {', '.join(g.restart(True))}")
            return
        r = self._current_runner()
        if r:
            r.restart(build=True)

    def action_group(self) -> None:
        if self.store is None or self._need_variant():
            return
        if self.selected.startswith("svc:"):
            name = self.selected[4:]
            self.push_screen(MembershipEditor(name, list(self.store.groups), self.store.groups_of(name)),
                             lambda groups: self._set_membership(name, groups))
        elif self.selected.startswith("grp:"):
            g = self.group(self.selected[4:])
            if g:
                self.push_screen(GroupEditor(list(self.runners), set(self.store.groups), g.name, g.members),
                                 lambda res: self._group_edited(res, g.name))
        else:
            self.action_new_group()

    def action_new_group(self) -> None:
        if self.store is None:
            return
        preset = [self.selected[4:]] if self.selected.startswith("svc:") else []
        self.push_screen(GroupEditor(list(self.runners), set(self.store.groups), None, preset),
                         lambda res: self._group_edited(res, None))

    def action_delete_group(self) -> None:
        g = self._current_group()
        if g is None:
            return
        now = time.monotonic()
        armed = self.delete_armed
        if not (armed and armed[0] == g.name and now - armed[1] < KILL_CONFIRM_SECONDS):
            self.delete_armed = (g.name, now)
            self.notify(f"Usunąć grupę {g.name}? Naciśnij 'd' jeszcze raz (serwisy zostają).", severity="warning",
                        timeout=KILL_CONFIRM_SECONDS)
            return
        self.delete_armed = None
        self._group_edited(("delete", g.name), g.name)

    def _group_edited(self, result, old: str | None) -> None:
        if not result:
            return
        try:
            if result[0] == "delete":
                self.store.delete_group(result[1])
                self.ctx.system_log.write(f"[grupy] usunięto {result[1]}")
                self.notify(f"Usunięto grupę {result[1]}")
                self.run_worker(self._rebuild_list())
                return
            _, name, members = result
            name = self.store.save_group(name, members, old)
        except SettingsError as e:
            self.notify(str(e), severity="error")
            return
        self.ctx.system_log.write(f"[grupy] {name}: {', '.join(members) or 'pusta'}")
        self.notify(f"Zapisano grupę {name} ({len(members)} serwisów)")
        self.run_worker(self._rebuild_list(f"grp:{name}"))

    def _set_membership(self, service: str, groups: list[str] | None) -> None:
        if groups is None:
            return
        try:
            self.store.set_membership(service, groups)
        except SettingsError as e:
            self.notify(str(e), severity="error")
            return
        self.notify(f"{service}: " + (f"w grupach {', '.join(groups)}" if groups else "bez grup"))
        if list(self.store.groups) != self.group_names:
            self.run_worker(self._rebuild_list())

    def action_build(self) -> None:
        if self._need_variant():
            return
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

    def action_kill_external(self) -> None:
        r = self._current_runner()
        if r is None:
            return
        ext = r.external
        if ext is None:
            self.notify(f"{r.name} nie działa poza JMR", severity="warning")
            return
        now = time.monotonic()
        armed = self.kill_armed
        if not (armed and armed[0] == r.name and armed[1] == ext.pid and now - armed[2] < KILL_CONFIRM_SECONDS):
            self.kill_armed = (r.name, ext.pid, now)
            self.notify(f"☠ Ubić {r.name}: {ext.describe()}? Naciśnij 'k' jeszcze raz.", severity="warning",
                        timeout=KILL_CONFIRM_SECONDS)
            return
        self.kill_armed = None

        def go() -> None:
            ok, text = r.kill_external()
            self.call_from_thread(self.notify, f"{r.name}: PID {ext.pid} {text}" if ok else f"{r.name}: {text}",
                                  severity="information" if ok else "error")
            self.external.poke()

        threading.Thread(target=go, daemon=True).start()

    def action_start_all(self) -> None:
        for r in start_all_targets(self.runners):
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
        self.external.stop()
        for r in self.runners.values():
            if r.active:
                r.kill_now()
