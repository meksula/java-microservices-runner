#!/usr/bin/env bash
# Uruchamia JMR; przy pierwszym starcie sam tworzy .venv i instaluje zależności.
set -euo pipefail
SRC="${BASH_SOURCE[0]}"
while [ -L "$SRC" ]; do
  LINK="$(readlink "$SRC")"
  case "$LINK" in /*) SRC="$LINK" ;; *) SRC="$(dirname "$SRC")/$LINK" ;; esac
done
DIR="$(cd "$(dirname "$SRC")" && pwd)"
VENV="$DIR/.venv"
MARK="$VENV/.jmr-installed"

if [ ! -x "$VENV/bin/python" ]; then
  PY=""
  for c in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY="$c"; break
    fi
  done
  if [ -z "$PY" ]; then
    echo "JMR potrzebuje Pythona 3.10+ (np. brew install python)" >&2
    exit 1
  fi
  "$PY" -m venv "$VENV"
fi
if [ ! -f "$MARK" ] || [ "$DIR/pyproject.toml" -nt "$MARK" ]; then
  echo "JMR: instaluję zależności…" >&2
  "$VENV/bin/python" -m pip install -q --upgrade pip >/dev/null 2>&1 || true
  "$VENV/bin/python" -m pip install -q -e "$DIR" >&2
  touch "$MARK"
fi
exec "$VENV/bin/python" -m jmr "$@"
