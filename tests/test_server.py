import io
import json
import threading

from jmr.runner import Context
from jmr.server import Server

SVC_POM = """<project><groupId>pl.x</groupId><artifactId>orders</artifactId><version>1.0</version>
  <properties><java.version>21</java.version></properties>
  <build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>
</project>"""
LIB_POM = """<project><groupId>pl.x</groupId><artifactId>commons</artifactId><version>1.4.0</version>
  <properties><maven.compiler.release>25</maven.compiler.release></properties></project>"""


class Pipe:
    def __init__(self):
        self.lines = []
        self.cv = threading.Condition()

    def write(self, s):
        with self.cv:
            self.lines += [json.loads(x) for x in s.splitlines() if x]
            self.cv.notify_all()

    def flush(self):
        pass


def workspace(tmp_path):
    (tmp_path / "orders" / "src" / "main" / "resources").mkdir(parents=True)
    (tmp_path / "orders" / "pom.xml").write_text(SVC_POM)
    (tmp_path / "orders" / "src" / "main" / "resources" / "application.yml").write_text("server:\n  port: 8081\n")
    (tmp_path / "commons").mkdir()
    (tmp_path / "commons" / "pom.xml").write_text(LIB_POM)
    return Context.create(tmp_path, log_to_files=False)


def test_serve_protocol(tmp_path):
    out = Pipe()
    srv = Server(workspace(tmp_path), out, tick=0.02)
    cmds = "\n".join(json.dumps(c) for c in [
        {"cmd": "ping"},
        {"cmd": "nope"},
        "bad",
        {"cmd": "clear", "key": "jmr"},
    ]) + "\nnot json\n"
    assert srv.serve(io.StringIO(cmds)) == 0
    types = [e["type"] for e in out.lines]
    hello = out.lines[0]
    assert hello["type"] == "hello" and hello["protocol"] == 1
    entries = {e["key"]: e for e in hello["entries"]}
    assert set(entries) == {"svc:orders", "lib:commons", "jmr"}
    assert entries["svc:orders"]["java"] == 21
    assert entries["svc:orders"]["expectedPort"] == 8081
    assert entries["svc:orders"]["state"] == "stopped"
    assert entries["lib:commons"]["java"] == 25
    assert entries["lib:commons"]["coord"].startswith("pl.x:commons:1.4.0")
    assert "pong" in types
    assert types[-1] == "bye"
    notices = [e["text"] for e in out.lines if e["type"] == "notice"]
    assert any("Nieznana komenda" in n for n in notices)
    assert sum("Niepoprawna komenda" in n for n in notices) == 2
    assert any(e["type"] == "log" and e["key"] == "jmr" and e["reset"] for e in out.lines)


def test_stop_on_unknown_key_is_ignored(tmp_path):
    out = Pipe()
    srv = Server(workspace(tmp_path), out, tick=0.02)
    srv.handle({"cmd": "stop", "key": "svc:missing"})
    srv.handle({"cmd": "clear", "key": "svc:missing"})
    assert not any(e["type"] == "notice" and e["level"] == "error" for e in out.lines)


def test_broken_entry_does_not_stop_logs(tmp_path):
    out = Pipe()
    srv = Server(workspace(tmp_path), out, tick=0.02)
    srv.flush()
    real = srv.entry

    def broken(key):
        if key == "svc:orders":
            raise RuntimeError("boom")
        return real(key)

    srv.entry = broken
    srv.runners["orders"].log.write("still logging")
    srv.flush()
    srv.flush()
    logs = [e for e in out.lines if e["type"] == "log" and e["key"] == "svc:orders"]
    assert logs and logs[-1]["lines"] == ["still logging"]
    assert sum("boom" in line for line in srv.ctx.system_log.text().splitlines()) == 1
