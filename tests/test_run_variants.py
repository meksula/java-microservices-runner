import os
import threading
import time

import pytest

from jmr.cli import _service
from jmr.external import Matcher, OsProcess
from jmr.groups import GroupView, start_all_targets
from jmr.proc import Cancelled
from jmr.runconfigs import all_for_service, parse_file
from jmr.runner import Context, ServiceRunner
from jmr.server import Server
from jmr.settings import RunSettings

from test_runconfigs import SPRING_RUN, write_run
from test_server import Pipe, workspace

FULL_RUN = """<component name="ProjectRunConfigurationManager">
  <configuration default="false" name="Orders (docker)" type="SpringBootApplicationConfigurationType">
    <module name="orders" />
    <option name="SPRING_BOOT_MAIN_CLASS" value="pl.acme.orders.App" />
    <option name="VM_PARAMETERS" value="-Xmx768m -Dspring.profiles.active=docker -Dconfig.dir=$PROJECT_DIR$/conf" />
    <option name="PROGRAM_PARAMETERS" value="--server.port=9200 --feature.x=true" />
    <option name="WORKING_DIRECTORY" value="$MODULE_DIR$" />
    <envs>
      <env name="DB_URL" value="jdbc:postgresql://localhost/orders" />
      <env name="SPRING_PROFILES_ACTIVE" value="ignored" />
    </envs>
    <additionalParameters>
      <param><option name="enabled" value="true" /><option name="name" value="app.mode" /><option name="value" value="fast" /></param>
      <param><option name="enabled" value="false" /><option name="name" value="app.off" /><option name="value" value="1" /></param>
    </additionalParameters>
  </configuration>
</component>"""


def two_configs(tmp_path):
    workspace(tmp_path)
    res = tmp_path / "orders" / "src" / "main" / "resources"
    (res / "application-local.yml").write_text("server:\n  port: 9090\n")
    write_run(tmp_path / "orders", "Local", SPRING_RUN.format(name="Local", profiles="local", module="orders"))
    write_run(tmp_path / "orders", "Docker", FULL_RUN)
    return Context.create(tmp_path, log_to_files=False)


def test_parse_full_configuration(tmp_path):
    write_run(tmp_path, "Docker", FULL_RUN)
    (cfg,) = parse_file(tmp_path / ".run" / "Docker.run.xml")
    mod = tmp_path / "orders"
    mod.mkdir()
    assert cfg.profiles == "docker"
    assert cfg.jvm_args(mod) == ["-Xmx768m", f"-Dconfig.dir={tmp_path}/conf", "-Dapp.mode=fast"]
    assert cfg.args(mod) == ["--server.port=9200", "--feature.x=true"]
    assert cfg.environment(mod) == {"DB_URL": "jdbc:postgresql://localhost/orders"}
    assert cfg.port == 9200
    assert cfg.cwd(mod) == mod
    assert cfg.project_dir == tmp_path


def test_all_for_service_lists_every_match(tmp_path):
    svc = tmp_path / "orders"
    svc.mkdir()
    write_run(svc, "A", SPRING_RUN.format(name="A", profiles="", module="orders"))
    write_run(tmp_path, "B", SPRING_RUN.format(name="B", profiles="dev", module="orders"))
    write_run(tmp_path, "Other", SPRING_RUN.format(name="Other", profiles="x", module="billing"))
    write_run(tmp_path, "A2", SPRING_RUN.format(name="A", profiles="dup", module="orders"))
    assert [c.name for c in all_for_service(svc, "orders", svc, tmp_path, only_service=False)] == ["A", "B"]


def test_scan_splits_service_into_variants(tmp_path):
    ctx = two_configs(tmp_path)
    by_name = {s.name: s for s in ctx.workspace.services}
    assert set(by_name) == {"orders@Local", "orders@Orders (docker)"}
    local, docker = by_name["orders@Local"], by_name["orders@Orders (docker)"]
    assert local.base == docker.base == "orders"
    assert (local.variant, local.label) == ("Local", "Local")
    assert local.config_port == 9090
    assert docker.config_port == 9200
    assert [s.name for s in ctx.workspace.variants_of("orders")] == ["orders@Local", "orders@Orders (docker)"]
    assert any("2 konfiguracji" in line for line in ctx.describe())


def test_variants_can_be_turned_off(tmp_path):
    (tmp_path / "jmr.toml").write_text("[jmr]\nrun_configs = false\n")
    ctx = two_configs(tmp_path)
    assert [s.name for s in ctx.workspace.services] == ["orders"]


def test_runner_applies_run_configuration(tmp_path):
    (tmp_path / "jmr.toml").write_text(
        '[services.orders]\nprofiles = "base"\nport = 1111\njvm_args = ["-Dfrom.toml=1"]\nenv = { TOML = "1" }\n'
        '[services."orders@Local"]\nprofiles = "own"\n')
    ctx = two_configs(tmp_path)
    docker = ServiceRunner(ctx.workspace.service_by_name("orders@Orders (docker)"), ctx)
    assert docker.profiles == "docker"
    assert docker.expected_port == 9200
    assert docker.jvm_args()[2:] == ["-Dfrom.toml=1", "-Xmx768m", f"-Dconfig.dir={tmp_path}/orders/conf", "-Dapp.mode=fast"]
    assert docker.program_args() == ["--server.port=9200", "--feature.x=true"]
    assert docker.env() == {"DB_URL": "jdbc:postgresql://localhost/orders", "TOML": "1"}
    assert docker.workdir() == tmp_path / "orders"
    local = ServiceRunner(ctx.workspace.service_by_name("orders@Local"), ctx)
    assert local.profiles == "own"
    assert local.cfg.jvm_args == []
    ctx.settings.set("orders@Orders (docker)", RunSettings(profiles="dev", xmx="2G"))
    assert docker.profiles == "dev"
    assert docker.jvm_args()[-1] == "-Xmx2G"
    assert ctx.settings.get("orders@Local").empty


def test_server_entries_and_groups_per_variant(tmp_path):
    ctx = two_configs(tmp_path)
    srv = Server(ctx, Pipe())
    e = srv.entry("svc:orders@Orders (docker)")
    assert (e["base"], e["variant"], e["expectedPort"]) == ("orders", "Orders (docker)", 9200)
    assert e["effective"]["env"] == ["DB_URL"]
    assert e["effective"]["runConfigJvmArgs"][0] == "-Xmx768m"
    srv.handle({"cmd": "group_save", "name": "e2e", "services": ["orders@Local"]})
    srv.handle({"cmd": "group_membership", "key": "svc:orders@Orders (docker)", "groups": ["docker"]})
    assert ctx.settings.groups == {"e2e": ["orders@Local"], "docker": ["orders@Orders (docker)"]}
    assert srv.entry("svc:orders@Local")["groups"] == ["e2e"]
    g = GroupView.resolve("e2e", ctx.settings.groups["e2e"], srv.runners)
    assert [r.name for r in g.runners] == ["orders@Local"] and not g.missing


def test_start_all_takes_one_variant_per_service(tmp_path):
    ctx = two_configs(tmp_path)
    (tmp_path / "billing" / "src" / "main").mkdir(parents=True)
    (tmp_path / "billing" / "pom.xml").write_text(
        (tmp_path / "orders" / "pom.xml").read_text().replace("<artifactId>orders", "<artifactId>billing"))
    ctx = Context.create(tmp_path, log_to_files=False)
    runners = {s.name: ServiceRunner(s, ctx) for s in ctx.workspace.services}
    assert [r.name for r in start_all_targets(runners)] == ["billing", "orders@Local"]
    runners["orders@Orders (docker)"].state = "running"
    assert [r.name for r in start_all_targets(runners)] == ["billing"]


def test_variants_wait_for_each_others_build(tmp_path):
    ctx = two_configs(tmp_path)
    a, b = (ServiceRunner(s, ctx) for s in ctx.workspace.services)
    order = []
    with a._module_build():
        def other():
            with b._module_build():
                order.append("b")
        t = threading.Thread(target=other)
        t.start()
        time.sleep(0.2)
        order.append("a")
    t.join(2)
    assert order == ["a", "b"]
    assert any("Czekam" in line for line in b.log.text().splitlines())
    with a._module_build():
        b.holder.cancelled = True
        with pytest.raises(Cancelled):
            with b._module_build():
                pass


def test_variants_share_build_cache_entry_and_run_own_jar(tmp_path):
    ctx = two_configs(tmp_path)
    a, b = (ServiceRunner(s, ctx) for s in ctx.workspace.services)
    assert a.cache_name == b.cache_name == "orders"
    jar = tmp_path / "orders" / "target" / "orders.jar"
    jar.parent.mkdir()
    jar.write_bytes(b"jar")
    copy = a._private_copy(jar)
    assert copy == tmp_path / ".jmr" / "run" / "orders_Local.jar"
    assert copy.read_bytes() == b"jar"
    assert a._private_copy(jar) == copy
    jar.write_bytes(b"jar v2")
    os.utime(jar, (1, 1))
    assert a._private_copy(jar).read_bytes() == b"jar v2"


def test_external_process_goes_to_variant_with_its_profiles(tmp_path):
    ctx = two_configs(tmp_path)
    m = Matcher(ctx.workspace.services)
    target = tmp_path / "orders" / "target" / "orders.jar"
    hit = m.match(OsProcess(1, 2, f"java -Dspring.profiles.active=docker -jar {target}"))
    assert hit[0].name == "orders@Orders (docker)"
    hit = m.match(OsProcess(1, 2, f"java -jar {target}"))
    assert hit[0].name == "orders@Local"


def test_cli_picks_variant_for_build_but_not_for_run(tmp_path, capsys):
    ctx = two_configs(tmp_path)
    assert _service(ctx, "orders", run=False).name == "orders@Local"
    assert _service(ctx, "orders@Orders (docker)", run=True).variant == "Orders (docker)"
    assert _service(ctx, "nope", run=False) is None
    with pytest.raises(SystemExit):
        _service(ctx, "orders", run=True)
    assert "kilka konfiguracji" in capsys.readouterr().out


def test_tui_expands_configurations(tmp_path):
    import asyncio

    from jmr.tui import EntryItem, JmrApp
    from jmr.tui_groups import MembershipEditor

    ctx = two_configs(tmp_path)
    app = JmrApp(ctx)
    app.external.start = lambda: None
    started = []
    for r in app.runners.values():
        r.start = lambda build=True, r=r: started.append(r.name) or True

    def keys():
        return [i.key for i in app.query_one("#list").children if isinstance(i, EntryItem)]

    async def scenario():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            assert keys() == ["var:orders", "lib:commons", "jmr"]
            assert app.selected == "var:orders"
            assert app._render_entry("var:orders").plain.startswith("▸ ○ orders")
            await pilot.press("s")
            assert started == []
            await pilot.press("enter")
            await pilot.pause()
            await pilot.pause()
            assert keys() == ["var:orders", "svc:orders@Local", "svc:orders@Orders (docker)", "lib:commons", "jmr"]
            assert app._render_entry("svc:orders@Orders (docker)").plain.strip().startswith("↳ ○ Orders (docker)")
            await pilot.press("down", "down")
            await pilot.pause()
            assert app.selected == "svc:orders@Orders (docker)"
            assert "Konfiguracja: Orders (docker)" in app._details().plain
            await pilot.press("s")
            assert started == ["orders@Orders (docker)"]
            await pilot.press("g")
            await pilot.pause()
            assert isinstance(app.screen, MembershipEditor)
            await pilot.press(*"docker", "enter")
            await pilot.pause()
            await pilot.pause()
            assert ctx.settings.groups == {"docker": ["orders@Orders (docker)"]}
            await pilot.press("left")
            await pilot.pause()
            await pilot.pause()
            assert keys() == ["grp:docker", "var:orders", "lib:commons", "jmr"]
            assert app.selected == "var:orders"

    asyncio.run(scenario())
