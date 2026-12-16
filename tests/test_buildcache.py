import os
import zipfile

from jmr.buildcache import BuildCache
from jmr.runner import STOPPED, Context, ServiceRunner
from test_server import SVC_POM, workspace

DEP = "<dependencies><dependency><groupId>pl.x</groupId><artifactId>commons</artifactId><version>1.4.0</version></dependency></dependencies>"


def make_jar(module_dir):
    jar = module_dir / "target" / "orders-1.0.jar"
    jar.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(jar, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Main-Class: x\nStart-Class: pl.acme.orders.App\n")
    return jar


def setup(tmp_path):
    workspace(tmp_path / "ws")
    (tmp_path / "ws" / "orders" / "pom.xml").write_text(SVC_POM.replace("<build>", DEP + "<build>"))
    ctx = Context.create(tmp_path / "ws", log_to_files=False)
    repo = tmp_path / "m2"
    ctx.local_repo = repo
    ctx.build_cache.local_repo = repo
    src = tmp_path / "ws" / "orders" / "src" / "main" / "java" / "App.java"
    src.parent.mkdir(parents=True)
    src.write_text("class App {}")
    lib = repo / "pl" / "x" / "commons" / "1.4.0"
    lib.mkdir(parents=True)
    (lib / "commons-1.4.0.jar").write_bytes(b"v1")
    r = ServiceRunner(ctx.workspace.service_by_name("orders"), ctx)
    builds = []

    def fake_build(*a, **kw):
        builds.append(1)
        make_jar(r.service.dir)

    r._build = fake_build
    r._launch = lambda jar: setattr(r, "launched", jar)
    return ctx, r, builds, src, lib


def run(r, **kw):
    r._run(True, **kw)
    assert r.state != "failed", r.message


def bump(p, text=None):
    if text is not None:
        p.write_text(text)
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def test_skips_build_when_nothing_changed(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    run(r)
    assert len(builds) == 1
    assert r.launched.name == "orders-1.0.jar"
    assert r.message.startswith("Bez zmian")
    run(r, force=True)
    assert len(builds) == 2


def test_touch_without_content_change_does_not_rebuild(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    bump(src)
    run(r)
    assert len(builds) == 1
    bump(src, "class App { int x; }")
    run(r)
    assert len(builds) == 2
    (src.parent / "New.java").write_text("class New {}")
    run(r)
    assert len(builds) == 3


def test_target_and_ide_files_are_ignored(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    (r.service.dir / "target" / "classes").mkdir(parents=True)
    (r.service.dir / "target" / "classes" / "App.class").write_bytes(b"x")
    (r.service.dir / "orders.iml").write_text("<module/>")
    (r.service.dir / ".idea").mkdir()
    (r.service.dir / ".idea" / "workspace.xml").write_text("<x/>")
    run(r)
    assert len(builds) == 1


def test_local_library_in_m2_changes_rebuild(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    bump(lib / "commons-1.4.0.jar", "v2")
    run(r)
    assert len(builds) == 2
    run(r)
    assert len(builds) == 2


def test_build_settings_change_rebuilds(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    ctx.config.build_args = []
    run(r)
    assert len(builds) == 2
    run(r)
    assert len(builds) == 2


def test_missing_or_replaced_jar_rebuilds(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    jar = r.service.dir / "target" / "orders-1.0.jar"
    jar.unlink()
    run(r)
    assert len(builds) == 2
    bump(jar)
    run(r)
    assert len(builds) == 3


def test_build_only_always_builds_and_cache_persists(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    r._run(True, run=False, force=True)
    assert r.state == STOPPED and len(builds) == 1
    fresh = BuildCache(ctx.root, ctx.local_repo, ctx.workspace)
    inputs = fresh.inputs(r.service.project, r._build_key())
    jar, changed = fresh.check("orders", inputs)
    assert jar is not None and changed == []
    run(r)
    assert len(builds) == 1


def test_failed_build_is_not_cached(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    run(r)
    bump(src, "class App { broken")

    def boom(*a, **kw):
        builds.append(1)
        raise RuntimeError("compile error")

    good = r._build
    r._build = boom
    r._run(True)
    assert r.state == "failed"
    r._build = good
    run(r)
    assert len(builds) == 3


def test_disabled_in_config(tmp_path):
    ctx, r, builds, src, lib = setup(tmp_path)
    ctx.build_cache = None
    run(r)
    run(r)
    assert len(builds) == 2
