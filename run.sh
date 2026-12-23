#!/usr/bin/env bash
# Start the screen in your browser at http://localhost:8000
# (or run it straight in a terminal:  .venv/bin/python app.py)
set -euo pipefail
cd "$(dirname "$0")"
source .venv/bin/activate
exec textual serve --port "${PORT:-8000}" "python app.py"
