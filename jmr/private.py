from __future__ import annotations

import os
import re
from pathlib import Path

STATE_DIR = ".jmr"
DIR_MODE = 0o700
FILE_MODE = 0o600
GITIGNORE = "# Lokalny stan JMR (logi, ustawienia). Nie commituj.\n*\n"

_SECRET_WORD = re.compile(r"(?i)password|passwd|pwd|secret|token|credential|api[-_.]?key|access[-_.]?key|private[-_.]?key|client[-_.]?secret|authorization")
_SECRET_ENV_WORD = re.compile(r"(?i)PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|APIKEY|ACCESS_KEY|PRIVATE_KEY|CREDENTIAL")
_VALUE = r"(\"[^\"]*\"|'[^']*'|[^\s,]+)"
# Whole tokens only (no backtracking inside a name), so masking stays linear on very long lines.
_ARG = re.compile(r"(?<![\w.\-])([\w.\-]+[=:])" + _VALUE)
_ENV = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z0-9_]+=)(\"[^\"]*\"|'[^']*'|\S+)")
_GENERATED = re.compile(r"(Using generated security password:\s*)(\S+)")
_URL_USERINFO = re.compile(r"(?i)(?<![a-z0-9+.\-])([a-z][a-z0-9+.\-]*://)([^/\s:@]+)(?::[^/\s@]*)?@")
MASK = "***"


def _mask_arg(m: re.Match) -> str:
    name = m.group(1)
    hit = _SECRET_WORD.search(name)
    return name + MASK if hit and "-" in name[:hit.start() + 1] else m.group(0)


def _mask_env(m: re.Match) -> str:
    return m.group(1) + MASK if _SECRET_ENV_WORD.search(m.group(1)) else m.group(0)


def redact(text: str) -> str:
    """Masks secret-looking values: -Dx.password=…, --app.token=…, DB_PASSWORD=…, https://user:pass@host."""
    if not text:
        return text
    text = _ARG.sub(_mask_arg, text)
    text = _ENV.sub(_mask_env, text)
    text = _GENERATED.sub(lambda m: m.group(1) + MASK, text)
    return _URL_USERINFO.sub(lambda m: m.group(1) + MASK + "@", text)


def strip_userinfo(url: str) -> str:
    return _URL_USERINFO.sub(lambda m: m.group(1), url)


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def secure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
    _chmod(path, DIR_MODE)
    return path


def state_dir(root: Path) -> Path:
    """<root>/.jmr, private to the user (0700) and ignored by git even when <root> is a repository."""
    d = secure_dir(root / STATE_DIR)
    ignore = d / ".gitignore"
    if not ignore.exists():
        try:
            ignore.write_text(GITIGNORE, encoding="utf-8")
        except OSError:
            pass
    return d


def open_private(path: Path, mode: str = "a"):
    """Opens a file for writing with 0600, also tightening an existing file."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode == "a" else os.O_TRUNC)
    fd = os.open(path, flags, FILE_MODE)
    try:
        os.fchmod(fd, FILE_MODE)
    except (OSError, AttributeError):
        pass
    return os.fdopen(fd, mode, encoding="utf-8", buffering=1)
