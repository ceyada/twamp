"""
Total War: Arena — Decentralized Zero-Cost Beacon Discovery Client
(`launcher/beacon_client.py`)

Pure Python stdlib (zero pip dependencies) discovery client for TWA Launcher:
  1. Global Internet P2P Discovery via BitTorrent Mainline DHT (BEP-5):
     - Queries global Mainline DHT routers for `SHA1(marker)` (`twamp-server-beacon-v1`)
     - Walks Kademlia XOR-closest nodes and collects compact peer `(ip, port)` tuples
  2. Optional Free Static Community Registry Fallback (`community_servers.json` on GitHub)
  3. Instant LAN / Radmin VPN / Hamachi UDP Broadcast Discovery (`UDP 55566`)
"""

import hashlib
import json
import os
import select
import socket
import struct
import time
import urllib.request
from typing import Any

DEFAULT_BEACON_MARKER = "twamp-server-beacon-v1"
DEFAULT_LAN_BEACON_PORT = 55566
LAN_DISCOVER_MAGIC = b"TWAMP_DISCOVER_V1"
COMMUNITY_REGISTRY_URL = "https://raw.githubusercontent.com/ceyada/twamp/main/community_servers.json"

DHT_BOOTSTRAP_NODES: tuple[tuple[str, int], ...] = (
    ("router.bittorrent.com", 6881),
    ("dht.transmissionbt.com", 6881),
    ("router.utorrent.com", 6881),
    ("dht.libtorrent.org", 25401),
    ("dht.aelitis.com", 6881),
)


def _bencode(obj: Any) -> bytes:
    if isinstance(obj, int):
        return f"i{obj}e".encode("ascii")
    if isinstance(obj, bytes):
        return f"{len(obj)}:".encode("ascii") + obj
    if isinstance(obj, str):
        b = obj.encode("utf-8")
        return f"{len(b)}:".encode("ascii") + b
    if isinstance(obj, (list, tuple)):
        return b"l" + b"".join(_bencode(x) for x in obj) + b"e"
    if isinstance(obj, dict):
        items = []
        for k, v in obj.items():
            kb = k if isinstance(k, bytes) else str(k).encode("utf-8")
            items.append((kb, v))
        items.sort(key=lambda x: x[0])
        return b"d" + b"".join(_bencode(kb) + _bencode(v) for kb, v in items) + b"e"
    raise TypeError(f"Unsupported type: {type(obj)}")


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


def _bdecode(buf: bytes) -> Any:
    val, _ = _bdecode_at(buf, 0)
    return val


def marker_to_info_hash(marker: str = DEFAULT_BEACON_MARKER) -> bytes:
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


def _parse_compact_peers(values: Any) -> list[tuple[str, int]]:
    peers: list[tuple[str, int]] = []
    if not isinstance(values, list):
        return peers
    for entry in values:
        if isinstance(entry, bytes) and len(entry) == 6:
            ip = socket.inet_ntoa(entry[:4])
            port = struct.unpack_from("!H", entry, 4)[0]
            if 1 <= port <= 65535 and not ip.startswith("0."):
                peers.append((ip, port))
    return peers


def _xor_dist(a: bytes, b: bytes) -> int:
    return int.from_bytes(a, "big") ^ int.from_bytes(b, "big")


def discover_dht_peers(
    marker: str = DEFAULT_BEACON_MARKER,
    timeout: float = 6.0,
) -> list[tuple[str, int]]:
    """
    Queries the global BitTorrent Mainline DHT for peers announcing `SHA1(marker)`.
    Performs an adaptive iterative Kademlia walk (up to 8 rounds, 12 parallel queries/round)
    so it converges to the true closest XOR nodes (~21-24 matching bits across ~20M DHT nodes).
    Returns deduplicated list of `(ip, http_port)` tuples (still verified by Launcher via HTTP).
    """
    info_hash = marker_to_info_hash(marker)
    node_id = os.urandom(20)
    deadline = time.monotonic() + max(2.0, float(timeout))

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.bind(("0.0.0.0", 0))
        candidates: dict[tuple[str, int], bytes] = {}
        for host, port in DHT_BOOTSTRAP_NODES:
            try:
                ip = socket.gethostbyname(host)
                candidates[(ip, port)] = hashlib.sha1(f"{ip}:{port}".encode()).digest()
            except Exception:
                continue

        if not candidates:
            return []

        queried: set[tuple[str, int]] = set()
        found_peers: set[tuple[str, int]] = set()
        tid_seq = 1

        for round_idx in range(8):
            if time.monotonic() >= deadline:
                break
            closest_all = sorted(candidates.items(), key=lambda item: _xor_dist(item[1], info_hash))
            if round_idx >= 5 and all(addr in queried for addr, _ in closest_all[:16]):
                break
            unqueried = [(addr, nid) for addr, nid in closest_all if addr not in queried]
            if not unqueried:
                break
            batch = unqueried[:12]
            for (ip, port), _ in batch:
                queried.add((ip, port))
                tid = struct.pack("!H", tid_seq & 0xFFFF)
                tid_seq += 1
                pkt = _bencode(
                    {
                        b"t": tid,
                        b"y": b"q",
                        b"q": b"get_peers",
                        b"a": {b"id": node_id, b"info_hash": info_hash},
                    }
                )
                try:
                    sock.sendto(pkt, (ip, port))
                except Exception:
                    pass

            round_start = time.monotonic()
            round_end = min(deadline, round_start + (0.85 if round_idx < 2 else 0.75))
            round_replies = 0
            while time.monotonic() < round_end:
                rem = max(0.03, round_end - time.monotonic())
                readable, _, _ = select.select([sock], [], [], rem)
                if not readable:
                    break
                try:
                    raw, _addr = sock.recvfrom(4096)
                    msg = _bdecode(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict) or msg.get(b"y") != b"r":
                    continue
                r = msg.get(b"r")
                if not isinstance(r, dict):
                    continue
                round_replies += 1
                for peer in _parse_compact_peers(r.get(b"values")):
                    found_peers.add(peer)
                nodes_raw = r.get(b"nodes")
                if isinstance(nodes_raw, bytes):
                    for nid, nip, nport in _parse_compact_nodes(nodes_raw):
                        if (nip, nport) not in candidates:
                            candidates[(nip, nport)] = nid
                # Early-advance once most nodes in this round replied so 8 rounds stay snappy
                if (
                    round_replies >= max(3, int(len(batch) * 0.65))
                    and (time.monotonic() - round_start) >= 0.30
                ):
                    break

        return sorted(found_peers)
    finally:
        try:
            sock.close()
        except Exception:
            pass


def fetch_community_registry(
    url: str = COMMUNITY_REGISTRY_URL,
    timeout: float = 2.5,
) -> list[tuple[str, int]]:
    """Optional zero-cost fallback seed list hosted directly in the project's GitHub repo."""
    if not url:
        return []
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "TWALauncher/3.2"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status != 200:
                return []
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        entries = data.get("servers") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        out: list[tuple[str, int]] = []
        for item in entries:
            if isinstance(item, dict) and item.get("ip"):
                ip = str(item["ip"]).strip()
                port = int(item.get("port", 8000))
                if ip and 1 <= port <= 65535:
                    out.append((ip, port))
            elif isinstance(item, str) and ":" in item:
                ip, ps = item.rsplit(":", 1)
                if ip.strip() and ps.strip().isdigit():
                    out.append((ip.strip(), int(ps.strip())))
        return out
    except Exception:
        return []


def discover_internet_candidates(
    marker: str = DEFAULT_BEACON_MARKER,
    timeout: float = 6.0,
    include_registry: bool = True,
) -> list[tuple[str, int]]:
    """Combines Global P2P Mainline DHT peers + optional GitHub community registry."""
    seen: set[tuple[str, int]] = set()
    if include_registry:
        for ip, port in fetch_community_registry():
            seen.add((ip, port))
    for ip, port in discover_dht_peers(marker=marker, timeout=timeout):
        seen.add((ip, port))
    return sorted(seen)


def discover_lan_servers(
    marker: str = DEFAULT_BEACON_MARKER,
    port: int = DEFAULT_LAN_BEACON_PORT,
    timeout: float = 1.0,
) -> list[dict[str, Any]]:
    """
    Sends UDP broadcast `TWAMP_DISCOVER_V1|<marker>` to discover Total War: Arena
    servers on the local machine, LAN, Hamachi, or Radmin VPN in < 1 second.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setblocking(False)
    found: dict[str, dict[str, Any]] = {}
    probe = f"{LAN_DISCOVER_MAGIC.decode('ascii')}|{marker}".encode("utf-8")
    try:
        sock.bind(("0.0.0.0", 0))
        targets = [("255.255.255.255", int(port)), ("127.0.0.1", int(port))]
        for tgt in targets:
            try:
                sock.sendto(probe, tgt)
            except Exception:
                pass

        end = time.monotonic() + max(0.3, float(timeout))
        while time.monotonic() < end:
            rem = max(0.05, end - time.monotonic())
            readable, _, _ = select.select([sock], [], [], rem)
            if not readable:
                break
            try:
                raw, (src_ip, _src_port) = sock.recvfrom(4096)
                info = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if not isinstance(info, dict) or info.get("magic") != "TWAMP_BEACON_V1":
                continue
            http_port = int(info.get("http_port", 8000))
            skey = f"{src_ip}:{http_port}"
            found[skey] = {
                "name": str(info.get("name") or f"LAN Server ({src_ip})"),
                "ip": src_ip,
                "port": http_port,
                "password_protected": bool(info.get("password_protected", False)),
                "online_players": int(info.get("online_players", 0)),
                "max_players": int(info.get("max_players", 200)),
                "vip_multiplier": float(info.get("vip_multiplier", 1.5)),
                "mods_count": int(info.get("mods_count", 0)),
                "motd": str(info.get("motd") or ""),
            }
        return list(found.values())
    finally:
        try:
            sock.close()
        except Exception:
            pass
