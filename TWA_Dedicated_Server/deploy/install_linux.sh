#!/usr/bin/env bash
# ============================================================================
# Total War: Arena — Universal Linux VPS Auto-Installer (systemd + Firewall)
# Supports: Ubuntu, Debian, CentOS, Rocky Linux, AlmaLinux, Fedora, Arch Linux
# Usage:    sudo bash deploy/install_linux.sh
# ============================================================================
set -euo pipefail

if [ "${EUID:-$(id -u)}" -ne 0 ]; then
  echo "[ERROR] Запустите скрипт с правами root: sudo bash deploy/install_linux.sh"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SRC_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
INSTALL_DIR="${TWA_INSTALL_DIR:-/opt/twa-server}"
SERVICE_NAME="twa-dedicated-server"
SERVICE_USER="twaserver"

echo "========================================================================"
echo "  Total War: Arena — Авто-установщик Linux Dedicated Server"
echo "========================================================================"
echo "  Источник         : $SRC_ROOT"
echo "  Папка установки  : $INSTALL_DIR"
echo "========================================================================"

# 1. Install Python 3 + venv if missing
install_python() {
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq
    apt-get install -y -qq python3 python3-venv python3-pip rsync curl
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y -q python3 python3-pip rsync curl
  elif command -v yum >/dev/null 2>&1; then
    yum install -y -q python3 python3-pip rsync curl
  elif command -v pacman >/dev/null 2>&1; then
    pacman -Sy --noconfirm python python-pip rsync curl
  else
    echo "[WARN] Неизвестный пакетный менеджер — убедитесь, что python3 >= 3.10 установлен."
  fi
}

if ! command -v python3 >/dev/null 2>&1 || ! python3 -m venv --help >/dev/null 2>&1; then
  echo "[1/6] Устанавливаю Python 3 и venv..."
  install_python
else
  echo "[1/6] Python 3 найден: $(python3 --version)"
fi

# 2. Create dedicated unprivileged system user
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
  echo "[2/6] Создаю системного пользователя $SERVICE_USER..."
  useradd --system --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER" 2>/dev/null || \
  useradd --system --no-create-home --shell /sbin/nologin "$SERVICE_USER"
else
  echo "[2/6] Пользователь $SERVICE_USER уже существует."
fi

# 3. Copy files cleanly into /opt/twa-server (preserving existing arena.db and custom configs!)
echo "[3/6] Копирую файлы сервера в $INSTALL_DIR..."
mkdir -p "$INSTALL_DIR"
if [ "$(realpath "$SRC_ROOT")" != "$(realpath "$INSTALL_DIR")" ]; then
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --exclude='.venv' --exclude='__pycache__' \
      --exclude='server/data/arena.db*' \
      --exclude='server/server.log' \
      "$SRC_ROOT/" "$INSTALL_DIR/"
  else
    cp -rn "$SRC_ROOT/." "$INSTALL_DIR/"
  fi
fi

# 4. Build virtual environment & install requirements
echo "[4/6] Настраиваю виртуальное окружение и зависимости..."
python3 -m venv "$INSTALL_DIR/.venv"
"$INSTALL_DIR/.venv/bin/pip" install --upgrade pip >/dev/null
"$INSTALL_DIR/.venv/bin/pip" install -r "$INSTALL_DIR/requirements.txt" >/dev/null

# 5. Auto-generate strong Admin API Key & Webhook Secret if still default
echo "[5/6] Проверяю ключи безопасности в server/server_config.json..."
if [ ! -f "$INSTALL_DIR/server/server_config.json" ] && [ -f "$INSTALL_DIR/server/server_config.example.json" ]; then
  cp "$INSTALL_DIR/server/server_config.example.json" "$INSTALL_DIR/server/server_config.json"
fi
GENERATED_INFO=$("$INSTALL_DIR/.venv/bin/python" - "$INSTALL_DIR/server/server_config.json" <<'PYEOF'
import json, secrets, sys
path = sys.argv[1]
with open(path, "r", encoding="utf-8") as f:
    cfg = json.load(f)
mon = cfg.setdefault("monetization", {})
changed = False
if str(mon.get("admin_api_key", "")).startswith("CHANGE_ME") or not mon.get("admin_api_key"):
    mon["admin_api_key"] = "twa_adm_" + secrets.token_hex(16)
    changed = True
if str(mon.get("webhook_secret", "")).startswith("CHANGE_ME") or not mon.get("webhook_secret"):
    mon["webhook_secret"] = "twa_wh_" + secrets.token_hex(16)
    changed = True
if changed:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
print(f"{mon['admin_api_key']}|{mon['webhook_secret']}|{cfg.get('http_port',8000)}|{cfg.get('xmpp_port',5222)}|{cfg.get('ping_udp_port',55563)}|{cfg.get('relay_tcp_port',55564)}|{cfg.get('voice_udp_port',55565)}")
PYEOF
)

IFS='|' read -r ADMIN_KEY WH_SECRET HTTP_PORT XMPP_PORT UDP_PORT RELAY_PORT VOICE_PORT <<< "$GENERATED_INFO"
chown -R "$SERVICE_USER:$SERVICE_USER" "$INSTALL_DIR"
chmod +x "$INSTALL_DIR/start_server.sh" "$INSTALL_DIR/deploy/install_linux.sh"

# 6. Open Firewall ports & install systemd daemon
echo "[6/6] Настраиваю Firewall и systemd-сервис ($SERVICE_NAME)..."
if command -v ufw >/dev/null 2>&1 && ufw status | grep -qi "active"; then
  ufw allow "${HTTP_PORT}/tcp" >/dev/null
  ufw allow "${XMPP_PORT}/tcp" >/dev/null
  ufw allow "${UDP_PORT}/udp" >/dev/null
  ufw allow "${RELAY_PORT}/tcp" >/dev/null
  ufw allow "${VOICE_PORT}/udp" >/dev/null
  echo "  -> UFW порты открыты: ${HTTP_PORT}/tcp, ${XMPP_PORT}/tcp, ${UDP_PORT}/udp, ${RELAY_PORT}/tcp, ${VOICE_PORT}/udp"
elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
  firewall-cmd --permanent --add-port="${HTTP_PORT}/tcp" >/dev/null
  firewall-cmd --permanent --add-port="${XMPP_PORT}/tcp" >/dev/null
  firewall-cmd --permanent --add-port="${UDP_PORT}/udp" >/dev/null
  firewall-cmd --permanent --add-port="${RELAY_PORT}/tcp" >/dev/null
  firewall-cmd --permanent --add-port="${VOICE_PORT}/udp" >/dev/null
  firewall-cmd --reload >/dev/null
  echo "  -> firewalld порты открыты: ${HTTP_PORT}/tcp, ${XMPP_PORT}/tcp, ${UDP_PORT}/udp, ${RELAY_PORT}/tcp, ${VOICE_PORT}/udp"
fi

cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=Total War: Arena — Open Dedicated Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
Group=${SERVICE_USER}
WorkingDirectory=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/python ${INSTALL_DIR}/server/run_server.py
Restart=always
RestartSec=3
LimitNOFILE=65536
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "${SERVICE_NAME}"
sleep 1

PUB_IP=$(curl -4 -fsS --max-time 3 https://api.ipify.org 2>/dev/null || hostname -I | awk '{print $1}')

echo ""
echo "========================================================================"
echo "  УСТАНОВКА ЗАВЕРШЕНА! Сервер запущен и добавлен в автозагрузку."
echo "========================================================================"
echo "  Адрес для лаунчера игроков : ${PUB_IP}:${HTTP_PORT}"
echo "  Магазин сервера (/shop)    : http://${PUB_IP}:${HTTP_PORT}/shop"
echo "  Control Center v2 (/admin2): http://${PUB_IP}:${HTTP_PORT}/admin2"
echo "  Админ-панель v1 (/admin)   : http://${PUB_IP}:${HTTP_PORT}/admin"
echo "  Admin API Key              : ${ADMIN_KEY}"
echo "  Webhook HMAC Secret        : ${WH_SECRET}"
echo "------------------------------------------------------------------------"
echo "  Управление сервисом:"
echo "    sudo systemctl status ${SERVICE_NAME}"
echo "    sudo systemctl restart ${SERVICE_NAME}"
echo "    sudo journalctl -u ${SERVICE_NAME} -f"
echo "  Конфиги:"
echo "    ${INSTALL_DIR}/server/server_config.json"
echo "    ${INSTALL_DIR}/server/shop_config.json"
echo "    ${INSTALL_DIR}/server/economy_config.json"
echo "  Папка модов (.pack) и плагинов (.py):"
echo "    ${INSTALL_DIR}/server/mods/"
echo "    ${INSTALL_DIR}/server/plugins/"
echo "========================================================================"
