"""
Generates cryptographically strong `admin_api_key` and `webhook_secret`
in `server/server_config.json` if they are still set to default placeholders.
"""

import json
import os
import secrets
import sys


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cfg_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "server", "server_config.json")
    example_path = os.path.join(root, "server", "server_config.example.json")
    if not os.path.exists(cfg_path) and os.path.exists(example_path):
        import shutil
        shutil.copy2(example_path, cfg_path)
        print("  [OK] Создан server/server_config.json из server_config.example.json")
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    mon = cfg.setdefault("monetization", {})
    changed = False
    if not mon.get("admin_api_key") or str(mon.get("admin_api_key")).startswith("CHANGE_ME"):
        mon["admin_api_key"] = "twa_adm_" + secrets.token_hex(16)
        changed = True
    if not mon.get("webhook_secret") or str(mon.get("webhook_secret")).startswith("CHANGE_ME"):
        mon["webhook_secret"] = "twa_wh_" + secrets.token_hex(16)
        changed = True

    if changed:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        print("  [OK] Сгенерированы новые секретные ключи в server/server_config.json")
    else:
        print("  [OK] Секретные ключи уже настроены (не перезаписаны)")

    print(f"  Admin API Key : {mon['admin_api_key']}")
    print(f"  Webhook Secret: {mon['webhook_secret']}")


if __name__ == "__main__":
    main()
