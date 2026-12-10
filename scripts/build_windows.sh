#!/usr/bin/env bash
set -euo pipefail

# Build a standalone zxcv binary for Windows using PyInstaller.
# Run from repo root: ./scripts/build_windows.sh
# Requires wine64 and PyInstaller installed.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/cmdline"

echo "==> Building zxcv (Windows)"
uv run --with pyinstaller pyinstaller \
  --clean \
  --onefile \
  --name zxcv \
  --paths src \
  --collect-submodules zxcv \
  ../packaging/pyinstaller_entry.py

mkdir -p "$ROOT/dist"
# On Linux the binary runs under wine
cp -f dist/zxcv "$ROOT/dist/zxcv-windows-x86_64.exe"
echo "==> Built: $ROOT/dist/zxcv-windows-x86_64.exe"
