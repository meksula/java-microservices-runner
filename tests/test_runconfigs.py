from jmr.runconfigs import find_for_service, normalize_profiles, parse_file
from jmr.runner import Context, ServiceRunner
from jmr.settings import RunSettings

from test_server import SVC_POM, workspace

SPRING_RUN = """<component name="ProjectRunConfigurationManager">
  <configuration default="false" name="{name}" type="SpringBootApplicationConfigurationType" factoryName="Spring Boot">
    <option name="ACTIVE_PROFILES" value="{profiles}" />
    <module name="{module}" />
    <option name="SPRING_BOOT_MAIN_CLASS" value="pl.acme.{module}.App" />
    <method v="2"><option name="Make" enabled="true" /></method>
  </configuration>
</component>"""

APP_RUN = """<component name="ProjectRunConfigurationManager">
  <configuration default="false" name="Billing" type="Application" factoryName="Application">
    <option name="MAIN_CLASS_NAME" value="pl.acme.billing.BillingApplication" />
    <option name="VM_PARAMETERS" value="-Xmx1g -Dspring.profiles.active=local,kafka" />
  </configuration>
</component>"""


def write_run(directory, name, text, sub=".run"):
    d = directory / sub
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.run.xml").write_text(text)


def test_normalize():
    assert normalize_profiles(" local, dev  dev ,") == "local,dev"
    assert normalize_profiles("  ") is None


def test_parse_variants(tmp_path):
    write_run(tmp_path, "Orders", SPRING_RUN.format(name="Orders", profiles="local, dev", module="orders"))
    write_run(tmp_path, "Billing", APP_RUN)
    (tmp_path / ".run" / "broken.run.xml").write_text("<oops")
    by_name = {c.name: c for f in sorted((tmp_path / ".run").iterdir()) for c in parse_file(f)}
    assert set(by_name) == {"Orders", "Billing"}
    assert by_name["Orders"].profiles == "local,dev"
    assert by_name["Orders"].module == "orders"
    assert by_name["Billing"].profiles == "local,kafka"
    assert by_name["Billing"].main_class == "pl.acme.billing.BillingApplication"


def test_env_and_program_args(tmp_path):
    write_run(tmp_path, "A", """<component><configuration name="A" type="SpringBootApplicationConfigurationType">
      <envs><env name="SPRING_PROFILES_ACTIVE" value="docker" /></envs></configuration></component>""")
    write_run(tmp_path, "B", """<component><configuration name="B" type="Application">
      <option name="PROGRAM_PARAMETERS" value="--spring.profiles.active=test --debug" /></configuration></component>""")
    got = {c.name: c.profiles for f in (tmp_path / ".run").iterdir() for c in parse_file(f)}
    assert got == {"A": "docker", "B": "test"}


def test_match_by_module_in_workspace_root(tmp_path):
    svc = tmp_path / "orders"
    svc.mkdir()
    write_run(tmp_path, "Other", SPRING_RUN.format(name="Other", profiles="x", module="billing"))
    write_run(tmp_path, "Orders", SPRING_RUN.format(name="Orders", profiles="local", module="orders"))
    cfg = find_for_service(svc, "orders", svc, tmp_path, only_service=True)
    assert cfg and cfg.name == "Orders"


def test_match_by_main_class(tmp_path):
    svc = tmp_path / "billing"
    (svc / "src/main/java/pl/acme/billing").mkdir(parents=True)
    (svc / "src/main/java/pl/acme/billing/BillingApplication.java").write_text("class BillingApplication {}")
    write_run(tmp_path, "Billing", APP_RUN)
    assert find_for_service(svc, "billing-app", svc, tmp_path, only_service=False).profiles == "local,kafka"
    assert find_for_service(tmp_path / "nope", "nope", tmp_path / "nope", tmp_path, only_service=False) is None


def test_single_service_fallback_only_in_own_project(tmp_path):
    proj = tmp_path / "shop"
    svc = proj / "orders"
    svc.mkdir(parents=True)
    write_run(tmp_path, "Ws", SPRING_RUN.format(name="Ws", profiles="ws", module="renamed"))
    assert find_for_service(svc, "orders", proj, tmp_path, only_service=True) is None
    write_run(proj, "Own", SPRING_RUN.format(name="Own", profiles="own", module="renamed"), sub=".idea/runConfigurations")
    assert find_for_service(svc, "orders", proj, tmp_path, only_service=True).profiles == "own"
    assert find_for_service(svc, "orders", proj, tmp_path, only_service=False) is None


def test_runner_uses_run_profiles_with_lowest_priority(tmp_path):
    workspace(tmp_path)
    res = tmp_path / "orders" / "src" / "main" / "resources"
    (res / "application-local.yml").write_text("server:\n  port: 9090\n")
    write_run(tmp_path / "orders", "Orders", SPRING_RUN.format(name="Orders", profiles="local", module="orders"))
    ctx = Context.create(tmp_path, log_to_files=False)
    svc = ctx.workspace.services[0]
    assert svc.run_profiles == "local"
    assert svc.config_port == 9090
    r = ServiceRunner(svc, ctx)
    assert r.profiles == "local"
    assert r.profiles_source.startswith("Orders (orders/.run/")
    assert any("z IntelliJ" in line for line in ctx.describe())
    ctx.settings.set("orders", RunSettings(profiles="dev"))
    assert r.profiles == "dev"
    assert r.profiles_source == "ustawienia"
