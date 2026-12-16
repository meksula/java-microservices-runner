from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, SelectionList

from .settings import SettingsError, group_name

MODAL_CSS = """
GroupEditor, MembershipEditor { align: center middle; }
#dialog { width: 64; height: auto; max-height: 90%; padding: 1 2; border: thick $primary; background: $surface; }
#dialog > Label { margin-bottom: 1; }
#dialog SelectionList { height: auto; max-height: 20; margin: 1 0; }
#dialog #error { color: $error; height: auto; margin: 0; }
#buttons { height: auto; align-horizontal: right; }
#buttons Button { margin-left: 1; }
"""


class GroupEditor(ModalScreen):
    """Create, rename, change members of or delete a group. Result: ("save", name, services) / ("delete", name) / None."""

    DEFAULT_CSS = MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Anuluj")]

    def __init__(self, services: list[str], existing: set[str], name: str | None = None,
                 members: list[str] | None = None) -> None:
        super().__init__()
        self.services = services
        self.existing = existing
        self.old = name
        self.members = members or []

    def compose(self) -> ComposeResult:
        extra = [m for m in self.members if m not in self.services]
        with Vertical(id="dialog"):
            yield Label(f"Grupa: {self.old}" if self.old else "Nowa grupa serwisów", classes="title")
            yield Input(value=self.old or "", placeholder="nazwa grupy, np. e2e zamówień", id="name")
            yield SelectionList[str](*[(s, s, s in self.members) for s in self.services + extra], id="members")
            yield Label("", id="error")
            with Horizontal(id="buttons"):
                if self.old:
                    yield Button("Usuń grupę", variant="error", id="delete")
                yield Button("Anuluj", id="cancel")
                yield Button("Zapisz", variant="primary", id="save")

    def on_mount(self) -> None:
        self.query_one("#name", Input).focus()

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        self.save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.save()
        elif event.button.id == "delete":
            self.dismiss(("delete", self.old))
        else:
            self.dismiss(None)

    def save(self) -> None:
        error = self.query_one("#error", Label)
        try:
            name = group_name(self.query_one("#name", Input).value)
        except SettingsError as e:
            error.update(str(e))
            return
        if name != self.old and name in self.existing:
            error.update(f"Grupa '{name}' już istnieje")
            return
        selected = set(self.query_one("#members", SelectionList).selected)
        order = self.members + [s for s in self.services if s not in self.members]
        self.dismiss(("save", name, [s for s in order if s in selected]))

    def action_cancel(self) -> None:
        self.dismiss(None)


class MembershipEditor(ModalScreen):
    """Pick the groups a service belongs to; optionally add it to a new group. Result: list of group names or None."""

    DEFAULT_CSS = MODAL_CSS
    BINDINGS = [Binding("escape", "cancel", "Anuluj")]

    def __init__(self, service: str, groups: list[str], member_of: list[str]) -> None:
        super().__init__()
        self.service = service
        self.groups = groups
        self.member_of = member_of

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(f"Grupy serwisu {self.service}")
            if self.groups:
                yield SelectionList[str](*[(g, g, g in self.member_of) for g in self.groups], id="groups")
            yield Input(placeholder="dodaj do nowej grupy (nazwa)", id="new")
            yield Label("", id="error")
            with Horizontal(id="buttons"):
                yield Button("Anuluj", id="cancel")
                yield Button("Zapisz", variant="primary", id="save")

    def on_mount(self) -> None:
        if self.groups:
            self.query_one("#groups", SelectionList).focus()
        else:
            self.query_one("#new", Input).focus()

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        self.save()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.save()
        else:
            self.dismiss(None)

    def save(self) -> None:
        chosen = list(self.query_one("#groups", SelectionList).selected) if self.groups else []
        new = self.query_one("#new", Input).value
        if new.strip():
            try:
                new = group_name(new)
            except SettingsError as e:
                self.query_one("#error", Label).update(str(e))
                return
            if new not in chosen:
                chosen.append(new)
        self.dismiss(chosen)

    def action_cancel(self) -> None:
        self.dismiss(None)
