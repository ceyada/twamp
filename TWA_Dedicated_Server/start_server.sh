#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/2] Creating Python virtual environment (.venv)..."
  python3 -m venv .venv
  echo "[2/2] Installing dependencies..."
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi

if [ ! -f "server/server_config.json" ] && [ -f "server/server_config.example.json" ]; then
  echo "[INFO] Creating server/server_config.json from template..."
  cp server/server_config.example.json server/server_config.json
fi

exec .venv/bin/python server/run_server.py
