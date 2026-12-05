#!/usr/bin/env sh
# Pick the version, rebuild the engine, build the installer. Logic: scripts/package.py
set -e
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
  exec python3 scripts/package.py "$@"
fi
exec python scripts/package.py "$@"
