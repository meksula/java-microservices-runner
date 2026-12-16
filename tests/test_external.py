import os
import shutil
import socket
import subprocess
import textwrap
import time

import pytest

from jmr.external import ExternalProcess, Matcher, OsProcess, guess_source, kill_external, parse_lsof, parse_ss, scan
from jmr.runner import Context, ServiceRunner
from jmr.server import Server
from test_server import Pipe

POM = """<project><groupId>pl.acme</groupId><artifactId>{name}</artifactId><version>1.0</version>
  <build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>
</project>"""
MAIN = """package pl.acme.{pkg};

import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class {cls} {{
    public static void main(String[] args) {{ }}
}}
"""


def service(root, name, cls, port=None, pkg=None):
    d = root / name
    src = d / "src" / "main" / "java" / "pl" / "acme" / (pkg or name)
    src.mkdir(parents=True)
    (d / "pom.xml").write_text(POM.format(name=name))
    (src / f"{cls}.java").write_text(MAIN.format(pkg=pkg or name, cls=cls))
    if port:
        res = d / "src" / "main" / "resources"
        res.mkdir(parents=True)
        (res / "application.yml").write_text(f"server:\n  port: {port}\n")
    return d


@pytest.fixture
def ws(tmp_path):
    service(tmp_path, "orders", "OrdersApplication", 8081)
    service(tmp_path, "billing", "BillingApplication", 8082)
    service(tmp_path, "gateway", "Application", pkg="shared")
    service(tmp_path, "catalog", "Application", pkg="shared")
    return Context.create(tmp_path, log_to_files=False)


def runners(ctx):
    return {s.name: ServiceRunner(s, ctx) for s in ctx.workspace.services}


def test_main_class_detection(ws):
    m = Matcher(ws.workspace.services)
    assert m.main["orders"] == "pl.acme.orders.OrdersApplication"
    assert "pl.acme.shared.Application" not in m.unique_main


def test_match_by_classpath_and_main_class(ws, tmp_path):
    m = Matcher(ws.workspace.services)
    jbr = "/Applications/IntelliJ IDEA.app/Contents/jbr/Contents/Home/bin/java"
    ide = OsProcess(10, 1, f"{jbr} -javaagent:/x/idea_rt.jar -classpath {tmp_path}/orders/target/classes:/m2/a.jar "
                           "pl.acme.orders.OrdersApplication")
    assert m.match(ide)[0].name == "orders"
    jar = OsProcess(11, 1, f"java -Xmx512m -jar {tmp_path}/billing/target/billing-1.0.jar --debug")
    assert m.match(jar) == (ws.workspace.service_by_name("billing"), "classpath")
    argfile = OsProcess(12, 1, "/usr/bin/java @/tmp/idea_arg_file1 pl.acme.orders.OrdersApplication")
    assert m.match(argfile)[1] == "klasa main"


def test_ignores_builds_and_non_java(ws, tmp_path):
    m = Matcher(ws.workspace.services)
    surefire = OsProcess(13, 1, f"java -jar {tmp_path}/orders/target/surefire/surefirebooter1.jar")
    mvn = OsProcess(14, 1, f"java -classpath /m/plexus-classworlds.jar org.codehaus.plexus.classworlds.launcher.Launcher -f {tmp_path}/orders/target/x")
    tail = OsProcess(15, 1, f"tail -f {tmp_path}/orders/target/app.log")
    other = OsProcess(16, 1, f"java -jar {tmp_path}/orders-old/target/x.jar")
    assert [m.match(p) for p in (surefire, mvn, tail, other)] == [None] * 4


def test_ambiguous_main_class_needs_cwd(ws, tmp_path):
    m = Matcher(ws.workspace.services)
    p = OsProcess(20, 1, "java @/tmp/argfile pl.acme.shared.Application")
    assert m.match(p, cwd=lambda pid: None) is None
    assert m.match(p, cwd=lambda pid: tmp_path / "catalog")[0].name == "catalog"


def test_scan_skips_own_children_and_uses_ports(ws, tmp_path):
    procs = [
        OsProcess(100, 1, "/sbin/launchd"),
        OsProcess(200, 100, "python -m jmr serve ."),
        OsProcess(201, 200, f"java -jar {tmp_path}/orders/target/orders-1.0.jar"),
        OsProcess(300, 100, "/Applications/IntelliJ IDEA.app/Contents/MacOS/idea"),
        OsProcess(301, 300, f"java -classpath {tmp_path}/orders/target/classes pl.acme.orders.OrdersApplication"),
        OsProcess(400, 100, "java -jar /opt/legacy/app.jar"),
        OsProcess(500, 100, "nginx: master process"),
    ]
    ports = {301: [8090, 8081], 400: [8082], 500: [80]}
    m = Matcher(ws.workspace.services)
    found = scan(m, lambda: ports, lambda: procs, {"orders": 8081, "billing": 8082, "gateway": 80}, own_pid=200)
    assert set(found) == {"orders", "billing"}
    assert found["orders"].pid == 301 and found["orders"].source == "IntelliJ IDEA" and found["orders"].ports == [8081, 8090]
    assert found["billing"].reason == "port" and found["billing"].pid == 400


def test_guess_source():
    procs = {1: OsProcess(1, 0, "/usr/libexec/mvn/plexus-classworlds spring-boot:run")}
    assert guess_source(OsProcess(2, 1, "java Main"), procs).startswith("Maven")
    assert guess_source(OsProcess(3, 99, "java -jar a.jar"), {}) == "terminal / inny proces"


def test_parse_listeners():
    assert parse_lsof("p123\nf7\nn*:8081\nf8\nn[::1]:8081\np9\nn127.0.0.1:5005\n") == {123: [8081], 9: [5005]}
    ss = 'LISTEN 0 100 *:8081 *:* users:(("java",pid=4242,fd=12))\nLISTEN 0 4096 [::]:22 [::]:* users:(("sshd",pid=1,fd=3))'
    assert parse_ss(ss) == {4242: [8081], 1: [22]}


def test_runner_external_and_entry(ws):
    srv = Server(ws, Pipe(), tick=0.02)
    r = srv.runners["orders"]
    r.set_external(ExternalProcess(4321, "java -jar x.jar", "IntelliJ IDEA", "classpath", [8081]))
    e = srv.entry("svc:orders")
    assert e["state"] == "stopped"
    assert e["external"] == {"pid": 4321, "source": "IntelliJ IDEA", "reason": "classpath", "ports": [8081],
                             "command": "java -jar x.jar"}
    assert "Działa poza JMR: PID 4321 (IntelliJ IDEA) na :8081" in r.log.text()
    srv.handle({"cmd": "kill_external", "key": "svc:orders", "pid": 1})
    assert "proces się zmienił" in srv.out.lines[-1]["text"]
    r.set_external(None)
    assert srv.entry("svc:orders")["external"] is None


def test_kill_refuses_reused_pid():
    p = subprocess.Popen(["sleep", "30"])
    try:
        ok, msg = kill_external(ExternalProcess(p.pid, "something else", "terminal", "port"))
        assert not ok and "inny proces" in msg
        assert p.poll() is None
        ok, _ = kill_external(ExternalProcess(p.pid, "sleep 30", "terminal", "port"))
        assert ok
        assert p.wait(timeout=5) is not None
    finally:
        p.kill()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(shutil.which("java") is None or shutil.which("javac") is None or os.name == "nt",
                    reason="wymaga JDK i systemu uniksowego")
def test_real_java_process_started_outside_jmr(tmp_path):
    port = free_port()
    d = service(tmp_path, "orders", "OrdersApplication", port)
    classes = d / "target" / "classes"
    classes.mkdir(parents=True)
    (tmp_path / "Server.java").write_text(textwrap.dedent("""
        package pl.acme.orders;
        class OrdersApplication {
            public static void main(String[] a) throws Exception {
                try (var s = new java.net.ServerSocket(Integer.parseInt(a[0]))) { Thread.sleep(60_000); }
            }
        }
    """))
    subprocess.run(["javac", "-d", str(classes), str(tmp_path / "Server.java")], check=True)
    pidfile = tmp_path / "pid"
    subprocess.run(["sh", "-c", f'java -cp "{classes}" pl.acme.orders.OrdersApplication {port} >/dev/null 2>&1 & echo $! > "{pidfile}"'],
                   check=True)
    pid = int(pidfile.read_text())
    try:
        ctx = Context.create(tmp_path, log_to_files=False)
        rs = runners(ctx)
        m = Matcher(ctx.workspace.services)
        found = {}
        for _ in range(50):
            found = scan(m, expected_ports={"orders": port})
            if found.get("orders") and found["orders"].ports:
                break
            time.sleep(0.2)
        ext = found["orders"]
        assert ext.pid == pid and ext.reason == "classpath"
        if shutil.which("lsof") or shutil.which("ss"):
            assert ext.ports == [port]
        rs["orders"].set_external(ext)
        ok, msg = rs["orders"].kill_external()
        assert ok, msg
        assert rs["orders"].external is None
        assert "orders" not in scan(m)
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass
