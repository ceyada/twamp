"""
Total War: Arena — Decentralized Zero-Cost Server Discovery Beacon
(`server/beacon_service.py`)

Runs two completely free, zero-registration discovery mechanisms inside the server:
  1. Global Internet P2P Beacon via BitTorrent Mainline DHT (BEP-5, pure Python UDP):
     - Hashes `beacon_marker` (default `twamp-server-beacon-v1`) into a 20-byte SHA-1 info_hash.
     - Periodically announces this server's `http_port` to the closest nodes in the global
       20M-node Mainline DHT network — zero central server, zero VPS, zero accounts!
     - Any TWA Launcher querying the same marker discovers live server `IP:Port` addresses
       automatically and verifies them via `GET /api/server/info`.
  2. LAN / Radmin VPN / Hamachi UDP Broadcast Beacon (`UDP 55566`):
     - Instantly responds to `TWAMP_DISCOVER_V1` UDP broadcasts with live server metadata
       (name, HTTP port, password_protected flag, online count, VIP rate, mods count).
"""

import asyncio
import hashlib
import json
import logging
import os
import socket
import struct
import time
from typing import Any

from server.config import load_server_config
from server.handlers.mods_handler import list_server_mods

logger = logging.getLogger("twa.beacon")

DEFAULT_BEACON_MARKER = "twamp-server-beacon-v1"
DEFAULT_LAN_BEACON_PORT = 55566
LAN_DISCOVER_MAGIC = b"TWAMP_DISCOVER_V1"

DHT_BOOTSTRAP_NODES: tuple[tuple[str, int], ...] = (
    ("router.bittorrent.com", 6881),
    ("dht.transmissionbt.com", 6881),
    ("router.utorrent.com", 6881),
    ("dht.libtorrent.org", 25401),
    ("dht.aelitis.com", 6881),
)


# ------------------------------------------------------------------
# Minimal RFC-compliant BEP-3 / BEP-5 Bencode Encoder & Decoder
# ------------------------------------------------------------------
def bencode(obj: Any) -> bytes:
    if isinstance(obj, int):
        return f"i{obj}e".encode("ascii")
    if isinstance(obj, bytes):
        return f"{len(obj)}:".encode("ascii") + obj
    if isinstance(obj, str):
        b = obj.encode("utf-8")
        return f"{len(b)}:".encode("ascii") + b
    if isinstance(obj, (list, tuple)):
        return b"l" + b"".join(bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        items = []
        for k, v in obj.items():
            kb = k if isinstance(k, bytes) else str(k).encode("utf-8")
            items.append((kb, v))
        items.sort(key=lambda x: x[0])
        return b"d" + b"".join(bencode(kb) + bencode(v) for kb, v in items) + b"e"
    raise TypeError(f"Unsupported bencode type: {type(obj)}")


def _bdecode_at(buf: bytes, idx: int) -> tuple[Any, int]:
    ch = buf[idx : idx + 1]
    if ch == b"i":
        end = buf.index(b"e", idx + 1)
        return int(buf[idx + 1 : end]), end + 1
    if ch == b"l":
        idx += 1
        out = []
        while buf[idx : idx + 1] != b"e":
            val, idx = _bdecode_at(buf, idx)
            out.append(val)
        return out, idx + 1
    if ch == b"d":
        idx += 1
        out = {}
        while buf[idx : idx + 1] != b"e":
            k, idx = _bdecode_at(buf, idx)
            v, idx = _bdecode_at(buf, idx)
            out[k] = v
        return out, idx + 1
    colon = buf.index(b":", idx)
    length = int(buf[idx:colon])
    start = colon + 1
    return buf[start : start + length], start + length


def bdecode(buf: bytes) -> Any:
    val, _ = _bdecode_at(buf, 0)
    return val


def marker_to_info_hash(marker: str) -> bytes:
    clean = (marker or DEFAULT_BEACON_MARKER).strip() or DEFAULT_BEACON_MARKER
    return hashlib.sha1(clean.encode("utf-8")).digest()


def _parse_compact_nodes(raw: bytes) -> list[tuple[bytes, str, int]]:
    out: list[tuple[bytes, str, int]] = []
    if not isinstance(raw, bytes):
        return out
    for i in range(0, len(raw) - (len(raw) % 26), 26):
        nid = raw[i : i + 20]
        ip = socket.inet_ntoa(raw[i + 20 : i + 24])
        port = struct.unpack_from("!H", raw, i + 24)[0]
        if 1 <= port <= 65535 and not ip.startswith("0.") and not ip.startswith("127."):
            out.append((nid, ip, port))
    return out


def _xor_dist(a: bytes, b: bytes) -> int:
    return int.from_bytes(a, "big") ^ int.from_bytes(b, "big")


# ------------------------------------------------------------------
# Asyncio UDP Protocols (DHT Announcer + LAN Broadcast Responder)
# ------------------------------------------------------------------
class _DhtUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, on_packet):
        self.on_packet = on_packet
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data: bytes, addr):
        try:
            self.on_packet(data, addr)
        except Exception:
            pass

    def error_received(self, exc):
        pass


class _LanBeaconProtocol(asyncio.DatagramProtocol):
    def __init__(self, info_provider):
        self.info_provider = info_provider
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data: bytes, addr):
        if not data or not data.startswith(LAN_DISCOVER_MAGIC):
            return
        try:
            payload = self.info_provider()
            # Optional marker filter: `TWAMP_DISCOVER_V1|<marker>`
            parts = data.decode("utf-8", errors="ignore").split("|", 1)
            if len(parts) == 2 and parts[1].strip():
                if parts[1].strip() != payload.get("marker"):
                    return
            resp = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if self.transport:
                self.transport.sendto(resp, addr)
        except Exception:
            pass

    def error_received(self, exc):
        pass


class BeaconService:
    """
    Unified Zero-Cost Beacon Service:
      - Announces this server on the global BitTorrent Mainline DHT (BEP-5)
      - Responds to LAN / Radmin VPN UDP discovery probes on port 55566
    """

    def __init__(
        self,
        bind_host: str = "0.0.0.0",
        http_port: int = 8000,
        lan_port: int = DEFAULT_LAN_BEACON_PORT,
        xmpp_server=None,
    ):
        self.bind_host = bind_host
        self.http_port = int(http_port)
        self.lan_port = int(lan_port)
        self.xmpp_server = xmpp_server

        self.node_id = os.urandom(20)
        self._dht_transport: asyncio.DatagramTransport | None = None
        self._lan_transport: asyncio.DatagramTransport | None = None
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()

        # Pending DHT transactions: tid -> asyncio.Future
        self._pending: dict[bytes, asyncio.Future] = {}
        self._tid_counter = 0

        # Live telemetry for /admin2 & /api/server/info
        self.announced_nodes: int = 0
        self.discovered_peers_seen: int = 0
        self.last_announce_at: int = 0
        self.last_error: str = ""
        self.lan_active: bool = False

    def _next_tid(self) -> bytes:
        self._tid_counter = (self._tid_counter + 1) & 0xFFFF
        return struct.pack("!H", self._tid_counter)

    def _build_lan_payload(self) -> dict[str, Any]:
        cfg = load_server_config()
        online = len(self.xmpp_server.online_user_ids()) if self.xmpp_server else 0
        mods = list_server_mods()
        return {
            "magic": "TWAMP_BEACON_V1",
            "name": cfg.get("server_name", "Total War: Arena — Open Dedicated Server"),
            "motd": cfg.get("motd", ""),
            "region": cfg.get("region", "global"),
            "http_port": int(cfg.get("http_port", self.http_port)),
            "password_protected": bool(str(cfg.get("server_password") or "")),
            "online_players": online,
            "max_players": 200,
            "vip_multiplier": float(cfg.get("vip_reward_multiplier", 1.5)),
            "mods_count": len(mods),
            "marker": str(cfg.get("beacon_marker") or DEFAULT_BEACON_MARKER),
        }

    def get_status(self) -> dict[str, Any]:
        cfg = load_server_config()
        marker = str(cfg.get("beacon_marker") or DEFAULT_BEACON_MARKER)
        return {
            "enabled": bool(cfg.get("beacon_enabled", True)),
            "marker": marker,
            "info_hash": marker_to_info_hash(marker).hex(),
            "announced_nodes": self.announced_nodes,
            "last_announce_at": self.last_announce_at,
            "lan_active": self.lan_active,
            "lan_port": self.lan_port,
            "last_error": self.last_error,
        }

    def _on_dht_packet(self, data: bytes, addr):
        try:
            msg = bdecode(data)
        except Exception:
            return
        if not isinstance(msg, dict):
            return
        y = msg.get(b"y")
        tid = msg.get(b"t")
        if y == b"r" and isinstance(tid, bytes):
            fut = self._pending.pop(tid, None)
            if fut and not fut.done():
                fut.set_result((msg.get(b"r") or {}, addr))
        elif y == b"q" and isinstance(tid, bytes) and self._dht_transport:
            # Politely reply to incoming DHT ping so peers keep our announcement fresh
            if msg.get(b"q") == b"ping":
                pong = bencode({b"t": tid, b"y": b"r", b"r": {b"id": self.node_id}})
                self._dht_transport.sendto(pong, addr)

    async def _dht_rpc(self, ip: str, port: int, query: bytes, args: dict, timeout: float = 2.5) -> dict | None:
        if not self._dht_transport:
            return None
        tid = self._next_tid()
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending[tid] = fut
        pkt = bencode({b"t": tid, b"y": b"q", b"q": query, b"a": args})
        try:
            self._dht_transport.sendto(pkt, (ip, port))
            res, _addr = await asyncio.wait_for(fut, timeout=timeout)
            return res if isinstance(res, dict) else None
        except Exception:
            self._pending.pop(tid, None)
            return None

    async def announce_once(self) -> int:
        """
        Performs a Kademlia lookup for `marker_to_info_hash(marker)` on Mainline DHT
        and announces this server's `http_port` to the closest nodes.
        """
        cfg = load_server_config()
        if not cfg.get("beacon_enabled", True):
            self.announced_nodes = 0
            return 0

        marker = str(cfg.get("beacon_marker") or DEFAULT_BEACON_MARKER)
        info_hash = marker_to_info_hash(marker)
        http_port = int(cfg.get("http_port", self.http_port))

        loop = asyncio.get_running_loop()
        # 1. Resolve bootstrap routers
        candidates: dict[tuple[str, int], bytes] = {}
        for host, port in DHT_BOOTSTRAP_NODES:
            try:
                infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
                if infos:
                    ip = infos[0][4][0]
                    candidates[(ip, port)] = hashlib.sha1(f"{ip}:{port}".encode()).digest()
            except Exception:
                continue

        if not candidates:
            self.last_error = "Unable to resolve DHT bootstrap routers (offline or DNS blocked)"
            return 0

        queried: set[tuple[str, int]] = set()
        tokens: dict[tuple[str, int], tuple[bytes, bytes]] = {}  # (ip, port) -> (node_id, token)

        # 2. Iterative Kademlia get_peers walk (up to 8 rounds, 12 parallel queries/round)
        #    Converges across ~20M Mainline DHT nodes to the true top-16 closest XOR nodes (~21-24 bits).
        for _round in range(8):
            closest_all = sorted(candidates.items(), key=lambda item: _xor_dist(item[1], info_hash))
            # Stop early once the 16 closest known nodes have all been queried (converged)
            if _round >= 4 and all(addr in queried for addr, _ in closest_all[:16]):
                break
            unqueried = [(addr, nid) for addr, nid in closest_all if addr not in queried]
            if not unqueried:
                break
            batch = unqueried[:12]
            for addr, _ in batch:
                queried.add(addr)

            coros = [
                self._dht_rpc(
                    ip,
                    port,
                    b"get_peers",
                    {b"id": self.node_id, b"info_hash": info_hash},
                    timeout=1.6,
                )
                for (ip, port), _ in batch
            ]
            results = await asyncio.gather(*coros, return_exceptions=True)

            for ((ip, port), _), res in zip(batch, results):
                if not isinstance(res, dict):
                    continue
                rnid = res.get(b"id")
                tok = res.get(b"token")
                if isinstance(rnid, bytes) and len(rnid) == 20 and isinstance(tok, bytes) and tok:
                    tokens[(ip, port)] = (rnid, tok)
                nodes_raw = res.get(b"nodes")
                if isinstance(nodes_raw, bytes):
                    for nid, nip, nport in _parse_compact_nodes(nodes_raw):
                        if (nip, nport) not in candidates:
                            candidates[(nip, nport)] = nid
                vals = res.get(b"values")
                if isinstance(vals, list):
                    self.discovered_peers_seen = max(self.discovered_peers_seen, len(vals))

        if not tokens:
            self.last_error = "No DHT nodes returned announce tokens (UDP 6881 may be blocked)"
            self.announced_nodes = 0
            return 0

        # 3. Announce our HTTP port to the 16 closest nodes that issued valid tokens
        sorted_targets = sorted(tokens.items(), key=lambda kv: _xor_dist(kv[1][0], info_hash))[:16]
        ann_coros = [
            self._dht_rpc(
                ip,
                port,
                b"announce_peer",
                {
                    b"id": self.node_id,
                    b"implied_port": 0,
                    b"info_hash": info_hash,
                    b"port": http_port,
                    b"token": tok,
                },
                timeout=2.5,
            )
            for (ip, port), (_nid, tok) in sorted_targets
        ]
        ann_results = await asyncio.gather(*ann_coros, return_exceptions=True)
        ok_cnt = sum(1 for r in ann_results if isinstance(r, dict))

        self.announced_nodes = ok_cnt
        self.last_announce_at = int(time.time())
        self.last_error = "" if ok_cnt > 0 else "DHT announce_peer failed"
        if ok_cnt > 0:
            logger.info(
                f"[BEACON] Announced server (HTTP:{http_port}, marker='{marker}') to {ok_cnt} global Mainline DHT nodes."
            )
        return ok_cnt

    async def _announce_loop(self):
        # Small initial delay so HTTP server is already accepting probes before first announce
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
            return
        except asyncio.TimeoutError:
            pass

        while not self._stop_event.is_set():
            try:
                await self.announce_once()
            except asyncio.CancelledError:
                break
            except Exception as ex:
                self.last_error = str(ex)
                logger.debug(f"[BEACON] DHT announce error: {ex}")
            # Re-announce every 5 minutes (standard BEP-5 refresh interval)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=300.0)
                break
            except asyncio.TimeoutError:
                pass

    async def start(self):
        loop = asyncio.get_running_loop()
        self._stop_event.clear()

        # 1. Start LAN / Radmin UDP broadcast responder
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except Exception:
                pass
            sock.bind((self.bind_host, self.lan_port))
            self._lan_transport, _ = await loop.create_datagram_endpoint(
                lambda: _LanBeaconProtocol(self._build_lan_payload),
                sock=sock,
            )
            self.lan_active = True
        except Exception as ex:
            self.lan_active = False
            logger.warning(f"[BEACON] LAN UDP responder port {self.lan_port} unavailable: {ex}")

        # 2. Start ephemeral UDP socket for global Mainline DHT announcements
        try:
            self._dht_transport, _ = await loop.create_datagram_endpoint(
                lambda: _DhtUdpProtocol(self._on_dht_packet),
                local_addr=("0.0.0.0", 0),
                family=socket.AF_INET,
            )
            self._task = asyncio.create_task(self._announce_loop())
        except Exception as ex:
            self.last_error = str(ex)
            logger.warning(f"[BEACON] Global DHT socket failed: {ex}")

    async def stop(self):
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
            self._task = None
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        if self._dht_transport:
            self._dht_transport.close()
            self._dht_transport = None
        if self._lan_transport:
            self._lan_transport.close()
            self._lan_transport = None
        self.lan_active = False
