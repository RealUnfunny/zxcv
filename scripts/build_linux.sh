#!/usr/bin/env bash
set -euo pipefail

# Build a standalone zxcv binary for Linux using PyInstaller.
# Run from repo root: ./scripts/build_linux.sh

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/cmdline"

echo "==> Building zxcv (Linux)"
uv run --with pyinstaller pyinstaller \
  --clean \
  --onefile \
  --name zxcv \
  --paths src \
  --collect-submodules zxcv \
  ../packaging/pyinstaller_entry.py

mkdir -p "$ROOT/dist"
cp -f dist/zxcv "$ROOT/dist/zxcv-linux-x86_64"
echo "==> Built: $ROOT/dist/zxcv-linux-x86_64"
