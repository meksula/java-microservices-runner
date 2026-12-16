import json

from jmr.runner import TESTING, TestSummary
from test_server import Pipe, workspace
from jmr.server import Server

SUREFIRE = """[INFO] Tests run: 2, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.3 s -- in pl.acme.orders.OrderTest
[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 1, Time elapsed: 0.1 s <<< FAILURE! -- in pl.acme.orders.PriceTest
[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.1 s - in pl.acme.orders.OldStyleTest
[INFO] Results:
[ERROR] Tests run: 6, Failures: 1, Errors: 0, Skipped: 1
[INFO] Tests run: 4, Failures: 0, Errors: 1, Skipped: 0
"""


def test_summary_counts_only_module_totals():
    s = TestSummary()
    for line in SUREFIRE.splitlines():
        s.feed(line)
    assert s.seen
    assert (s.run, s.failures, s.errors, s.skipped) == (10, 1, 1, 1)
    assert s.failed == 2 and s.passed == 7
    assert s.describe() == "7/9 zaliczonych, 1 nieudanych, 1 błędów, 1 pominiętych"
    assert s.to_json() == {"run": 10, "failures": 1, "errors": 1, "skipped": 1}


def test_summary_without_tests():
    s = TestSummary()
    s.feed("[INFO] No tests to run.")
    assert not s.seen and s.describe() == "brak testów"


def test_test_args_force_tests(tmp_path):
    ctx = workspace(tmp_path)
    ctx.config.build_args = ["-DskipTests", "-T1C"]
    srv = Server(ctx, Pipe(), tick=0.02)
    r = srv.runners["orders"]
    assert "-DskipTests" in r.build_args()
    assert r.test_args() == ["-T1C"]
    e = srv.entry("svc:orders")
    assert e["effective"]["testArgs"] == ["-T1C"]
    assert e["tests"] is None


def test_test_command_rejects_active_and_libraries(tmp_path):
    out = Pipe()
    srv = Server(workspace(tmp_path), out, tick=0.02)
    srv.runners["orders"].state = TESTING
    srv.handle({"cmd": "test", "key": "svc:orders"})
    srv.handle({"cmd": "test", "key": "lib:commons"})
    notices = [(e["level"], e["text"]) for e in out.lines if e["type"] == "notice"]
    assert notices[0][0] == "warning" and "aktywny" in notices[0][1]
    assert notices[1][0] == "error"
