#!/usr/bin/env bash
# ============================================================
#  SH WEBLAB API — one-shot VPS installer (Ubuntu / Debian)
#
#  Usage:   sudo bash deploy/install.sh [port]
#  Default: port 8080
#
#  What it does:
#    - creates .venv and installs requirements.txt
#    - generates api_key.txt (random 48-char key)
#    - installs & enables the systemd service (auto-start on reboot)
#    - opens the port in ufw (if ufw is active)
# ============================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${SH_API_PORT:-8080}}"
SERVICE="sh-weblab-api"
RUN_USER="${SUDO_USER:-$(whoami)}"

PY="$(command -v python3.12 || command -v python3.11 || command -v python3.10 || command -v python3 || true)"
if [ -z "$PY" ]; then
  echo "!! python3 not found. Run: sudo apt update && sudo apt install -y python3 python3-venv python3-pip"
  exit 1
fi

echo "[1/6] python : $("$PY" --version 2>&1)   dir : $APP_DIR"

echo "[2/6] virtualenv + requirements ..."
cd "$APP_DIR"
if [ ! -d .venv ]; then
  "$PY" -m venv .venv 2>/dev/null || {
    echo "python3-venv missing -> installing via apt ..."
    apt-get update -y && apt-get install -y python3-venv python3-pip
    "$PY" -m venv .venv
  }
fi
./.venv/bin/pip install --upgrade pip >/dev/null
./.venv/bin/pip install -r requirements.txt

echo "[3/6] api key ..."
if [ ! -s api_key.txt ]; then
  ./.venv/bin/python -c "import secrets; print(secrets.token_hex(24))" > api_key.txt
  chmod 600 api_key.txt
fi

cat > .env <<EOF
SH_API_HOST=0.0.0.0
SH_API_PORT=$PORT
PYTHONUNBUFFERED=1
EOF

echo "[4/6] systemd service ..."
if [ "$(id -u)" -ne 0 ]; then
  echo "!! run as root so the systemd service can be installed:  sudo bash deploy/install.sh $PORT"
  exit 1
fi

cat > "/etc/systemd/system/${SERVICE}.service" <<EOF
[Unit]
Description=SH WEBLAB API Server (Free Fire Guild Glory)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${RUN_USER}
WorkingDirectory=${APP_DIR}
EnvironmentFile=-${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/api_server.py
Restart=always
RestartSec=5
LimitNOFILE=65535

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${SERVICE}" >/dev/null 2>&1 || true
systemctl restart "${SERVICE}"

echo "[5/6] firewall ..."
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi "active"; then
  ufw allow "${PORT}/tcp" >/dev/null 2>&1 || true
  echo "      ufw: opened ${PORT}/tcp"
else
  echo "      ufw not active (open ${PORT}/tcp in your VPS provider's firewall / security group)"
fi

sleep 2
echo "[6/6] service status ..."
systemctl --no-pager --full status "${SERVICE}" | sed -n '1,12p' || true

VPS_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "============================================================"
echo "  SH WEBLAB API is installed and running"
echo "  URL      : http://${VPS_IP:-<your-vps-ip>}:${PORT}"
echo "  API key  : $(cat "${APP_DIR}/api_key.txt")"
echo "  Logs     : journalctl -u ${SERVICE} -f"
echo "  Restart  : systemctl restart ${SERVICE}"
echo "  Stop     : systemctl stop ${SERVICE}"
echo "============================================================"
echo
echo "Try it:"
echo "  curl -H \"X-API-Key: $(cat "${APP_DIR}/api_key.txt")\" http://127.0.0.1:${PORT}/api/v1/health"
echo
