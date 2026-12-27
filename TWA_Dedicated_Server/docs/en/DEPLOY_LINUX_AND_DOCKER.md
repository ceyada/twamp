# Linux VPS, Docker & Nginx Deployment Guide

> **Language:** [🇷🇺 Русский](../DEPLOY_LINUX_AND_DOCKER.md) | **🇬🇧 English**

The Dedicated Server is 100% cross-platform and runs smoothly on lightweight Linux VPS servers (even **1 vCPU / 512 MB RAM**, using ~45 MB RAM idle and supporting dozens of concurrent players).

---

## 1. Firewall Ports

Open the following ports on your VPS firewall (`ufw`, `firewalld`, or cloud Security Group):

```bash
sudo ufw allow 8000/tcp   # HTTP API, Game Data S3, /shop, /admin, /admin2
sudo ufw allow 5222/tcp   # Dual XMPP (Profile Sync, Friends, Party & Chat)
sudo ufw allow 55563/udp  # Region Ping Echo
sudo ufw allow 55564/tcp  # Lockstep Battle Relay (CAReconn01)
sudo ufw allow 55565/udp  # Built-in Voice Chat Relay
```

---

## 2. Option A: One-Command Linux Installer (`systemd`)

Tested on Ubuntu 20.04/22.04/24.04, Debian 11/12, and CentOS/Rocky Linux:

```bash
cd TWA_Dedicated_Server
chmod +x deploy/install_linux.sh start_server.sh
sudo ./deploy/install_linux.sh
```

The installer automatically:
1. Creates an isolated Python `.venv` and installs `aiohttp`.
2. Creates `server/server_config.json` from `server_config.example.json` and generates strong random `admin_api_key` and `webhook_secret`.
3. Installs and enables the `twa-server.service` systemd unit.
4. Prints your generated Admin API Key and ready-to-open `/admin2` and `/shop` URLs.

Useful `systemd` commands:
```bash
sudo systemctl status twa-server
sudo systemctl restart twa-server
sudo journalctl -u twa-server -f
```

---

## 3. Option B: Docker Compose (Recommended for Portability)

```bash
cd TWA_Dedicated_Server/deploy
cp .env.example .env
nano .env
# Set strong TWA_ADMIN_KEY, TWA_WEBHOOK_SECRET, TWA_SERVER_NAME, and TWA_PUBLIC_HOST=auto (or your VPS IP)
docker compose up -d --build
```

Persistent volumes mounted by `deploy/docker-compose.yml`:
- `twa_persist` -> `/app/persist` (`arena.db` SQLite database and `server.log`)
- `../server/mods` -> `/app/server/mods` (`.pack` mods)
- `../server/plugins` -> `/app/server/plugins` (Python server plugins)
- `../server/shop_config.json` & `../server/economy_config.json` (editable live from `/admin2`)

Check logs & health:
```bash
docker compose logs -f
curl http://127.0.0.1:8000/healthcheck
```

---

## 4. Option C: Nginx Reverse Proxy + HTTPS (Optional)

If you want `https://arena.yourdomain.com/shop` and `https://arena.yourdomain.com/admin2` behind SSL (Let's Encrypt / Certbot), use [`deploy/nginx_reverse_proxy.conf`](../../deploy/nginx_reverse_proxy.conf):
- Already configured with `client_max_body_size 256M;` for `.pack` mod uploads in `/admin2`.
- Note: Game clients still connect directly to TCP `5222`, TCP `55564`, UDP `55563`, and UDP `55565` (keep those ports open directly on the VPS).

---

## 5. Backups

Download a consistent live backup anytime from `/admin2` -> **System & Backups -> Download arena.db Backup** (`sqlite3.backup()` runs safely while players are online!), or schedule a cron job copying `arena.db` using `sqlite3 arena.db ".backup '/backups/arena_$(date +%F).db'"`.
