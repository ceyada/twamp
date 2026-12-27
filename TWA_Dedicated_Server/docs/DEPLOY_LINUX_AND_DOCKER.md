# Развёртывание на Linux VPS, Docker, Windows Server и VPN (Radmin / ZeroTier)

Минимальные требования к серверу (на 50–200 одновременных игроков):
- **CPU**: 1–2 vCPU
- **RAM**: 300–512 МБ+ (сам процесс Python потребляет ~45–80 МБ RAM, а с запасом под матчи и кэш — ~100–150 МБ!)
- **Диск**: 1 ГБ свободного места (+ место под `.pack` моды)
- **ОС**: Любой Linux (Ubuntu 20.04/22.04/24.04, Debian 11/12, CentOS/Rocky/Alma 8/9, Arch), Docker, macOS или Windows 10/11/Server.

---

## 1. Автоматическая установка на Linux VPS (рекомендуется)

1. Загрузите папку `TWA_Dedicated_Server` на ваш VPS (или клонируйте репозиторий с GitHub):
   ```bash
   scp -r TWA_Dedicated_Server root@YOUR_VPS_IP:/root/
   ```
2. Подключитесь по SSH и запустите авто-установщик:
   ```bash
   ssh root@YOUR_VPS_IP
   cd /root/TWA_Dedicated_Server
   sudo bash deploy/install_linux.sh
   ```
3. Установщик автоматически:
   - поставит `python3` и `python3-venv` (`apt`, `dnf`, `yum` или `pacman`),
   - скопирует проект в `/opt/twa-server` (не затирая существующую БД `arena.db` при обновлениях!),
   - создаст `server_config.json` из шаблона (если его ещё нет) и сгенерирует криптостойкие `admin_api_key` и `webhook_secret`,
   - откроет порты `8000/tcp`, `5222/tcp`, `55563/udp`, `55564/tcp`, `55565/udp` в `ufw` / `firewalld`,
   - установит и запустит systemd-демон `twa-dedicated-server.service`.

### Полезные команды на Linux:
```bash
sudo systemctl status twa-dedicated-server
sudo journalctl -u twa-dedicated-server -f
sudo systemctl restart twa-dedicated-server
```

> **Облачные провайдеры (Hetzner / DigitalOcean / Timeweb / Selectel / AWS)**: не забудьте открыть порты `8000/TCP`, `5222/TCP`, `55563/UDP`, `55564/TCP`, `55565/UDP` также в облачном Firewall провайдера.

---

## 2. Запуск через Docker / Docker Compose

```bash
cd TWA_Dedicated_Server/deploy
cp .env.example .env
nano .env   # задайте TWA_ADMIN_KEY и TWA_WEBHOOK_SECRET
docker compose up -d --build
```

Постоянные данные:
- `arena.db` и логи хранятся в Docker volume `twa_persist` (сохраняются при обновлениях контейнера).
- `server/mods`, `server/plugins`, `server/server_config.json`, `server/shop_config.json` и `server/economy_config.json` примонтированы напрямую с хоста — все изменения через **`/admin2`** сохраняются постоянно!

---

## 3. Подключение HTTPS-домена для `/admin2`, `/shop` и вебхуков

1. Привяжите домен (например `arena.example.com`) A-записью к IP вашего VPS.
2. Настройте Nginx + Certbot (в конфиге уже выставлен `client_max_body_size 256M;` для загрузки `.pack` модов через `/admin2`):
   ```bash
   sudo apt install -y nginx certbot python3-certbot-nginx
   sudo cp /opt/twa-server/deploy/nginx_reverse_proxy.conf /etc/nginx/sites-available/twa
   sudo sed -i 's/arena.example.com/ВАШ_ДОМЕН/g' /etc/nginx/sites-available/twa
   sudo ln -s /etc/nginx/sites-available/twa /etc/nginx/sites-enabled/
   sudo certbot --nginx -d ВАШ_ДОМЕН
   ```
3. Доступ:
   - Control Center v2: **`https://ВАШ_ДОМЕН/admin2`**
   - Веб-магазин: **`https://ВАШ_ДОМЕН/shop`**
   - Вебхуки ЮKassa: **`https://ВАШ_ДОМЕН/api/webhooks/yookassa?secret=...`**

---

## 4. Игра с друзьями без белого IP (Radmin VPN / ZeroTier / Tailscale)

1. Подключитесь с друзьями в одну виртуальную сеть (Radmin VPN / ZeroTier / Tailscale).
2. Запустите `deploy\install_windows.bat` (от имени Администратора) и `Start_Server.bat`.
3. Друзья добавляют в лаунчер ваш виртуальный IP (например `26.88.14.5:8000`) — `"public_host": "auto"` автоматически выдаст все маршруты!

---

## 5. Резервное копирование (Backup)

- **В 1 клик через браузер**: откройте **`/admin2` → «Система и Бэкапы» → «Скачать бэкап arena.db»** (используется безопасный `sqlite3.backup()` без остановки сервера!).
- **Автоматический cron на Linux**:
  ```cron
  0 4 * * * sqlite3 /opt/twa-server/server/data/arena.db ".backup '/var/backups/twa_arena_$(date +\%F).db'"
  ```
