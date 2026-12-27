"""
Progressive IP-Based Anti-Bruteforce Protection (`server/security.py`)

Protects account logins (`/api/auth/login`), server access password verification
(`/api/server/verify_password`, password-protected `/api/auth/*`), and Admin API keys
(`/api/admin/*`, `/api/admin2/*`) against password guessing by IP address (NOT by login,
so attackers cannot lock out another player's account).

Escalation schedule per IP:
  - 5 consecutive misses -> blocked for  5 minutes  (300 s)
  - next 5 misses        -> blocked for 15 minutes  (900 s)
  - next 5 misses        -> blocked for  1 hour    (3600 s)
  - next 5 misses (and+) -> blocked for 24 hours  (86400 s)
  - Any successful authentication (when not currently blocked) resets counters & strike level to 0!
"""

import logging
import math
import threading
import time
from typing import Any
from aiohttp import web

from server.config import load_server_config
from server.db import database as db_mod

logger = logging.getLogger("twa.security")

FAILS_PER_BAN = 5
BAN_DURATIONS_SEC: tuple[int, ...] = (
    5 * 60,       # Level 1: 5 minutes
    15 * 60,      # Level 2: 15 minutes
    60 * 60,      # Level 3: 1 hour
    24 * 60 * 60, # Level 4+: 24 hours (1 day)
)


def format_duration_ru_en(seconds: int) -> tuple[str, str]:
    sec = max(1, int(seconds))
    if sec >= 3600:
        h = sec // 3600
        m = (sec % 3600) // 60
        if m:
            return f"{h} ч {m} мин", f"{h}h {m}m"
        return f"{h} ч", f"{h}h"
    if sec >= 60:
        m = sec // 60
        s = sec % 60
        if s and m < 10:
            return f"{m} мин {s} сек", f"{m}m {s}s"
        return f"{m} мин", f"{m}m"
    return f"{sec} сек", f"{sec}s"


def get_client_ip(request: web.Request) -> str:
    """
    Returns the client's TCP peer IP by default (immune to forged X-Forwarded-For headers).
    Honors X-Forwarded-For ONLY when `trust_proxy_headers: true` is explicitly configured.
    """
    cfg = load_server_config()
    if cfg.get("trust_proxy_headers"):
        xff = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if xff:
            return xff
    return (request.remote or "unknown").strip() or "unknown"


class IpBruteforceGuard:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._initialized_db_path: str | None = None

    def _ensure_table(self, conn) -> None:
        cur_path = getattr(db_mod.db, "db_path", None)
        if self._initialized_db_path == cur_path:
            return
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ip_bruteforce (
                ip TEXT PRIMARY KEY,
                fail_count INTEGER NOT NULL DEFAULT 0,
                strike_level INTEGER NOT NULL DEFAULT 0,
                blocked_until REAL NOT NULL DEFAULT 0.0,
                updated_at REAL NOT NULL DEFAULT 0.0
            )
            """
        )
        conn.commit()
        self._initialized_db_path = cur_path

    def check_blocked(self, ip: str, now: float | None = None) -> tuple[bool, int, int]:
        """Returns `(is_blocked, retry_after_sec, strike_level)`."""
        ts = time.time() if now is None else float(now)
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                row = conn.execute(
                    "SELECT strike_level, blocked_until FROM ip_bruteforce WHERE ip = ?",
                    (ip,),
                ).fetchone()
                if not row:
                    return False, 0, 0
                blocked_until = float(row["blocked_until"] or 0.0)
                strike_level = int(row["strike_level"] or 0)
                if blocked_until > ts:
                    rem = max(1, int(math.ceil(blocked_until - ts)))
                    return True, rem, strike_level
                return False, 0, strike_level

    def record_failure(self, ip: str, now: float | None = None) -> dict[str, Any]:
        """
        Records one failed password attempt for `ip`.
        Every 5 consecutive misses escalate the IP block duration:
          5 min -> 15 min -> 1 hour -> 24 hours.
        """
        ts = time.time() if now is None else float(now)
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                row = conn.execute(
                    "SELECT fail_count, strike_level, blocked_until FROM ip_bruteforce WHERE ip = ?",
                    (ip,),
                ).fetchone()
                if row:
                    fail_count = int(row["fail_count"] or 0)
                    strike_level = int(row["strike_level"] or 0)
                    blocked_until = float(row["blocked_until"] or 0.0)
                else:
                    fail_count = 0
                    strike_level = 0
                    blocked_until = 0.0

                # Already actively blocked: do not escalate further while ban is active
                if blocked_until > ts:
                    rem = max(1, int(math.ceil(blocked_until - ts)))
                    return {
                        "blocked": True,
                        "retry_after": rem,
                        "strike_level": strike_level,
                        "attempts_remaining": 0,
                    }

                fail_count += 1
                if fail_count >= FAILS_PER_BAN:
                    strike_level += 1
                    fail_count = 0
                    idx = min(strike_level - 1, len(BAN_DURATIONS_SEC) - 1)
                    duration = BAN_DURATIONS_SEC[idx]
                    blocked_until = ts + duration
                    conn.execute(
                        """
                        INSERT INTO ip_bruteforce (ip, fail_count, strike_level, blocked_until, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(ip) DO UPDATE SET
                            fail_count = excluded.fail_count,
                            strike_level = excluded.strike_level,
                            blocked_until = excluded.blocked_until,
                            updated_at = excluded.updated_at
                        """,
                        (ip, fail_count, strike_level, blocked_until, ts),
                    )
                    conn.commit()
                    logger.warning(
                        f"[SECURITY] IP {ip} blocked for {duration}s (strike level {strike_level}) after {FAILS_PER_BAN} failed attempts"
                    )
                    return {
                        "blocked": True,
                        "retry_after": duration,
                        "strike_level": strike_level,
                        "attempts_remaining": 0,
                    }

                conn.execute(
                    """
                    INSERT INTO ip_bruteforce (ip, fail_count, strike_level, blocked_until, updated_at)
                    VALUES (?, ?, ?, 0.0, ?)
                    ON CONFLICT(ip) DO UPDATE SET
                        fail_count = excluded.fail_count,
                        strike_level = excluded.strike_level,
                        blocked_until = 0.0,
                        updated_at = excluded.updated_at
                    """,
                    (ip, fail_count, strike_level, ts),
                )
                conn.commit()
                return {
                    "blocked": False,
                    "retry_after": 0,
                    "strike_level": strike_level,
                    "attempts_remaining": max(0, FAILS_PER_BAN - fail_count),
                }

    def record_success(self, ip: str) -> None:
        """Fully resets failed attempts and strike escalation for `ip` upon valid login."""
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                conn.execute("DELETE FROM ip_bruteforce WHERE ip = ?", (ip,))
                conn.commit()

    def list_records(self, now: float | None = None) -> list[dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                rows = conn.execute(
                    "SELECT ip, fail_count, strike_level, blocked_until, updated_at "
                    "FROM ip_bruteforce ORDER BY blocked_until DESC, updated_at DESC"
                ).fetchall()
                out: list[dict[str, Any]] = []
                for r in rows:
                    bu = float(r["blocked_until"] or 0.0)
                    rem = max(0, int(math.ceil(bu - ts))) if bu > ts else 0
                    out.append(
                        {
                            "ip": r["ip"],
                            "fail_count": int(r["fail_count"] or 0),
                            "strike_level": int(r["strike_level"] or 0),
                            "blocked": rem > 0,
                            "retry_after": rem,
                            "blocked_until": int(bu),
                            "updated_at": int(r["updated_at"] or 0),
                        }
                    )
                return out

    def unban_ip(self, ip: str) -> bool:
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                cur = conn.execute("DELETE FROM ip_bruteforce WHERE ip = ?", (ip,))
                conn.commit()
                return cur.rowcount > 0

    def clear_all(self) -> int:
        with self._lock:
            with db_mod.db._connect() as conn:
                self._ensure_table(conn)
                cur = conn.execute("DELETE FROM ip_bruteforce")
                conn.commit()
                return int(cur.rowcount or 0)


ip_guard = IpBruteforceGuard()


def make_rate_limit_response(retry_after: int, strike_level: int) -> web.Response:
    dur_ru, dur_en = format_duration_ru_en(retry_after)
    return web.json_response(
        {
            "status": "error",
            "error": "rate_limited",
            "code": "rate_limited",
            "retry_after": int(retry_after),
            "ban_level": int(strike_level),
            "message": (
                f"Слишком много неверных попыток. IP заблокирован на {dur_ru} / "
                f"Too many failed attempts. IP blocked for {dur_en}."
            ),
        },
        status=429,
        headers={"Retry-After": str(int(retry_after))},
    )


def check_ip_rate_limit(request: web.Request) -> web.Response | None:
    ip = get_client_ip(request)
    blocked, retry_after, level = ip_guard.check_blocked(ip)
    if blocked:
        return make_rate_limit_response(retry_after, level)
    return None
