import io
import json
import subprocess
import threading
import time

from jmr.config import Config
from jmr.runner import Context
from jmr.server import Server
from jmr.vcs import FETCH, PULL, RepoSet, parse_status, summarize
from jmr.workspace import scan

POM = """<project><groupId>pl.acme</groupId><artifactId>{name}</artifactId><version>1.0</version>
  <build><plugins><plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>
</project>"""


def sh(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd,
                          check=True, capture_output=True, text=True).stdout


def setup(tmp_path, names=("orders", "billing")):
    remotes = tmp_path / "remotes"
    ws = tmp_path / "ws"
    remotes.mkdir()
    ws.mkdir()
    for n in names:
        seed = tmp_path / "seed" / n
        seed.mkdir(parents=True)
        sh(seed, "init", "-q", "-b", "main")
        (seed / "pom.xml").write_text(POM.format(name=n))
        sh(seed, "add", ".")
        sh(seed, "commit", "-qm", "init")
        sh(tmp_path, "clone", "-q", "--bare", str(seed), str(remotes / f"{n}.git"))
        sh(ws, "clone", "-q", str(remotes / f"{n}.git"), n)
    return ws, remotes


def push_commit(tmp_path, remotes, name, msg="change"):
    work = tmp_path / f"push-{name}-{time.monotonic_ns()}"
    sh(tmp_path, "clone", "-q", str(remotes / f"{name}.git"), str(work))
    (work / "CHANGES").write_text(msg)
    sh(work, "add", ".")
    sh(work, "commit", "-qm", msg)
    sh(work, "push", "-q", "origin", "main")


def test_parse_status():
    st = parse_status("# branch.oid abcdef1234\n# branch.head main\n# branch.upstream origin/main\n# branch.ab +1 -3\n1 .M N... x\n")
    assert (st.branch, st.upstream, st.ahead, st.behind, st.dirty) == ("main", "origin/main", 1, 3, 1)
    assert st.summary() == "main ↓3 ↑1 ✎1"
    assert parse_status("# branch.oid abc\n# branch.head (detached)\n").detached


def test_fetch_and_pull_parallel(tmp_path):
    ws, remotes = setup(tmp_path)
    push_commit(tmp_path, remotes, "orders")
    repos = RepoSet(scan(ws, Config()))
    assert [r.name for r in repos.repos] == ["billing", "orders"]
    lines = []
    res = repos.run(FETCH, None, 4, lambda r: lines.append)
    assert all(r.ok for r in res)
    assert repos.get("orders").status.behind == 1
    res = repos.run(PULL, None, 4, lambda r: lines.append)
    assert [r.changed for r in res] == [False, True]
    assert repos.get("orders").status.behind == 0
    assert (ws / "orders" / "CHANGES").is_file()
    assert summarize(PULL, res)[0] == "info"


def test_pull_sequential_skips_and_failures(tmp_path):
    ws, remotes = setup(tmp_path, ("orders", "billing", "commons"))
    sh(ws / "billing", "checkout", "-q", "--detach")
    push_commit(tmp_path, remotes, "commons", "remote")
    (ws / "commons" / "CHANGES").write_text("local")
    sh(ws / "commons", "add", ".")
    sh(ws / "commons", "commit", "-qm", "local")
    repos = RepoSet(scan(ws, Config()))
    res = {r.repo.name: r for r in repos.run(PULL, None, 1, lambda r: (lambda line: None))}
    assert res["billing"].skipped and res["billing"].ok
    assert not res["commons"].ok and "rozjechała" in repos.get("commons").message
    assert res["orders"].ok and not res["orders"].changed
    assert summarize(PULL, list(res.values()))[0] == "error"


class Pipe:
    def __init__(self):
        self.events = []
        self.cv = threading.Condition()

    def write(self, s):
        with self.cv:
            self.events += [json.loads(x) for x in s.splitlines() if x]
            self.cv.notify_all()

    def flush(self):
        pass

    def wait(self, pred, timeout=20):
        with self.cv:
            assert self.cv.wait_for(lambda: any(pred(e) for e in self.events), timeout), self.events[-5:]


def test_server_git_commands(tmp_path):
    ws, remotes = setup(tmp_path)
    push_commit(tmp_path, remotes, "billing")
    ctx = Context.create(ws, log_to_files=False)
    out = Pipe()
    server = Server(ctx, out, tick=0.05)
    cmds = io.StringIO(json.dumps({"cmd": "git_pull", "key": "lib:billing", "parallel": False}) + "\n")

    class SlowIn:
        def __iter__(self):
            yield from cmds
            time.sleep(60)

    t = threading.Thread(target=server.serve, args=(SlowIn(),), daemon=True)
    t.start()
    out.wait(lambda e: e["type"] == "notice" and e["text"].startswith("pull: 1/1 OK"))
    assert "zaktualizowane: billing" in [e for e in out.events if e["type"] == "notice"][-1]["text"]
    out.wait(lambda e: e["type"] == "entries" and any(
        x["key"] == "lib:billing" and x["git"] and x["git"]["branch"] == "main" and x["git"]["behind"] == 0
        and x["git"]["state"] == "idle" for x in e["entries"]))
    logs = [ln for e in out.events if e["type"] == "log" and e["key"] == "lib:billing" for ln in e["lines"]]
    assert any("✓ pull" in ln for ln in logs)
    server.stopping.set()
    t.join(10)
