#!/usr/bin/env bash
# Run the SH WEBLAB API server in the foreground (for screens/tmux/manual testing)
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -x .venv/bin/python ]; then
  PY=".venv/bin/python"
else
  PY="python3"
fi
export PYTHONUNBUFFERED=1
exec "$PY" api_server.py
