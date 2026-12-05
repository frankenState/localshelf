#!/usr/bin/env sh
# LocalShelf launcher — Local / Docker / Auto. All logic lives in scripts/localshelf.py.
set -e
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
  exec python3 scripts/localshelf.py "$@"
fi
exec python scripts/localshelf.py "$@"
