#!/usr/bin/env bash
# One-time setup on macOS or Linux.  Needs Python 3.12 and git.
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON:-python3.12}"
command -v "$PY" >/dev/null || { echo "Python 3.12 not found. Install it, or run: PYTHON=python3 ./setup.sh"; exit 1; }

"$PY" -m venv .venv
# Long timeouts and retries for slow connections.  A failed pip upgrade is not a problem.
.venv/bin/python -m pip install --upgrade pip --timeout 120 --retries 10 || true
# constraints.txt pins the exact versions that were tested together, so pip has nothing to search for.
.venv/bin/python -m pip install --timeout 120 --retries 10 -r requirements.txt -c constraints.txt

# Kronos model code (MIT licence).  The weights download on first run (about 115 MB).
if [ ! -d vendor/Kronos ]; then
  mkdir -p vendor
  git clone --depth 1 https://github.com/shiyu-coder/Kronos vendor/Kronos
fi

[ -f .env ] || cp .env.example .env

echo
echo "Setup done.  Calling every feed once (OpenBB builds itself on this first run, about a minute)..."
.venv/bin/python feedcheck.py || true
echo
echo "Next: put your FRED key in .env (optional), then start the screen with ./run.sh"
