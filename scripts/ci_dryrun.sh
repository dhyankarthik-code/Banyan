#!/usr/bin/env bash
# CI dry-run — execute the same steps as .github/workflows/release.yml
# but locally, against the existing venv + node_modules. Skips the
# Tauri build (because that needs MSVC + signing certs) but covers
# everything up through the bundled-sidecar smoke test, which is where
# most CI failures actually surface.
#
# Usage: ./scripts/ci_dryrun.sh
# Run from cf-software/ root.

set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"

if [[ ! -d .venv ]]; then
    echo "[dryrun] FAIL: .venv missing. Run: py -3.10 -m venv .venv" >&2
    exit 1
fi

PY=".venv/Scripts/python.exe"
if [[ ! -f "$PY" ]]; then
    PY=".venv/bin/python"
fi
if [[ ! -f "$PY" ]]; then
    echo "[dryrun] FAIL: no python in .venv" >&2
    exit 1
fi

echo "[dryrun] Using python: $PY"

# Step 1 — sidecar pytest
echo "[dryrun] === pytest ==="
(cd sidecar && "$ROOT/$PY" -m pytest tests/ -q)

# Step 2 — sidecar pyinstaller bundle
echo "[dryrun] === pyinstaller ==="
(cd sidecar && rm -rf build dist cf-sidecar.spec && \
    "$ROOT/$PY" -m PyInstaller --onefile main.py --name cf-sidecar --noconfirm --log-level WARN --collect-data kernels --exclude-module pkg_resources > pyinstaller.log 2>&1) \
    || { echo "[dryrun] pyinstaller failed; tail of log:"; tail -30 sidecar/pyinstaller.log; exit 1; }
ls -lh sidecar/dist/

# Step 3 — bundled sidecar smoke test
echo "[dryrun] === bundled sidecar smoke ==="
(cd sidecar && "$ROOT/$PY" tests/smoke_bundled_sidecar.py)

# Step 4 — frontend tsc + vite build
echo "[dryrun] === frontend build ==="
npm run build

# Step 5 (skipped) — tauri build
echo "[dryrun] === tauri build (SKIPPED — needs MSVC + signing certs) ==="

echo "[dryrun] PASS — everything up to (but not including) tauri build is green."
