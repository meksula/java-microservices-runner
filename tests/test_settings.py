import json

import pytest

from jmr.runner import Context, ServiceRunner
from jmr.server import Server
from jmr.settings import RunSettings, SettingsError, SettingsStore, apply_skip_tests
from jmr.workspace import available_profiles

from test_server import Pipe, workspace


def test_from_json_normalizes():
    s = RunSettings.from_json({"profiles": " local , dev ,", "xms": "512m", "xmx": "-Xmx2g",
                               "jvmArgs": "-Dfoo=1 '-Dbar=a b'", "args": ["--debug", " "], "skipTests": False})
    assert s.profiles == "local,dev"
    assert s.memory_args() == ["-Xms512M", "-Xmx2G"]
    assert s.jvm_args == ["-Dfoo=1", "-Dbar=a b"]
    assert s.args == ["--debug"]
    assert s.skip_tests is False
    assert RunSettings.from_json({"profiles": "", "xms": "  "}).empty


@pytest.mark.parametrize("bad", [{"xmx": "2 GB"}, {"xms": "abc"}, {"skipTests": "yes"}, {"jvmArgs": [1]}, {"args": "'unclosed"}])
def test_from_json_rejects(bad):
    with pytest.raises(SettingsError):
        RunSettings.from_json(bad)


def test_skip_tests_flag():
    assert apply_skip_tests(["-DskipTests", "-T4"], None) == ["-DskipTests", "-T4"]
    assert apply_skip_tests(["-DskipTests", "-T4"], False) == ["-T4"]
    assert apply_skip_tests(["-Dmaven.test.skip=true"], True) == ["-DskipTests"]
    assert apply_skip_tests([], True) == ["-DskipTests"]


def test_store_roundtrip(tmp_path):
    store = SettingsStore(tmp_path)
    store.set("orders", RunSettings(profiles="local", xmx="2048M", skip_tests=False))
    store.set("empty", RunSettings())
    data = json.loads((tmp_path / ".jmr" / "settings.json").read_text())
    assert list(data["services"]) == ["orders"]
    again = SettingsStore(tmp_path)
    assert again.get("orders").xmx == "2048M"
    assert again.get("orders").skip_tests is False
    assert again.get("nope").empty
    store.set("orders", RunSettings())
    assert SettingsStore(tmp_path).get("orders").empty


def test_broken_store_warns(tmp_path):
    (tmp_path / ".jmr").mkdir()
    (tmp_path / ".jmr" / "settings.json").write_text('{"services": {"a": {"xmx": "lots"}}}')
    assert SettingsStore(tmp_path).warnings
    (tmp_path / ".jmr" / "settings.json").write_text("not json")
    assert SettingsStore(tmp_path).warnings


def test_runner_uses_settings(tmp_path):
    ctx = workspace(tmp_path)
    r = ServiceRunner(ctx.workspace.services[0], ctx)
    assert r.build_args() == ["-DskipTests"]
    ctx.settings.set("orders", RunSettings(profiles="dev", xms="512M", xmx="2048M", jvm_args=["-Dx=1"], skip_tests=False))
    assert r.profiles == "dev"
    lo = ["-Dserver.address=127.0.0.1", "-Dmanagement.server.address=127.0.0.1"]
    assert r.jvm_args() == [*lo, "-Xms512M", "-Xmx2048M", "-Dx=1"]
    assert r.build_args() == []
    (tmp_path / "orders" / "src" / "main" / "resources" / "application-dev.yml").write_text("server:\n  port: 9999\n")
    assert r.expected_port == 9999
    ctx.settings.set("orders", RunSettings(xmx="2048M", local_only=False))
    assert r.jvm_args() == ["-Xmx2048M"]


def test_available_profiles(tmp_path):
    res = tmp_path / "src" / "main" / "resources"
    res.mkdir(parents=True)
    for n in ("application.yml", "application-local.yml", "application-docker.properties", "bootstrap-k8s.yaml", "other-x.yml"):
        (res / n).write_text("")
    (res / "application.yml").write_text("a: 1\n---\nspring:\n  config:\n    activate:\n      on-profile: test\n---\nspring.profiles: \"qa\"\n")
    assert available_profiles(tmp_path) == ["docker", "k8s", "local", "qa", "test"]
    assert available_profiles(tmp_path / "missing") == []


def test_configure_command(tmp_path):
    out = Pipe()
    srv = Server(workspace(tmp_path), out, tick=0.02)
    (tmp_path / "orders" / "src" / "main" / "resources" / "application-local.yml").write_text("")
    srv.handle({"cmd": "configure", "key": "svc:orders", "settings": {"profiles": "local", "xms": "512M", "xmx": "2048M", "skipTests": False}})
    srv.handle({"cmd": "configure", "key": "svc:orders", "settings": {"xmx": "huge"}})
    srv.handle({"cmd": "configure", "key": "lib:commons", "settings": {}})
    notices = [e for e in out.lines if e["type"] == "notice"]
    assert notices[0]["level"] == "info"
    assert [n["level"] for n in notices[1:]] == ["error", "error"]
    e = srv.entry("svc:orders")
    assert e["settings"]["xmx"] == "2048M"
    assert e["availableProfiles"] == ["local"]
    assert e["effective"] == {"profiles": "local", "tomlProfiles": None, "runProfiles": None,
                              "runConfig": None,
                              "jvmArgs": ["-Dserver.address=127.0.0.1", "-Dmanagement.server.address=127.0.0.1",
                                          "-Xms512M", "-Xmx2048M"],
                              "args": [], "runConfigJvmArgs": [], "env": [], "workDir": str(tmp_path / "orders"),
                              "buildArgs": [], "skipTests": False, "testArgs": [], "localOnly": True}
    assert Context.create(tmp_path, log_to_files=False).settings.get("orders").profiles == "local"
