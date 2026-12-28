"""
Total War: Arena — UDP Pinger (`55563`) & TCP `CAReconn01` Lockstep Battle Relay (`55564`)
(`server/relay_server.py`)

100% binary-verified against `game.dll.bak` (`0x10c57730`, `0x10c4d3d0`, `0x10c5b850`, `0x10bccb10`..`0x10bcd513`, `0x10bf3790`..`0x10bf3d2c`):
  1. UDP Ping Server (`port 55563`):
     - Echoes exact 4-byte ping payload (`u32_le` sequence number) back to sender (`0x10bd4a20`).
  2. TCP `CAReconn01` Reconnectable Stream (`port 55564`):
     - Client -> Server Handshake (`0x10c57730`, 40 bytes):
       `b"CAReconn01\x00"` (11B) + `is_reconnect: u8` + `session_id: u64_le` + `session_secret: u64_le` + `seq: u32_le` + `rx_bytes: u64_le`.
     - Server -> Client Handshake Reply (`0x10c4d3d0`, 17 bytes):
       `status: u8` (`0` = OK) + `server_rx_bytes: u64_le` (`0`) + `timeout_ms: u64_le` (`30000`).
     - Framing after handshake (`0x10c57ff0`, `0x10c5b850`):
       * `hdr: u16_le` == `0` -> 1000-byte (`0x3e8`) window ACK!
       * `hdr: u16_le` > `0` -> `hdr` bytes of inner command-relay stream payload follow.
       * Receiver sends `b"\x00\x00"` after every 1000 (`0x3e8`) payload bytes received.
  3. Inner `command_relay_client.cpp` Framing (`[msg_id: u8, total_len: u16_le, payload...]`):
     - Client -> Server (`CLIENT_MESSAGE_*`, `0x10bf3790..0x10bf3d2c`):
       * `0x00` `CLIENT_MESSAGE_JOIN_GAME` (`total_len = 105`): `version: u32_le (27)`, `game_id[37]`, `battle_key: u64_le`, `token[37]`, `num_players_expected: u8`, ...
       * `0x01` `CLIENT_MESSAGE_GAME_JOIN_PAYLOAD`: `data_len: u32_le`, `raw_data[data_len]` (byte 0 = encryption flag, echoed verbatim in `0x02`!)
       * `0x03` `CLIENT_MESSAGE_COMMAND`: `cmd_bytes...` -> broadcast as `SERVER_MESSAGE_COMMAND (0x04)`
       * `0x04` `CLIENT_MESSAGE_KEEP_ALIVE` (`total_len = 3`) -> reply `0x06` (`SERVER_MESSAGE_KEEP_ALIVE`)
       * `0x05` `CLIENT_MESSAGE_READY_FOR_TICKING` -> broadcast `0x08` (`PLAYER_FINISHED_LOADING`), then `0x03` (`GAME_TICKING`) + periodic `0x05` (`TICK_END`)!
       * `0x06` `CLIENT_MESSAGE_FORWARD_UNTICKED`: `target_mask: u32_le`, `flag: u8`, `data...` -> broadcast `0x0A` (`UNTICKED_DATA`)
       * `0x07` `CLIENT_MESSAGE_TICK_CHECKSUMS`: checksums array
     - Server -> Client (`SERVER_MESSAGE_*`, `0x10bccbc0..0x10bcd513`):
       * `0x0D` `SERVER_MESSAGE_VERSION` (`total_len = 7`): `version: u32_le` (`27` / `0x1b`)
       * `0x00` `SERVER_MESSAGE_GAME_CONFIRM` (`total_len = 7`): `local_player_id: u32_le`
       * `0x01` `SERVER_MESSAGE_GAME_JOINING_CLOSED` (`total_len = 3`)
       * `0x02` `SERVER_MESSAGE_GAME_JOIN_PAYLOADS`: `num_payloads: u32_le`, then `num_payloads * (player_id: u32_le, data_len: u32_le, raw_data)`
       * `0x03` `SERVER_MESSAGE_GAME_TICKING` (`total_len = 3`)
       * `0x04` `SERVER_MESSAGE_COMMAND`: `player_id: u8`, `cmd_bytes...`
       * `0x05` `SERVER_MESSAGE_TICK_END` (`total_len = 7`): `tick_num: u32_le`
       * `0x06` `SERVER_MESSAGE_KEEP_ALIVE` (`total_len = 3`)
       * `0x07` `SERVER_MESSAGE_PLAYER_LEAVE` (`total_len = 8`): `player_id: u32_le`, `reason: u8`
       * `0x08` `SERVER_MESSAGE_PLAYER_FINISHED_LOADING` (`total_len = 7`): `player_id: u32_le`
       * `0x0A` `SERVER_MESSAGE_UNTICKED_DATA`: `sender_player_id: u8`, `flag: u8`, `data...`
"""

import asyncio
import logging
import random
import socket
import struct
import time
from dataclasses import dataclass, field

logger = logging.getLogger("twa.relay")

CARECONN_MAGIC = b"CAReconn01\x00"  # 11 bytes verified at 0x10c5774e..0x10c57776!
CARECONN_ACK_WINDOW = 1000  # 0x3e8 bytes per 0x0000 ACK verified at 0x10c576ad & 0x10c5b8a3!
CARECONN_TIMEOUT_MS = 30000  # 30s reconnect window advertised in 17B server reply
RECONNECT_GRACE_SEC = 35.0  # Server keeps room & TX replay buffer alive slightly longer than 30s client timeout
MAX_TX_REPLAY_BUF = 1_048_576  # 1 MiB sliding server->client inner byte replay buffer (~4+ hours of battle ticks)
PROTOCOL_MESSAGE_VERSION = 27  # 0x1b verified at 0x10bf3a43 & 0x10bcd395!


class UdpPingProtocol(asyncio.DatagramProtocol):
    def connection_made(self, transport: asyncio.DatagramTransport):
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]):
        if data and self.transport:
            self.transport.sendto(data, addr)


@dataclass
class BattlePlayerSlot:
    user_id: str
    client_id: int  # 1-based relay player_id (uint8/uint32)
    secret: int
    team: int  # 0 or 1
    display_name: str
    commander_key: str
    units: list[str]
    joined: bool = False
    has_join_payload: bool = False
    finished_loading: bool = False
    dropped: bool = False
    join_payload: bytes = b""
    conn: "RelayClientConn | None" = None
    pending_commands: list[bytes] = field(default_factory=list)


@dataclass
class ActiveBattleRoom:
    battle_id: int
    battle_key: str
    mode: str  # "pvp" | "pve" | "custom"
    map_name: str
    tick_interval_ms: int = 100
    ai_seed: int = field(default_factory=lambda: random.randint(10000, 0x7FFFFFFF))
    created_at: float = field(default_factory=time.time)
    players: dict[int, BattlePlayerSlot] = field(default_factory=dict)  # client_id -> slot
    expected_humans: int = 1
    joining_closed: bool = False
    ticking_started: bool = False
    finished: bool = False
    tick_count: int = 0
    tick_task: asyncio.Task | None = None


class RelayClientConn:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        conn_id: int,
        session_id: int = 0,
        session_secret: int = 0,
    ):
        self.reader: asyncio.StreamReader | None = reader
        self.writer: asyncio.StreamWriter | None = writer
        self.conn_id = conn_id
        self.session_id = session_id
        self.session_secret = session_secret
        self.rx_bytes = 0
        self.last_ack_sent = 0
        self.tx_bytes = 0
        self.tx_buf = bytearray()
        self.tx_buf_base = 0
        self.inner_buf = bytearray()
        self.generation = 0
        self.disconnected = False
        self.permanently_closed = False
        self.grace_task: asyncio.Task | None = None
        self.room: ActiveBattleRoom | None = None
        self.slot: BattlePlayerSlot | None = None
        self._write_lock = asyncio.Lock()

    @property
    def closed(self) -> bool:
        return self.permanently_closed

    @closed.setter
    def closed(self, val: bool) -> None:
        self.permanently_closed = bool(val)

    async def send_inner_msg(self, msg_id: int, payload: bytes = b""):
        """
        Appends an inner `command_relay_client.cpp` message (`[msg_id: u8, total_len: u16_le, payload...]`)
        to the reliable CAReconn01 replay buffer and transmits it as a framed chunk if connected.
        During temporary TCP disconnects (35s grace window), messages remain queued in `tx_buf`
        and are replayed verbatim from `client_rx_bytes` upon `is_reconnect=1`!
        """
        if self.permanently_closed:
            return
        total_len = 3 + len(payload)
        inner = struct.pack("<BH", msg_id, total_len) + payload
        frame = struct.pack("<H", len(inner)) + inner
        async with self._write_lock:
            if self.permanently_closed:
                return
            self.tx_buf.extend(inner)
            self.tx_bytes += len(inner)
            if len(self.tx_buf) > MAX_TX_REPLAY_BUF:
                trim = len(self.tx_buf) - MAX_TX_REPLAY_BUF
                del self.tx_buf[:trim]
                self.tx_buf_base += trim
            if self.disconnected or self.writer is None:
                return
            try:
                self.writer.write(frame)
                await self.writer.drain()
            except Exception:
                # Socket broke transiently — detach so CAReconn01 reconnect can replay from tx_buf!
                self.disconnected = True
                self.writer = None

    async def send_ack(self):
        if self.permanently_closed or self.disconnected or self.writer is None:
            return
        # Verified at `0x10c576cf` & `0x10c5b89a`: 2 zero bytes (`0x0000`) ACK 1000 (`0x3e8`) received bytes!
        async with self._write_lock:
            if self.permanently_closed or self.disconnected or self.writer is None:
                return
            try:
                self.writer.write(b"\x00\x00")
                await self.writer.drain()
            except Exception:
                self.disconnected = True
                self.writer = None


class BattleRelayServer:
    def __init__(self, bind_host: str = "0.0.0.0", udp_port: int = 55563, tcp_port: int = 55564, tick_interval_ms: int = 100):
        self.bind_host = bind_host
        self.udp_port = udp_port
        self.tcp_port = tcp_port
        self.tick_interval_ms = tick_interval_ms
        self._udp_transport: asyncio.DatagramTransport | None = None
        self._tcp_server: asyncio.AbstractServer | None = None
        self._next_conn_id = 1
        self._next_battle_id = 1001
        self.rooms: dict[int, ActiveBattleRoom] = {}
        self.rooms_by_key: dict[str, ActiveBattleRoom] = {}
        self.rooms_by_str_id: dict[str, ActiveBattleRoom] = {}
        self.sessions: dict[tuple[int, int], RelayClientConn] = {}

    async def start(self):
        loop = asyncio.get_running_loop()
        for offset in range(20):
            try:
                self._udp_transport, _ = await loop.create_datagram_endpoint(
                    UdpPingProtocol, local_addr=(self.bind_host, self.udp_port + offset)
                )
                self.udp_port = self.udp_port + offset
                break
            except OSError:
                if offset == 19:
                    raise
        for offset in range(20):
            try:
                self._tcp_server = await asyncio.start_server(
                    self._handle_tcp_client, self.bind_host, self.tcp_port + offset
                )
                self.tcp_port = self.tcp_port + offset
                break
            except OSError:
                if offset == 19:
                    raise
        logger.info(
            f"[Relay] UDP Pinger on {self.bind_host}:{self.udp_port} | TCP CAReconn01 Relay on {self.bind_host}:{self.tcp_port}"
        )

    async def stop(self):
        for conn in list(self.sessions.values()):
            conn.permanently_closed = True
            if conn.grace_task:
                conn.grace_task.cancel()
        self.sessions.clear()
        for room in list(self.rooms.values()):
            room.finished = True
            if room.tick_task:
                room.tick_task.cancel()
        if self._tcp_server:
            self._tcp_server.close()
            await self._tcp_server.wait_closed()
        if self._udp_transport:
            self._udp_transport.close()

    def active_battles_list(self) -> list[dict]:
        out = []
        for r in self.rooms.values():
            if not r.finished:
                out.append(
                    {
                        "battle_id": r.battle_id,
                        "battle_key": r.battle_key,
                        "mode": r.mode,
                        "map_name": r.map_name,
                        "players": len(r.players),
                    }
                )
        return out

    def create_battle_room(
        self,
        mode: str,
        map_name: str,
        participants: list[dict],
        custom_game_id: str | None = None,
    ) -> ActiveBattleRoom:
        """
        Creates a new lockstep battle room on the relay and assigns unique 1-based `client_id`
        (1..N) and pure 16-char hexadecimal `battle_key` (`0x10bc8806` requires base-16 uint64!).
        """
        bid = self._next_battle_id
        self._next_battle_id += 1
        bkey = f"{bid:08x}{random.randint(0, 0xFFFFFFFF):08x}"
        room = ActiveBattleRoom(
            battle_id=bid,
            battle_key=bkey,
            mode=mode,
            map_name=map_name,
            tick_interval_ms=self.tick_interval_ms,
            expected_humans=max(1, len(participants)),
        )
        for idx, p in enumerate(participants, start=1):
            secret = random.randint(100000, 0x7FFFFFFF)
            slot = BattlePlayerSlot(
                user_id=str(p["user_id"]),
                client_id=idx,
                secret=secret,
                team=int(p.get("team", 0)),
                display_name=p.get("display_name", f"Commander{p['user_id']}"),
                commander_key=p.get("commander_key", "rom_germanicus"),
                units=list(p.get("units", ["rom_pedites", "rom_pedites", "rom_pedites"])),
            )
            room.players[idx] = slot

        self.rooms[bid] = room
        self.rooms_by_key[bkey] = room
        self.rooms_by_str_id[str(bid)] = room
        if custom_game_id:
            self.rooms_by_str_id[str(custom_game_id)] = room
        asyncio.get_running_loop().call_later(35.0, lambda: asyncio.create_task(self._check_join_timeout(room)))
        logger.info(
            f"[Relay] Created Battle #{bid} ({bkey}) map={map_name} mode={mode} humans={len(room.players)}"
        )
        return room

    def get_slot_for_user(self, battle_key_or_id: str | int, user_id: str | int) -> tuple[ActiveBattleRoom | None, BattlePlayerSlot | None]:
        uid = str(user_id)
        room = None
        if isinstance(battle_key_or_id, int) or str(battle_key_or_id).isdigit():
            room = self.rooms.get(int(battle_key_or_id))
        if not room:
            room = self.rooms_by_key.get(str(battle_key_or_id))
        if not room:
            for r in reversed(list(self.rooms.values())):
                if not r.finished:
                    for sl in r.players.values():
                        if sl.user_id == uid:
                            return r, sl
            return None, None
        for sl in room.players.values():
            if sl.user_id == uid:
                return room, sl
        return room, None

    # ------------------------------------------------------------------
    # CAReconn01 TCP Connection Handler (`0x10c57730` & `0x10c4d3d0`)
    # ------------------------------------------------------------------
    async def _handle_tcp_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        # Disable Nagle's algorithm so 100ms lockstep TICK_END packets flush immediately without coalescing
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except Exception:
                pass
        try:
            hs = await asyncio.wait_for(reader.readexactly(40), timeout=15.0)
        except Exception as e:
            logger.info(f"[Relay] Handshake read failed: {e}")
            writer.close()
            return

        if hs[:11] != CARECONN_MAGIC:
            logger.warning(f"[Relay] Invalid CAReconn01 magic: {hs[:16]!r}")
            writer.close()
            return

        is_reconnect = hs[11]
        session_id, session_secret, reconnect_seq, client_rx_bytes = struct.unpack_from("<QQIQ", hs, 12)
        sess_key = (session_id, session_secret)
        peer = writer.get_extra_info("peername")

        if is_reconnect:
            conn = self.sessions.get(sess_key)
            if (
                conn is None
                or conn.permanently_closed
                or client_rx_bytes < conn.tx_buf_base
                or client_rx_bytes > conn.tx_bytes
            ):
                logger.warning(
                    f"[Relay] TCP CAReconn01 REJECTED peer={peer} sid={session_id} seq={reconnect_seq} "
                    f"rx={client_rx_bytes} (session_found={conn is not None}, "
                    f"tx_range={f'{conn.tx_buf_base}..{conn.tx_bytes}' if conn else 'n/a'})"
                )
                try:
                    writer.write(struct.pack("<BQQ", 1, 0, 0))
                    await writer.drain()
                except Exception:
                    pass
                writer.close()
                return

            if conn.grace_task:
                conn.grace_task.cancel()
                conn.grace_task = None

            async with conn._write_lock:
                conn.generation += 1
                my_gen = conn.generation
                old_writer = conn.writer
                conn.reader = reader
                conn.writer = writer
                conn.disconnected = False
                # Sync server ACK baseline with client's reset (`0x10c4d460`: tx_acked = server_rx)
                conn.last_ack_sent = conn.rx_bytes
                if old_writer is not None and old_writer is not writer:
                    try:
                        old_writer.close()
                    except Exception:
                        pass

                # Reply 17B CAReconn01 server handshake with EXACT `conn.rx_bytes` (`0x10c4d3e8..0x10c4d42b`)!
                writer.write(struct.pack("<BQQ", 0, conn.rx_bytes, CARECONN_TIMEOUT_MS))

                # Replay ALL missed server->client inner bytes since `client_rx_bytes` in framed chunks!
                replay_off = client_rx_bytes - conn.tx_buf_base
                replay_data = bytes(conn.tx_buf[replay_off:])
                for pos in range(0, len(replay_data), 8192):
                    seg = replay_data[pos : pos + 8192]
                    writer.write(struct.pack("<H", len(seg)) + seg)
                await writer.drain()

            logger.info(
                f"[Relay] TCP CAReconn01 RESUMED peer={peer} sid={session_id} seq={reconnect_seq} "
                f"server_rx={conn.rx_bytes} client_rx={client_rx_bytes} replayed={len(replay_data)}B "
                f"room=#{conn.room.battle_id if conn.room else 0}"
            )
        else:
            assigned_id = self._next_conn_id
            self._next_conn_id += 1
            conn = RelayClientConn(
                reader,
                writer,
                assigned_id,
                session_id=session_id,
                session_secret=session_secret,
            )
            my_gen = conn.generation
            self.sessions[sess_key] = conn
            logger.info(
                f"[Relay] TCP CAReconn01 connect peer={peer} "
                f"reconn=0 sid={session_id} seq={reconnect_seq} rx={client_rx_bytes} -> conn_id={assigned_id}"
            )

            # Reply 17B CAReconn01 server handshake (`status=0`, `server_rx=0`, `timeout=30000`)
            writer.write(struct.pack("<BQQ", 0, 0, CARECONN_TIMEOUT_MS))
            await writer.drain()

            # Immediately send SERVER_MESSAGE_VERSION (`0x0D`, version = 27 / `0x1b`, `0x10bcd360`)!
            await conn.send_inner_msg(0x0D, struct.pack("<I", PROTOCOL_MESSAGE_VERSION))

        try:
            while not conn.permanently_closed and conn.generation == my_gen:
                hdr_bytes = await reader.readexactly(2)
                hdr = struct.unpack("<H", hdr_bytes)[0]
                if hdr == 0:
                    continue
                chunk = await reader.readexactly(hdr)
                if conn.generation != my_gen:
                    break
                conn.rx_bytes += hdr
                while conn.rx_bytes - conn.last_ack_sent >= CARECONN_ACK_WINDOW:
                    conn.last_ack_sent += CARECONN_ACK_WINDOW
                    await conn.send_ack()

                conn.inner_buf.extend(chunk)
                while len(conn.inner_buf) >= 3:
                    # Verified format: `[msg_id: u8, total_len: u16_le, payload...]`
                    msg_id = conn.inner_buf[0]
                    msg_len = struct.unpack_from("<H", conn.inner_buf, 1)[0]
                    if msg_len < 3:
                        logger.warning(f"[Relay] Malformed inner msg conn={conn.conn_id} id=0x{msg_id:02x} len={msg_len}")
                        del conn.inner_buf[:3]
                        continue
                    if len(conn.inner_buf) < msg_len:
                        break
                    payload = bytes(conn.inner_buf[3:msg_len])
                    del conn.inner_buf[:msg_len]
                    await self._handle_inner_message(conn, msg_id, payload)
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError, OSError, asyncio.CancelledError):
            pass
        except Exception as e:
            logger.info(f"[Relay] Conn {conn.conn_id} closed with error: {e}")
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            # Only start grace window if we were NOT superseded by a newer reconnect socket!
            if conn.generation == my_gen and not conn.permanently_closed:
                conn.disconnected = True
                if conn.writer is writer:
                    conn.writer = None
                grace_s = RECONNECT_GRACE_SEC if conn.room is not None else 10.0
                logger.info(
                    f"[Relay] Conn {conn.conn_id} (sid={conn.session_id}) TCP dropped; "
                    f"keeping session alive for {grace_s:.0f}s reconnect grace window"
                )
                conn.grace_task = asyncio.create_task(self._grace_disconnect_timeout(conn, my_gen, grace_s))

    async def _grace_disconnect_timeout(self, conn: RelayClientConn, expected_gen: int, grace_s: float):
        try:
            await asyncio.sleep(grace_s)
        except asyncio.CancelledError:
            return
        if conn.generation != expected_gen or not conn.disconnected or conn.permanently_closed:
            return
        conn.permanently_closed = True
        self.sessions.pop((conn.session_id, conn.session_secret), None)
        await self._on_client_disconnect(conn)

    async def _handle_inner_message(self, conn: RelayClientConn, msg_id: int, payload: bytes):
        # 0x04: CLIENT_MESSAGE_KEEP_ALIVE (`0x10bf3b40`) -> reply 0x06 SERVER_MESSAGE_KEEP_ALIVE (`0x10bccbc0`)
        if msg_id == 0x04:
            await conn.send_inner_msg(0x06, b"")
            return

        # 0x00: CLIENT_MESSAGE_JOIN_GAME (`0x10bf3a30`, total_len = 105, payload_len = 102):
        #   payload[0..4]   = version (u32_le == 27)
        #   payload[4..41]  = game_id ASCII null-terminated string (37 bytes)
        #   payload[41..49] = battle_key (u64_le)
        #   payload[49..86] = player info / token string (37 bytes)
        #   payload[86]     = num_players_expected (u8)
        if msg_id == 0x00 and len(payload) >= 49:
            proto_ver = struct.unpack_from("<I", payload, 0)[0]
            game_id_str = payload[4:41].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
            bkey_u64 = struct.unpack_from("<Q", payload, 41)[0]
            bkey_hex = f"{bkey_u64:016x}"
            player_tag = payload[49:86].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip() if len(payload) >= 86 else ""
            num_expected = payload[86] if len(payload) > 86 else 1
            logger.info(
                f"[Relay] RX CLIENT_MESSAGE_JOIN_GAME conn={conn.conn_id} ver={proto_ver} "
                f"game_id={game_id_str!r} bkey={bkey_hex} tag={player_tag!r} expected={num_expected}"
            )

            room = self.rooms_by_str_id.get(game_id_str) or self.rooms_by_key.get(bkey_hex)
            if not room and game_id_str.isdigit():
                room = self.rooms.get(int(game_id_str))
            if not room:
                # Create room on-the-fly for standalone or ad-hoc join
                bid = int(game_id_str) if game_id_str.isdigit() else self._next_battle_id
                if not game_id_str.isdigit():
                    self._next_battle_id += 1
                room = ActiveBattleRoom(
                    battle_id=bid,
                    battle_key=bkey_hex,
                    mode="custom",
                    map_name="alps",
                    tick_interval_ms=self.tick_interval_ms,
                    expected_humans=max(1, num_expected),
                )
                self.rooms[bid] = room
                self.rooms_by_key[bkey_hex] = room
                self.rooms_by_str_id[game_id_str] = room

            # Bind this TCP connection to its pre-allocated slot (matching user_id if present in tag, else first unjoined slot)
            slot = None
            for s in room.players.values():
                if not s.joined and player_tag and s.user_id in player_tag:
                    slot = s
                    break
            if not slot:
                for s in sorted(room.players.values(), key=lambda x: x.client_id):
                    if not s.joined and not s.dropped:
                        slot = s
                        break
            if not slot:
                new_cid = max(room.players.keys(), default=0) + 1
                slot = BattlePlayerSlot(
                    user_id=player_tag or str(new_cid),
                    client_id=new_cid,
                    secret=0,
                    team=0,
                    display_name=player_tag or f"Player{new_cid}",
                    commander_key="rom_germanicus",
                    units=["rom_pedites"] * 3,
                )
                room.players[new_cid] = slot

            slot.joined = True
            slot.conn = conn
            conn.room = room
            conn.slot = slot

            # Reply SERVER_MESSAGE_GAME_CONFIRM (`0x00`, `total_len = 7`, `local_player_id: u32_le`, `0x10bccc90`)!
            await conn.send_inner_msg(0x00, struct.pack("<I", slot.client_id))
            logger.info(f"[Relay] TX SERVER_MESSAGE_GAME_CONFIRM room=#{room.battle_id} local_player_id={slot.client_id}")
            return

        room = conn.room
        slot = conn.slot
        if not room or not slot:
            logger.info(f"[Relay] RX unbound msg_id=0x{msg_id:02x} len={len(payload)} conn={conn.conn_id}")
            return

        # 0x01: CLIENT_MESSAGE_GAME_JOIN_PAYLOAD (`0x10bf3970`):
        #   payload[0..4] = data_len (u32_le), payload[4..4+data_len] = raw_data (byte 0 = flag + encrypted join payload)
        if msg_id == 0x01 and len(payload) >= 4:
            data_len = struct.unpack_from("<I", payload, 0)[0]
            raw_data = payload[4 : 4 + data_len]
            slot.join_payload = raw_data
            slot.has_join_payload = True
            logger.info(
                f"[Relay] RX CLIENT_MESSAGE_GAME_JOIN_PAYLOAD room=#{room.battle_id} "
                f"player_id={slot.client_id} data_len={len(raw_data)} flag={raw_data[0] if raw_data else -1}"
            )

            # Once all expected human players in the room have sent their join payload -> broadcast payloads & close joining!
            if all((s.has_join_payload or s.dropped) for s in room.players.values()):
                await self._close_joining_and_send_payloads(room)
            return

        # 0x05: CLIENT_MESSAGE_READY_FOR_TICKING (`0x10bf3bf0`)
        if msg_id == 0x05:
            slot.finished_loading = True
            logger.info(f"[Relay] RX CLIENT_MESSAGE_READY_FOR_TICKING room=#{room.battle_id} player_id={slot.client_id}")
            # Broadcast SERVER_MESSAGE_PLAYER_FINISHED_LOADING (`0x08`, `player_id: u32_le`, `0x10bcd000`)
            for s in room.players.values():
                if s.conn and not s.conn.closed:
                    await s.conn.send_inner_msg(0x08, struct.pack("<I", slot.client_id))

            if all((s.finished_loading or s.dropped) for s in room.players.values() if s.joined):
                await self._start_ticking(room)
            return

        # 0x03: CLIENT_MESSAGE_COMMAND (`0x10bf3790`)
        if msg_id == 0x03:
            slot.pending_commands.append(payload)
            return

        # 0x06: CLIENT_MESSAGE_FORWARD_UNTICKED (`0x10bf38d0`):
        #   payload[0..4] = target_mask (u32_le), payload[4] = flag (u8), payload[5..] = data
        if msg_id == 0x06 and len(payload) >= 5:
            flag = payload[4]
            data = payload[5:]
            out_pay = struct.pack("<BB", slot.client_id & 0xFF, flag) + data
            for s in room.players.values():
                if s.conn and not s.conn.closed and s is not slot:
                    await s.conn.send_inner_msg(0x0A, out_pay)
            return

        # 0x07: CLIENT_MESSAGE_TICK_CHECKSUMS (`0x10bf3cc0`)
        if msg_id == 0x07:
            return

        logger.info(f"[Relay] RX unhandled msg_id=0x{msg_id:02x} len={len(payload)} room=#{room.battle_id} player={slot.client_id}")

    async def _check_join_timeout(self, room: ActiveBattleRoom):
        if room.joining_closed or room.finished:
            return
        ready_any = any(s.has_join_payload for s in room.players.values())
        if ready_any:
            for s in room.players.values():
                if not s.has_join_payload:
                    s.dropped = True
            await self._close_joining_and_send_payloads(room)
        else:
            room.finished = True
            self.rooms.pop(room.battle_id, None)
            self.rooms_by_key.pop(room.battle_key, None)
            self.rooms_by_str_id.pop(str(room.battle_id), None)

    async def _close_joining_and_send_payloads(self, room: ActiveBattleRoom):
        if room.joining_closed:
            return
        room.joining_closed = True
        joined_slots = [s for s in sorted(room.players.values(), key=lambda x: x.client_id) if s.has_join_payload]

        # SERVER_MESSAGE_GAME_JOIN_PAYLOADS (`0x02`, `0x10bccd10`):
        #   num_payloads: u32_le
        #   for each player: player_id: u32_le, data_len: u32_le, raw_data[data_len]
        buf = bytearray(struct.pack("<I", len(joined_slots)))
        for s in joined_slots:
            buf.extend(struct.pack("<II", s.client_id, len(s.join_payload)))
            buf.extend(s.join_payload)
        payload_bytes = bytes(buf)

        logger.info(
            f"[Relay] TX GAME_JOIN_PAYLOADS (0x02) + GAME_JOINING_CLOSED (0x01) room=#{room.battle_id} players={[s.client_id for s in joined_slots]}"
        )
        for s in joined_slots:
            if s.conn and not s.conn.closed:
                await s.conn.send_inner_msg(0x02, payload_bytes)
                await s.conn.send_inner_msg(0x01, b"")

    async def _start_ticking(self, room: ActiveBattleRoom):
        if room.ticking_started or room.finished:
            return
        room.ticking_started = True
        logger.info(f"[Relay] TX SERVER_MESSAGE_GAME_TICKING (0x03) room=#{room.battle_id}")
        for s in room.players.values():
            if s.conn and not s.conn.closed:
                await s.conn.send_inner_msg(0x03, b"")
        room.tick_task = asyncio.create_task(self._lockstep_tick_loop(room))

    async def _lockstep_tick_loop(self, room: ActiveBattleRoom):
        interval = max(0.02, room.tick_interval_ms / 1000.0)
        loop = asyncio.get_running_loop()
        next_tick = loop.time() + interval
        try:
            while not room.finished:
                delay = next_tick - loop.time()
                if delay > 0.0:
                    await asyncio.sleep(delay)
                next_tick += interval
                # Prevent burst catch-up if host paused momentarily
                now = loop.time()
                if next_tick < now - interval:
                    next_tick = now + interval

                active_conns = [s for s in room.players.values() if s.joined and not s.dropped and s.conn and not s.conn.closed]
                if not active_conns:
                    room.finished = True
                    break

                room.tick_count += 1
                # Broadcast all commands for this tick (`0x04`: [player_id: u8, cmd_bytes...])
                # followed by SERVER_MESSAGE_TICK_END (`0x05`: [tick_num: u32_le])!
                cmd_frames: list[bytes] = []
                for s in sorted(active_conns, key=lambda x: x.client_id):
                    if s.pending_commands:
                        for cmd in s.pending_commands:
                            cmd_frames.append(struct.pack("<B", s.client_id & 0xFF) + cmd)
                        s.pending_commands.clear()

                tick_payload = struct.pack("<I", room.tick_count)

                async def _dispatch_slot(slot: BattlePlayerSlot):
                    if not slot.conn or slot.conn.closed:
                        return
                    for cf in cmd_frames:
                        await slot.conn.send_inner_msg(0x04, cf)
                    await slot.conn.send_inner_msg(0x05, tick_payload)

                if len(active_conns) == 1:
                    await _dispatch_slot(active_conns[0])
                else:
                    await asyncio.gather(*(_dispatch_slot(s) for s in active_conns), return_exceptions=True)
        except asyncio.CancelledError:
            pass
        finally:
            room.finished = True
            self.rooms.pop(room.battle_id, None)
            self.rooms_by_key.pop(room.battle_key, None)
            self.rooms_by_str_id.pop(str(room.battle_id), None)

    async def _on_client_disconnect(self, conn: RelayClientConn):
        room = conn.room
        slot = conn.slot
        if not room or not slot or slot.dropped:
            return
        slot.dropped = True
        logger.info(f"[Relay] Player {slot.client_id} disconnected from room=#{room.battle_id}")
        for s in room.players.values():
            if s.conn and not s.conn.closed and s is not slot:
                # SERVER_MESSAGE_PLAYER_LEAVE (`0x07`, `player_id: u32_le`, `reason: u8`, `0x10bcd080`)
                await s.conn.send_inner_msg(0x07, struct.pack("<IB", slot.client_id, 0))
        if not any(s.conn and not s.conn.closed and not s.dropped for s in room.players.values()):
            room.finished = True
            if room.tick_task:
                room.tick_task.cancel()
