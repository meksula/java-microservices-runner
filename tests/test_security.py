import os
import stat
import subprocess
from pathlib import Path

import pytest

from jmr.deps import _git_env, pom_version_at, remote_hosts
from jmr.private import redact, state_dir, strip_userinfo
from jmr.proc import LogBuffer
from jmr.settings import RunSettings, SettingsStore, bind_args, separate_management_port
from jmr.workspace import config_value

posix_only = pytest.mark.skipif(os.name == "nt", reason="uprawnienia POSIX")


def mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


@pytest.mark.parametrize("text, expected", [
    ("java -Dspring.datasource.password=hunter2 -jar a.jar", "java -Dspring.datasource.password=*** -jar a.jar"),
    ("--app.api-key=abc123 --server.port=8080", "--app.api-key=*** --server.port=8080"),
    ("-Dclient.secret=\"a b\" -Dx=1", "-Dclient.secret=*** -Dx=1"),
    ("DB_PASSWORD=s3cr3t java", "DB_PASSWORD=*** java"),
    ("git fetch https://user:tok@git.example.com/r.git", "git fetch https://***@git.example.com/r.git"),
    ("Using generated security password: 1b2c-3d", "Using generated security password: ***"),
    ("-Dspring.profiles.active=local -Xmx2G", "-Dspring.profiles.active=local -Xmx2G"),
    ("Started App in 2.1 seconds", "Started App in 2.1 seconds"),
])
def test_redact(text, expected):
    assert redact(text) == expected


def test_strip_userinfo():
    assert strip_userinfo("https://me:pw@git.example.com/a.git") == "https://git.example.com/a.git"
    assert strip_userinfo("git@git.example.com:acme/a.git") == "git@git.example.com:acme/a.git"


@posix_only
def test_state_dir_is_private_and_git_ignored(tmp_path):
    (tmp_path / ".jmr").mkdir(mode=0o755)
    d = state_dir(tmp_path)
    assert mode(d) == 0o700
    assert (d / ".gitignore").read_text().strip().endswith("*")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (d / "settings.json").write_text("{}")
    out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=tmp_path,
                         capture_output=True, text=True).stdout
    assert ".jmr" not in out


@posix_only
def test_log_file_private_redacted_and_rotated(tmp_path):
    f = tmp_path / ".jmr" / "logs" / "svc.log"
    f.parent.mkdir(parents=True)
    f.write_text("old\n")
    os.chmod(f, 0o644)
    buf = LogBuffer(file=f)
    buf.max_bytes = 200
    assert mode(f) == 0o600 and mode(f.parent) == 0o700
    buf.write("[jmr] $ java -Dapp.token=xyz -jar a.jar")
    assert "xyz" not in f.read_text() and "xyz" not in buf.text()
    for i in range(20):
        buf.write(f"line {i} " + "x" * 20)
    assert f.with_name("svc.log.1").exists()
    assert not f.with_name(f"svc.log.{LogBuffer.backups + 1}").exists()
    assert mode(f) == 0o600


@posix_only
def test_settings_file_private(tmp_path):
    store = SettingsStore(tmp_path)
    store.set("orders", RunSettings(jvm_args=["-Dx=1"]))
    assert mode(tmp_path / ".jmr" / "settings.json") == 0o600
    assert (tmp_path / ".jmr" / ".gitignore").exists()


def test_bind_args():
    lo = ["-Dserver.address=127.0.0.1"]
    both = [*lo, "-Dmanagement.server.address=127.0.0.1"]
    assert bind_args(True, [], [], {}) == lo
    assert bind_args(True, [], [], {}, management_port=True) == both
    assert bind_args(False, [], [], {}, management_port=True) == []
    assert bind_args(True, ["-Dserver.address=0.0.0.0"], [], {}) == []
    assert bind_args(True, [], ["--server.address=10.0.0.5"], {}) == []
    assert bind_args(True, [], [], {"SERVER_ADDRESS": "0.0.0.0"}) == []
    assert bind_args(True, ["-Dmanagement.server.address=0.0.0.0"], [], {}, management_port=True) == lo


def test_separate_management_port():
    assert not separate_management_port([], [], {})
    assert separate_management_port([], [], {}, configured="9001", server_port=8080)
    assert not separate_management_port([], [], {}, configured="8080", server_port=8080)
    assert not separate_management_port([], [], {}, configured="-1")
    assert separate_management_port(["-Dmanagement.server.port=9001"], [], {})
    assert separate_management_port([], ["--management.server.port=9001"], {})
    assert separate_management_port([], [], {"MANAGEMENT_SERVER_PORT": "9001"})
    assert not separate_management_port(["-Dmanagement.server.port=8081"], ["--server.port=8081"], {})


@pytest.mark.parametrize("name, text", [
    ("application.yml", "server:\n  port: 8080\nmanagement:\n  server:\n    port: 9001\n  endpoints:\n    web:\n      exposure:\n        include: '*'\n"),
    ("application.yml", "management.server.port: 9001\n"),
    ("application.properties", "server.port=8080\nmanagement.server.port=9001\n"),
    ("application-local.yml", "management:\n  server:\n    port: \"9001\"\n"),
])
def test_config_value_management_port(tmp_path, name, text):
    res = tmp_path / "src" / "main" / "resources"
    res.mkdir(parents=True)
    (res / name).write_text(text)
    assert config_value(tmp_path, "management.server.port", "local") == "9001"


def test_config_value_ignores_other_sections(tmp_path):
    res = tmp_path / "src" / "main" / "resources"
    res.mkdir(parents=True)
    (res / "application.yml").write_text("server:\n  port: 8080\nmanagement:\n  endpoints:\n    web:\n      base-path: /mgmt\n")
    assert config_value(tmp_path, "management.server.port") is None
    assert config_value(tmp_path, "server.port") == "8080"


def test_runner_sets_management_address_only_with_own_port(tmp_path):
    from jmr.runner import Context, ServiceRunner
    svc = tmp_path / "orders"
    (svc / "src" / "main" / "resources").mkdir(parents=True)
    (svc / "pom.xml").write_text(
        '<project><modelVersion>4.0.0</modelVersion><groupId>pl.acme</groupId><artifactId>orders</artifactId>'
        '<version>1.0</version><build><plugins><plugin><groupId>org.springframework.boot</groupId>'
        '<artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>')
    props = svc / "src" / "main" / "resources" / "application.properties"
    props.write_text("server.port=8080\n")
    ctx = Context.create(tmp_path, log_to_files=False)
    r = ServiceRunner(ctx.workspace.services[0], ctx)
    assert "-Dmanagement.server.address=127.0.0.1" not in r.jvm_args()
    assert "-Dserver.address=127.0.0.1" in r.jvm_args()
    props.write_text("server.port=8080\nmanagement.server.port=9001\n")
    assert "-Dmanagement.server.address=127.0.0.1" in r.jvm_args()


def test_local_only_setting_roundtrip():
    s = RunSettings.from_json({"localOnly": False})
    assert s.local_only is False and s.to_json()["localOnly"] is False
    assert RunSettings.from_json({}).local_only is None


def test_git_env_never_prompts(monkeypatch):
    monkeypatch.setenv("GIT_ASKPASS", "echo")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "x")
    env = _git_env()
    assert "GIT_ASKPASS" not in env and env["GIT_TERMINAL_PROMPT"] == "0"
    keys = {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))}
    assert keys["user.name"] == "x"
    assert keys["credential.interactive"] == "never" and keys["maintenance.auto"] == "false"


def test_remote_hosts_hide_credentials(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://me:pw@git.example.com/acme/commons.git"], cwd=tmp_path, check=True)
    assert remote_hosts(tmp_path) == ["origin → https://git.example.com/acme/commons.git"]


def test_option_like_revision_is_rejected(tmp_path):
    assert pom_version_at(tmp_path, "--output=/tmp/x", "pom.xml") is None


def test_redact_is_linear_on_long_lines():
    import time

    lines = ["/Users/dev/.m2/repository/" + "pl/acme/some-lib-1.0." * 8000,
             "-D" + "a." * 40000, "-" + "a-" * 40000, "A_" * 40000, "x" * 200_000]
    start = time.monotonic()
    for line in lines:
        assert redact(line) == line
    assert time.monotonic() - start < 2
    assert redact("-Dx.password=1 " * 3 + "z" * 50_000).startswith("-Dx.password=*** -Dx.password=***")
