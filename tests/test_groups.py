import json

import pytest

from jmr.groups import GroupView
from jmr.runner import RUNNING, Context, ServiceRunner
from jmr.server import Server
from jmr.settings import RunSettings, SettingsError, SettingsStore

from test_server import SVC_POM, Pipe, workspace


def test_store_groups_roundtrip(tmp_path):
    store = SettingsStore(tmp_path)
    store.set("orders", RunSettings(xmx="1G"))
    assert store.save_group("  e2e   zamówienia ", ["orders", "billing", "orders", " "]) == "e2e zamówienia"
    store.save_group("payments", ["billing"])
    data = json.loads((tmp_path / ".jmr" / "settings.json").read_text())
    assert data["groups"] == [{"name": "e2e zamówienia", "services": ["orders", "billing"]},
                              {"name": "payments", "services": ["billing"]}]
    assert data["services"]["orders"]["xmx"] == "1G"
    again = SettingsStore(tmp_path)
    assert list(again.groups) == ["e2e zamówienia", "payments"]
    assert again.groups_of("billing") == ["e2e zamówienia", "payments"]
    assert again.get("orders").xmx == "1G"


def test_store_rename_keeps_order_and_rejects_duplicates(tmp_path):
    store = SettingsStore(tmp_path)
    store.save_group("a", ["x"])
    store.save_group("b", ["y"])
    store.save_group("c", ["z"])
    store.save_group("B2", ["y", "x"], old_name="b")
    assert list(store.groups) == ["a", "B2", "c"]
    with pytest.raises(SettingsError):
        store.save_group("a", [], old_name="c")
    with pytest.raises(SettingsError):
        store.save_group("q", [], old_name="missing")
    with pytest.raises(SettingsError):
        store.save_group("   ", [])
    with pytest.raises(SettingsError):
        store.save_group("ok", "orders")
    assert store.delete_group("a") and not store.delete_group("a")
    assert list(SettingsStore(tmp_path).groups) == ["B2", "c"]


def test_membership(tmp_path):
    store = SettingsStore(tmp_path)
    store.save_group("a", ["x", "orders"])
    store.save_group("b", ["orders"])
    store.set_membership("orders", ["b", "nowa"])
    assert store.groups == {"a": ["x"], "b": ["orders"], "nowa": ["orders"]}
    store.set_membership("orders", [])
    assert store.groups_of("orders") == []


def test_broken_groups_warn(tmp_path):
    (tmp_path / ".jmr").mkdir()
    (tmp_path / ".jmr" / "settings.json").write_text(
        '{"groups": [{"name": ""}, {"name": "ok", "services": ["a"]}, {"name": "ok"}, "junk"]}')
    store = SettingsStore(tmp_path)
    assert store.groups == {"ok": ["a"]}
    assert len(store.warnings) == 3
    (tmp_path / ".jmr" / "settings.json").write_text('{"groups": {"dict": ["a", "b"]}}')
    assert SettingsStore(tmp_path).groups == {"dict": ["a", "b"]}


def two_services(tmp_path):
    workspace(tmp_path)
    (tmp_path / "billing" / "src" / "main" / "resources").mkdir(parents=True)
    (tmp_path / "billing" / "pom.xml").write_text(SVC_POM.replace("orders", "billing"))
    return Context.create(tmp_path, log_to_files=False)


class FakeRunner:
    def __init__(self, name, active=False):
        self.name = name
        self.state = RUNNING if active else "stopped"
        self.external = None
        self.calls = []

    @property
    def active(self):
        return self.state != "stopped"

    def start(self, build=True):
        self.calls.append(("start", build))
        if self.active:
            return False
        self.state = "building"
        return True

    def stop(self, wait=False):
        self.calls.append(("stop",))
        self.state = "stopped"

    def restart(self, build=True):
        self.calls.append(("restart", build))


def test_group_view_start_exclusive():
    runners = {n: FakeRunner(n, active=n == "gateway") for n in ("orders", "billing", "gateway", "other")}
    runners["other"].state = RUNNING
    g = GroupView.resolve("e2e", ["orders", "gateway", "ghost"], runners)
    assert g.missing == ["ghost"] and [r.name for r in g.runners] == ["orders", "gateway"]
    assert g.summary() == "1/2 działa, brak: 1"
    started, stopped = g.start_exclusive(runners, build=False)
    assert started == ["orders"] and stopped == ["other"]
    assert runners["billing"].calls == [] and runners["orders"].calls == [("start", False)]
    assert g.stop() == ["orders", "gateway"]
    assert GroupView.resolve("x", [], runners).summary() == "pusta"


def test_server_group_commands(tmp_path):
    ctx = two_services(tmp_path)
    out = Pipe()
    srv = Server(ctx, out, tick=0.02)
    started = []
    for r in srv.runners.values():
        r.start = lambda build=True, r=r: started.append((r.name, build)) or True
    srv.handle({"cmd": "group_save", "name": "e2e", "services": ["orders", "ghost"]})
    srv.handle({"cmd": "group_save", "name": "e2e2", "oldName": "e2e", "services": ["orders", "billing"]})
    srv.handle({"cmd": "group_save", "name": "", "services": []})
    srv.handle({"cmd": "group_membership", "key": "svc:billing", "groups": ["e2e2", "solo"]})
    assert ctx.settings.groups == {"e2e2": ["orders", "billing"], "solo": ["billing"]}
    assert srv.entry("svc:billing")["groups"] == ["e2e2", "solo"]
    srv.handle({"cmd": "group_start", "name": "e2e2", "build": False})
    assert sorted(started) == [("billing", False), ("orders", False)]
    srv.handle({"cmd": "group_start", "name": "nope"})
    srv.handle({"cmd": "group_delete", "name": "solo"})
    notices = [(e["level"], e["text"]) for e in out.lines if e["type"] == "notice"]
    assert notices[0][0] == "warning" and "ghost" in notices[0][1]
    assert notices[2][0] == "error"
    assert ("error", "Nie ma grupy 'nope'") in notices
    srv.flush()
    groups = [e for e in out.lines if e["type"] == "groups"][-1]["groups"]
    assert groups == [{"name": "e2e2", "services": ["orders", "billing"], "missing": [], "running": 0,
                       "active": 0, "failed": 0, "external": 0}]
    saved = json.loads((tmp_path / ".jmr" / "settings.json").read_text())
    assert saved["groups"] == [{"name": "e2e2", "services": ["orders", "billing"]}]
    assert Server(Context.create(tmp_path, log_to_files=False), Pipe()).hello()["groups"][0]["name"] == "e2e2"


def test_tui_groups(tmp_path):
    import asyncio

    from jmr.tui import JmrApp
    from jmr.tui_groups import GroupEditor, MembershipEditor

    ctx = two_services(tmp_path)
    ctx.settings.save_group("e2e", ["billing", "orders"])
    app = JmrApp(ctx)
    app.autostart = ("e2e", False)
    started = []

    def fake_start(r, build=True):
        started.append(r.name)
        r.state = RUNNING
        return True

    for r in app.runners.values():
        r.start = lambda build=True, r=r: fake_start(r, build)

    async def scenario():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            assert app.selected == "grp:e2e"
            assert sorted(started) == ["billing", "orders"]
            assert "e2e" in app._render_entry("grp:e2e").plain
            assert app._render_entry("grp:e2e").plain.endswith("2/2")
            await pilot.press("s")
            await pilot.press("n")
            await pilot.pause()
            assert isinstance(app.screen, GroupEditor)
            assert len(started) == 2
            await pilot.press(*"smoke", "enter")
            await pilot.pause()
            await pilot.pause()
            assert list(ctx.settings.groups) == ["e2e", "smoke"]
            assert app.selected == "grp:smoke"
            app._select("svc:orders")
            await pilot.press("g")
            await pilot.pause()
            assert isinstance(app.screen, MembershipEditor)
            await pilot.press("tab")
            await pilot.press(*"nowa", "enter")
            await pilot.pause()
            await pilot.pause()
            assert ctx.settings.groups_of("orders") == ["e2e", "nowa"]
            app._select("grp:smoke")
            await pilot.press("d", "d")
            await pilot.pause()
            await pilot.pause()
            assert list(ctx.settings.groups) == ["e2e", "nowa"]
            assert app.selected == "jmr"

    asyncio.run(scenario())
