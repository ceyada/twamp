"""
Total War: Arena — Cross-Platform UDP Voice Chat Room Relay (`server/voice_server.py`)

Pairs with our clean NetEase-free `online_platform_netease.Release.dll` (`I_ONLINE_VOICE_SYSTEM`).
Runs inside the unified `asyncio` dedicated server on Linux, Docker, macOS, and Windows (default port `55565/UDP`).

Wire Protocol (Little-Endian, Magic = b"TWAV"):
  Fixed 17-byte header: `<4sBIQ` = `(magic, op, room_id: uint32, user_id: uint64)`

  Client -> Server:
    0x01 VOICE_JOIN         : [hdr:17]
    0x02 VOICE_LEAVE        : [hdr:17]
    0x03 VOICE_AUDIO        : [hdr:17][seq:u32][rms_vol:u16][ulaw_bytes...]
    0x04 VOICE_PING         : [hdr:17]
    0x05 VOICE_GET_MEMBERS  : [hdr:17]
    0x06 VOICE_GET_SPEAKERS : [hdr:17]

  Server -> Client:
    0x81 VOICE_JOIN_ACK     : [hdr:17]
    0x82 VOICE_MEMBER_LEFT  : [hdr:17]
    0x83 VOICE_MEMBERS      : [magic:4][0x83:1][room_id:u32][count:u16][user_id:u64 * count]
    0x84 VOICE_SPEAKERS     : [magic:4][0x84:1][room_id:u32][count:u16][(user_id:u64, vol:u32) * count]
    0x03 VOICE_AUDIO        : raw forwarded audio packet from another member in `room_id`
"""

import asyncio
import logging
import struct
import time
from dataclasses import dataclass

logger = logging.getLogger("twa.voice")

VOICE_MAGIC = b"TWAV"
HDR_FMT = "<4sBIQ"
HDR_SIZE = struct.calcsize(HDR_FMT)  # 17 bytes

OP_JOIN = 0x01
OP_LEAVE = 0x02
OP_AUDIO = 0x03
OP_PING = 0x04
OP_GET_MEMBERS = 0x05
OP_GET_SPEAKERS = 0x06

OP_JOIN_ACK = 0x81
OP_MEMBER_LEFT = 0x82
OP_MEMBERS = 0x83
OP_SPEAKERS = 0x84

PEER_TIMEOUT_SEC = 12.0
SPEAKING_HOLD_SEC = 0.40


@dataclass
class VoicePeer:
    user_id: int
    addr: tuple[str, int]
    last_seen: float
    speaking_until: float = 0.0
    last_vol: int = 0


class _VoiceUdpProtocol(asyncio.DatagramProtocol):
    def __init__(self, relay: "VoiceRelayServer"):
        self.relay = relay
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport):
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]):
        if self.transport is not None:
            self.relay.handle_packet(self.transport, data, addr)

    def error_received(self, exc: Exception):
        pass


class VoiceRelayServer:
    def __init__(self, bind_host: str = "0.0.0.0", udp_port: int = 55565):
        self.bind_host = bind_host
        self.udp_port = udp_port
        self._transport: asyncio.DatagramTransport | None = None
        self._reaper_task: asyncio.Task | None = None
        # room_id (uint32) -> {user_id (uint64): VoicePeer}
        self.rooms: dict[int, dict[int, VoicePeer]] = {}

    async def start(self):
        loop = asyncio.get_running_loop()
        proto = _VoiceUdpProtocol(self)
        try:
            self._transport, _ = await loop.create_datagram_endpoint(
                lambda: proto, local_addr=(self.bind_host, self.udp_port)
            )
        except OSError:
            self._transport, _ = await loop.create_datagram_endpoint(
                lambda: proto, local_addr=(self.bind_host, 0)
            )
            self.udp_port = self._transport.get_extra_info("sockname")[1]

        self._reaper_task = asyncio.create_task(self._reaper_loop())
        logger.info(f"[VOICE] UDP Voice Chat Relay listening on {self.bind_host}:{self.udp_port}/UDP")

    async def stop(self):
        if self._reaper_task:
            self._reaper_task.cancel()
            try:
                await self._reaper_task
            except asyncio.CancelledError:
                pass
            self._reaper_task = None
        if self._transport:
            self._transport.close()
            self._transport = None
        self.rooms.clear()

    def stats(self) -> dict[str, int]:
        active_peers = sum(len(m) for m in self.rooms.values())
        return {"rooms": len(self.rooms), "peers": active_peers, "udp_port": self.udp_port}

    def _build_members_pkt(self, room_id: int) -> bytes:
        peers = self.rooms.get(room_id, {})
        uids = list(peers.keys())[:32]
        buf = bytearray(struct.pack("<4sBIH", VOICE_MAGIC, OP_MEMBERS, room_id, len(uids)))
        for uid in uids:
            buf += struct.pack("<Q", uid)
        return bytes(buf)

    def _build_speakers_pkt(self, room_id: int, now: float) -> bytes:
        peers = self.rooms.get(room_id, {})
        active = [(p.user_id, p.last_vol) for p in peers.values() if p.speaking_until > now][:32]
        buf = bytearray(struct.pack("<4sBIH", VOICE_MAGIC, OP_SPEAKERS, room_id, len(active)))
        for uid, vol in active:
            buf += struct.pack("<QI", uid, vol)
        return bytes(buf)

    def _send(self, transport: asyncio.DatagramTransport, pkt: bytes, addr: tuple[str, int]):
        try:
            transport.sendto(pkt, addr)
        except Exception:
            pass

    def handle_packet(self, transport: asyncio.DatagramTransport, data: bytes, addr: tuple[str, int]):
        if len(data) < HDR_SIZE or data[:4] != VOICE_MAGIC:
            return
        _, op, room_id, user_id = struct.unpack_from(HDR_FMT, data, 0)
        if user_id == 0:
            return
        now = time.monotonic()

        if op == OP_JOIN:
            room = self.rooms.setdefault(room_id, {})
            is_new = user_id not in room
            room[user_id] = VoicePeer(user_id=user_id, addr=addr, last_seen=now)
            self._send(transport, struct.pack(HDR_FMT, VOICE_MAGIC, OP_JOIN_ACK, room_id, user_id), addr)
            members_pkt = self._build_members_pkt(room_id)
            for peer in list(room.values()):
                self._send(transport, members_pkt, peer.addr)
            if is_new:
                logger.info(f"[VOICE] uid={user_id} joined room={room_id} (members={len(room)})")

        elif op == OP_LEAVE:
            room = self.rooms.get(room_id)
            if room and user_id in room:
                del room[user_id]
                left_pkt = struct.pack(HDR_FMT, VOICE_MAGIC, OP_MEMBER_LEFT, room_id, user_id)
                members_pkt = self._build_members_pkt(room_id)
                for peer in list(room.values()):
                    self._send(transport, left_pkt, peer.addr)
                    self._send(transport, members_pkt, peer.addr)
                if not room:
                    self.rooms.pop(room_id, None)
                logger.info(f"[VOICE] uid={user_id} left room={room_id}")

        elif op == OP_AUDIO:
            room = self.rooms.setdefault(room_id, {})
            peer = room.get(user_id)
            if peer is None:
                peer = VoicePeer(user_id=user_id, addr=addr, last_seen=now)
                room[user_id] = peer
            else:
                peer.addr = addr
                peer.last_seen = now

            if len(data) >= HDR_SIZE + 6:
                _, rms_vol = struct.unpack_from("<IH", data, HDR_SIZE)
                if rms_vol > 0:
                    peer.speaking_until = now + SPEAKING_HOLD_SEC
                    peer.last_vol = int(rms_vol)

            # Forward immediately to all other members in the same voice channel
            for other_uid, other in list(room.items()):
                if other_uid != user_id:
                    self._send(transport, data, other.addr)

        elif op == OP_PING:
            room = self.rooms.get(room_id)
            if room and user_id in room:
                room[user_id].addr = addr
                room[user_id].last_seen = now
                self._send(transport, self._build_members_pkt(room_id), addr)
                self._send(transport, self._build_speakers_pkt(room_id, now), addr)

        elif op == OP_GET_MEMBERS:
            self._send(transport, self._build_members_pkt(room_id), addr)

        elif op == OP_GET_SPEAKERS:
            self._send(transport, self._build_speakers_pkt(room_id, now), addr)

    async def _reaper_loop(self):
        while True:
            await asyncio.sleep(3.0)
            if not self._transport:
                continue
            now = time.monotonic()
            for room_id in list(self.rooms.keys()):
                room = self.rooms.get(room_id)
                if not room:
                    continue
                expired = [uid for uid, p in room.items() if now - p.last_seen > PEER_TIMEOUT_SEC]
                if not expired:
                    continue
                for uid in expired:
                    room.pop(uid, None)
                members_pkt = self._build_members_pkt(room_id)
                for peer in list(room.values()):
                    for uid in expired:
                        self._send(
                            self._transport,
                            struct.pack(HDR_FMT, VOICE_MAGIC, OP_MEMBER_LEFT, room_id, uid),
                            peer.addr,
                        )
                    self._send(self._transport, members_pkt, peer.addr)
                if not room:
                    self.rooms.pop(room_id, None)
