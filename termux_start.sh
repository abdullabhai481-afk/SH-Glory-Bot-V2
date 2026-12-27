#!/usr/bin/env bash
# ============================================================
#  SH WEBLAB GLORY — V17  Termux launcher (Android phone)
#
#  Uses the python that already exists in Termux (no venv needed).
#  Run:   bash termux_start.sh
#  Stop:  Ctrl + C   (or: tmux kill-session -t glory)
# ============================================================
set -euo pipefail
cd "$(dirname "$0")"

echo "[1/4] python check ..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "!! python3 not found. Run:  pkg install python"
  exit 1
fi
python3 -V

echo "[2/4] installing requirements (first run can take a few minutes) ..."
python3 -m pip install --upgrade pip >/dev/null 2>&1 || true
python3 -m pip install -r requirements.txt

echo "[3/4] env file ..."
if [ ! -f .env ]; then
  cp .env.example .env
  echo "    created .env  ->  edit if needed:  nano .env"
fi

# phone-friendly defaults (only applied if the user did not set them)
grep -q '^SH_API_PORT=' .env || echo 'SH_API_PORT=8080' >> .env
grep -q '^SH_API_HOST=' .env || echo 'SH_API_HOST=0.0.0.0' >> .env
grep -q '^SH_GEN_PARALLEL=' .env || echo 'SH_GEN_PARALLEL=4' >> .env
grep -q '^SH_GEN_WORKERS=' .env || echo 'SH_GEN_WORKERS=6' >> .env

echo "[4/4] starting API server ..."
echo "    panel : http://127.0.0.1:$(grep '^SH_API_PORT=' .env | cut -d= -f2)"
echo "    stop  : Ctrl + C"
echo
export PYTHONUNBUFFERED=1
exec python3 api_server.py
