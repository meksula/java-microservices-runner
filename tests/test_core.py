import subprocess
import zipfile
from pathlib import Path

from jmr.config import Config
from jmr.deps import find_revision, parse_missing, parse_missing_package
from jmr.pom import Pom, parse_java_major
from jmr.runner import find_runnable_jar
from jmr.workspace import _port_from_properties, _port_from_yaml, scan

POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <parent><groupId>pl.x</groupId><artifactId>parent</artifactId><version>2.0.0</version></parent>
  <artifactId>{aid}</artifactId>
  <properties>{props}</properties>
  <dependencies>
    <dependency><groupId>pl.x</groupId><artifactId>commons</artifactId><version>${{commons.version}}</version></dependency>
    <dependency><groupId>pl.x</groupId><artifactId>managed</artifactId></dependency>
  </dependencies>
  {build}
</project>"""


def write(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_java_major():
    assert parse_java_major("1.8") == 8
    assert parse_java_major("21") == 21
    assert parse_java_major("25.0.1") == 25
    assert parse_java_major(None) is None


def test_java_version_from_parent_chain(tmp_path):
    write(tmp_path / "pom.xml", """<project><groupId>pl.x</groupId><artifactId>parent</artifactId><version>2.0.0</version>
      <packaging>pom</packaging><modules><module>svc</module></modules>
      <properties><java.version>25</java.version><commons.version>1.4.0</commons.version></properties>
      <dependencyManagement><dependencies><dependency><groupId>pl.x</groupId><artifactId>managed</artifactId><version>3.1</version></dependency></dependencies></dependencyManagement>
    </project>""")
    svc = write(tmp_path / "svc" / "pom.xml", POM.format(aid="svc", props="", build=""))
    pom = Pom.parse(svc)
    assert pom.java_version() == 25
    assert pom.effective_version == "2.0.0"
    deps = {c.artifact_id: c.version for c in pom.resolved_dependencies()}
    assert deps == {"commons": "1.4.0", "managed": "3.1"}


def test_java_version_from_compiler_plugin():
    pom = Pom.parse_text(POM.format(aid="a", props="<jv>21</jv>", build="""<build><plugins><plugin>
      <artifactId>maven-compiler-plugin</artifactId><configuration><release>${jv}</release></configuration>
      </plugin></plugins></build>"""))
    assert pom.java_version() == 21


def test_parse_missing_variants():
    l1 = ("[ERROR] Failed to execute goal on project user-service: Could not resolve dependencies for project "
          "pl.x:user-service:jar:0.0.1-SNAPSHOT: The following artifacts could not be resolved: "
          "pl.x:commons:jar:1.1.0 (absent), pl.x:events:jar:2.0.0-SNAPSHOT (absent): Could not find artifact pl.x:commons:jar:1.1.0 in central")
    got = {str(c) for c in parse_missing(l1)}
    assert got == {"pl.x:commons:1.1.0", "pl.x:events:2.0.0-SNAPSHOT"}
    l2 = "[ERROR] Non-resolvable parent POM for pl.x:svc:1.0: Could not find artifact pl.x:parent:pom:7.2 in nexus"
    assert [str(c) for c in parse_missing(l2)] == ["pl.x:parent:7.2"]
    l3 = "Failure to find pl.x:lib:jar:tests:1.0 in https://repo.maven.apache.org/maven2 was cached"
    assert [str(c) for c in parse_missing(l3)] == ["pl.x:lib:1.0"]
    assert parse_missing("[INFO] Building jar: x.jar") == []
    assert parse_missing_package("[ERROR] /a/B.java:[3,22] package pl.x.commons.util does not exist") == "pl.x.commons.util"


def test_ports():
    assert _port_from_properties("a=b\nserver.port=8085\n") == 8085
    assert _port_from_properties("server.port=${PORT:9090}") == 9090
    assert _port_from_yaml("spring:\n  app: x\nserver:\n  servlet:\n    x: 1\n  port: 8081\n") == 8081
    assert _port_from_yaml("management:\n  port: 1\nserver:\n  port: 7000\n") == 7000
    assert _port_from_yaml("server.port: 7001\n") == 7001
    assert _port_from_yaml("spring:\n  port: 1\n") is None


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _lib_pom(v):
    return f"<project><groupId>pl.x</groupId><artifactId>commons</artifactId><version>{v}</version></project>"


def test_find_revision(tmp_path):
    repo = tmp_path / "commons"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    for i, (v, tag) in enumerate([("1.0.0", "v1.0.0"), ("1.1.0", None), ("1.1.0", None), ("1.2.0-SNAPSHOT", None)]):
        write(repo / "pom.xml", _lib_pom(v))
        (repo / "f.txt").write_text(str(i))
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", v)
        if tag:
            _git(repo, "tag", tag)
    r = find_revision(repo, "pom.xml", "1.0.0", "commons")
    assert r.rev == "v1.0.0"
    r = find_revision(repo, "pom.xml", "1.1.0", "commons")
    head1 = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo, capture_output=True, text=True).stdout.strip()
    assert r.rev == head1
    r = find_revision(repo, "pom.xml", "1.2.0-SNAPSHOT", "commons", workdir_pom=repo / "pom.xml")
    assert r.rev == "WORKTREE"
    assert find_revision(repo, "pom.xml", "9.9.9", "commons") is None


def test_scan_and_jar(tmp_path):
    write(tmp_path / "lib" / "pom.xml", _lib_pom("1.0"))
    write(tmp_path / "lib" / "src/main/java/A.java", "class A{}")
    svc = tmp_path / "svc"
    write(svc / "pom.xml", "<project><groupId>pl.x</groupId><artifactId>svc</artifactId><version>1</version>"
          "<properties><java.version>25</java.version></properties></project>")
    write(svc / "src/main/java/App.java", "@SpringBootApplication class App{}")
    write(svc / "src/main/resources/application.properties", "server.port=8099")
    ws = scan(tmp_path, Config())
    assert [s.name for s in ws.services] == ["svc"]
    assert [p.name for p in ws.libraries] == ["lib"]
    assert ws.services[0].config_port == 8099
    assert ws.services[0].project.java_version() == 25
    assert ws.find_artifact("pl.x", "commons")[0].name == "lib"
    t = svc / "target"
    t.mkdir()
    for name, mf in [("svc-1-sources.jar", "Main-Class: x"), ("svc-1.jar", "Main-Class: o\nStart-Class: App"), ("other.jar", "X: y")]:
        with zipfile.ZipFile(t / name, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", mf)
    assert find_runnable_jar(svc).name == "svc-1.jar"


def test_run_streaming_returns_when_a_background_child_keeps_the_pipe(tmp_path):
    import sys
    import time

    from jmr.proc import run_streaming

    script = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); print('built', flush=True); sys.exit(3)"
    lines = []
    start = time.monotonic()
    code = run_streaming([sys.executable, "-c", script], tmp_path, dict(__import__("os").environ), lines.append)
    assert code == 3
    assert lines[0] == "built"
    assert "nie czekam" in lines[-1]
    assert time.monotonic() - start < 15


def test_launcher_stub_is_not_a_jdk(tmp_path):
    from jmr.toolchain import inspect_java_home

    def fake(home, release=True):
        (home / "bin").mkdir(parents=True)
        for exe in ("java", "javac"):
            (home / "bin" / exe).write_text("#!/bin/sh\n")
            (home / "bin" / exe).chmod(0o755)
        if release:
            (home / "release").write_text('JAVA_VERSION="25.0.1"\n')

    stub = tmp_path / "usr"
    fake(stub, release=False)
    assert inspect_java_home(stub, "PATH") is None
    jdk = tmp_path / "jdk-25"
    fake(jdk)
    assert inspect_java_home(jdk, "skan").major == 25
