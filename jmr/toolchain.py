from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .pom import parse_java_major

IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""


@dataclass(frozen=True)
class JavaInstall:
    home: Path
    version: str
    major: int
    source: str

    @property
    def java(self) -> Path:
        return self.home / "bin" / f"java{EXE}"

    def __str__(self) -> str:
        return f"JDK {self.version} ({self.home})"


@dataclass(frozen=True)
class MavenInstall:
    command: tuple[str, ...]
    source: str
    version: str | None = None

    def __str__(self) -> str:
        v = f"Maven {self.version}" if self.version else "Maven"
        return f"{v} ({' '.join(self.command)})"


def _home() -> Path:
    return Path.home()


def java_candidate_dirs() -> list[tuple[str, str]]:
    h = str(_home())
    pats: list[tuple[str, str]] = []
    env_home = os.environ.get("JAVA_HOME")
    if env_home:
        pats.append((env_home, "JAVA_HOME"))
    for k, v in os.environ.items():
        if re.match(r"^JAVA_HOME_\d+", k) and v:
            pats.append((v, k))
    java_on_path = shutil.which("java")
    if java_on_path:
        real = Path(os.path.realpath(java_on_path))
        if sys.platform == "darwin" and real == Path("/usr/bin/java"):
            home = _macos_java_home()
            if home:
                pats.append((home, "PATH (/usr/libexec/java_home)"))
        else:
            pats.append((str(real.parent.parent), "PATH"))
    unix = [
        "/usr/lib/jvm/*",
        "/usr/java/*",
        "/usr/local/java/*",
        "/opt/java/*",
        "/opt/jdk*",
        "/opt/*/jdk*",
        f"{h}/.sdkman/candidates/java/*",
        f"{h}/.jdks/*",
        f"{h}/.asdf/installs/java/*",
        f"{h}/.local/share/mise/installs/java/*",
        f"{h}/.jabba/jdk/*",
        f"{h}/.gradle/jdks/*",
        "/Library/Java/JavaVirtualMachines/*/Contents/Home",
        f"{h}/Library/Java/JavaVirtualMachines/*/Contents/Home",
        "/opt/homebrew/opt/openjdk*/libexec/openjdk.jdk/Contents/Home",
        "/usr/local/opt/openjdk*/libexec/openjdk.jdk/Contents/Home",
        "/opt/homebrew/Cellar/openjdk*/*/libexec/openjdk.jdk/Contents/Home",
    ]
    win = []
    if IS_WINDOWS:
        for base in filter(None, [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")]):
            for vendor in ["Java", "Eclipse Adoptium", "Amazon Corretto", "Microsoft", "Zulu", "BellSoft", "Semeru", "Programs\\Eclipse Adoptium"]:
                win.append(os.path.join(base, vendor, "*"))
        win.append(os.path.join(h, ".jdks", "*"))
    for p in unix + win:
        pats.append((p, "skan"))
    return pats


def _macos_java_home() -> str | None:
    """/usr/bin/java on macOS is only a launcher stub; ask the system where the default JDK lives."""
    try:
        out = subprocess.run(["/usr/libexec/java_home"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    home = out.stdout.strip()
    return home if out.returncode == 0 and home else None


def is_jdk_home(home: Path) -> bool:
    """A real JDK, not a launcher stub such as macOS /usr/bin/java (JAVA_HOME=/usr makes it exec itself forever)."""
    return any((home / rel).is_file() for rel in ("release", "lib/modules", "jre/lib/rt.jar", "lib/rt.jar"))


def _read_release(home: Path) -> str | None:
    rel = home / "release"
    try:
        for line in rel.read_text(errors="replace").splitlines():
            if line.startswith("JAVA_VERSION="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        return None
    return None


def _version_from_binary(java: Path) -> str | None:
    try:
        out = subprocess.run([str(java), "-version"], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'version "([^"]+)"', out.stderr + out.stdout)
    return m.group(1) if m else None


def inspect_java_home(home: Path, source: str = "") -> JavaInstall | None:
    home = Path(home)
    java = home / "bin" / f"java{EXE}"
    javac = home / "bin" / f"javac{EXE}"
    if not java.is_file() or not javac.is_file() or not is_jdk_home(home):
        return None
    version = _read_release(home) or _version_from_binary(java)
    major = parse_java_major(version)
    if not version or not major:
        return None
    return JavaInstall(home=home.resolve(), version=version, major=major, source=source)


def detect_javas(extra: dict[int, str] | None = None) -> list[JavaInstall]:
    found: dict[Path, JavaInstall] = {}
    for major, path in (extra or {}).items():
        j = inspect_java_home(Path(os.path.expanduser(path)), "jmr.toml")
        if j:
            found[j.home] = j
    for pattern, source in java_candidate_dirs():
        for d in sorted(glob.glob(os.path.expanduser(pattern))):
            p = Path(d)
            if p.is_symlink() and p.resolve() in found:
                continue
            try:
                key = p.resolve()
            except OSError:
                continue
            if key in found:
                continue
            j = inspect_java_home(p, source)
            if j:
                found[j.home] = j
    return sorted(found.values(), key=lambda j: (j.major, _vkey(j.version)), reverse=True)


def _vkey(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.+_-]", v))


def pick_java(javas: list[JavaInstall], major: int, overrides: dict[int, str] | None = None) -> tuple[JavaInstall | None, str | None]:
    if overrides and major in overrides:
        j = inspect_java_home(Path(os.path.expanduser(overrides[major])), "jmr.toml")
        if j:
            return j, None
    exact = [j for j in javas if j.major == major]
    if exact:
        pref = [j for j in exact if j.source == "jmr.toml"] or exact
        return pref[0], None
    higher = sorted((j for j in javas if j.major > major), key=lambda j: j.major)
    if higher:
        return higher[0], f"Brak JDK {major}, używam JDK {higher[0].major}"
    return None, f"Nie znaleziono JDK {major} ani nowszego"


def _maven_candidates() -> list[tuple[str, str]]:
    h = str(_home())
    name = "mvn.cmd" if IS_WINDOWS else "mvn"
    c: list[tuple[str, str]] = []
    for env in ("MAVEN_HOME", "M2_HOME"):
        if os.environ.get(env):
            c.append((os.path.join(os.environ[env], "bin", name), env))
    w = shutil.which("mvn")
    if w:
        c.append((w, "PATH"))
    pats = [
        f"{h}/.sdkman/candidates/maven/current/bin/{name}",
        f"{h}/.sdkman/candidates/maven/*/bin/{name}",
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        f"/opt/maven*/bin/{name}",
        f"/opt/apache-maven*/bin/{name}",
        f"/usr/share/maven/bin/{name}",
        f"{h}/.local/share/mise/installs/maven/*/bin/{name}",
        f"{h}/.asdf/installs/maven/*/bin/{name}",
        f"{h}/.m2/wrapper/dists/*/*/*/bin/{name}",
        f"{h}/.m2/wrapper/dists/*/*/bin/{name}",
        f"/Applications/IntelliJ IDEA*.app/Contents/plugins/maven/lib/maven3/bin/{name}",
        f"{h}/Applications/IntelliJ IDEA*.app/Contents/plugins/maven/lib/maven3/bin/{name}",
        f"{h}/.local/share/JetBrains/Toolbox/apps/*/plugins/maven/lib/maven3/bin/{name}",
        f"{h}/.local/share/JetBrains/Toolbox/apps/*/*/*/plugins/maven/lib/maven3/bin/{name}",
        f"/opt/idea*/plugins/maven/lib/maven3/bin/{name}",
        f"/snap/intellij-idea-*/current/plugins/maven/lib/maven3/bin/{name}",
    ]
    if IS_WINDOWS:
        for base in filter(None, [os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")]):
            pats.append(os.path.join(base, "JetBrains", "*", "plugins", "maven", "lib", "maven3", "bin", name))
            pats.append(os.path.join(base, "Programs", "IntelliJ*", "plugins", "maven", "lib", "maven3", "bin", name))
            pats.append(os.path.join(base, "apache-maven*", "bin", name))
    for p in pats:
        for m in sorted(glob.glob(p), reverse=True):
            c.append((m, "IntelliJ (wbudowany)" if "IntelliJ" in m or "idea" in m.lower() or "JetBrains" in m else "skan"))
    return c


def _mvn_command(path: str) -> tuple[str, ...]:
    if not IS_WINDOWS and not os.access(path, os.X_OK):
        return ("sh", path)
    return (path,)


def detect_maven(override: str | None = None) -> MavenInstall | None:
    cands = []
    if override:
        p = os.path.expanduser(override)
        if os.path.isdir(p):
            p = os.path.join(p, "bin", "mvn.cmd" if IS_WINDOWS else "mvn")
        cands.append((p, "jmr.toml"))
    cands += _maven_candidates()
    for path, src in cands:
        if os.path.isfile(path):
            return MavenInstall(_mvn_command(path), src, _maven_version_from_path(path))
    return None


def _maven_version_from_path(path: str) -> str | None:
    lib = Path(os.path.realpath(path)).parent.parent / "lib"
    for jar in lib.glob("maven-core-*.jar"):
        m = re.match(r"maven-core-(.+)\.jar", jar.name)
        if m:
            return m.group(1)
    return None


def maven_for_project(project_dir: Path, fallback: MavenInstall | None) -> MavenInstall | None:
    wrapper = project_dir / ("mvnw.cmd" if IS_WINDOWS else "mvnw")
    if wrapper.is_file() and (project_dir / ".mvn" / "wrapper").is_dir():
        return MavenInstall(_mvn_command(str(wrapper)), "mvnw")
    return fallback


def java_env(java: JavaInstall | None, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base if base is not None else os.environ)
    if java:
        env["JAVA_HOME"] = str(java.home)
        env["PATH"] = str(java.home / "bin") + os.pathsep + env.get("PATH", "")
    env.pop("MAVEN_OPTS_JMR", None)
    return env


def local_repository() -> Path:
    settings = [_home() / ".m2" / "settings.xml"]
    if os.environ.get("MAVEN_HOME"):
        settings.append(Path(os.environ["MAVEN_HOME"]) / "conf" / "settings.xml")
    for s in settings:
        try:
            text = s.read_text(errors="replace")
        except OSError:
            continue
        m = re.search(r"<localRepository>\s*([^<]+?)\s*</localRepository>", text)
        if m:
            val = m.group(1).replace("${user.home}", str(_home()))
            return Path(os.path.expanduser(val))
    return _home() / ".m2" / "repository"


def python_info() -> str:
    return sys.version.split()[0]
