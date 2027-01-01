"""
Standalone Cross-Platform Dedicated Server Self-Check (`server/tests/test_server_selfcheck.py`)

Run on Linux, Docker, macOS, or Windows with:
    python server/tests/test_server_selfcheck.py

Verifies all core server subsystems in complete isolation (temporary SQLite DB, ephemeral ports):
  - Game Data S3 JSONs + Shop Runtime Overlay (`packages.json`, `catalogue.json`, `live.versions.json`)
  - Account Registration / Login / Profile / Hangar Progression (`/event/` VIP, Commanders, Tier 3 Units)
  - Dual XMPP + Party + Custom Lobby (`CACUGS`) + 2-Player PvP Matchmaking (`CAMM`)
  - UDP Ping + 2-Client `CAReconn01` Lockstep Battle Relay + CASA Rewards
  - Web Store (`/shop`), Web Admin Panel (`/admin`), Admin API, Promo Codes & HMAC/YooKassa Webhooks
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import struct
import sys
import tempfile
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from aiohttp import ClientSession, web
from server.app import create_app
from server.config import get_catalog_meta, load_server_config
import server.db.database as db_mod
from server.db.database import ArenaDatabase
from server.relay_server import CARECONN_MAGIC, PROTOCOL_MESSAGE_VERSION, BattleRelayServer
from server.voice_server import (
    HDR_FMT,
    OP_AUDIO,
    OP_GET_SPEAKERS,
    OP_JOIN,
    OP_JOIN_ACK,
    OP_LEAVE,
    OP_MEMBERS,
    OP_SPEAKERS,
    VOICE_MAGIC,
    VoiceRelayServer,
)
from server.xmpp_server import DualXmppServer


async def xmpp_bind(port: int, uid: str, tok: str, res: str):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(b"<?xml version='1.0'?><stream:stream to='127.0.0.1' xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams' version='1.0'>")
    await w.drain()
    await r.read(4096)
    b64 = base64.b64encode(f"\x00{uid}\x00{tok}".encode()).decode()
    w.write(f"<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' mechanism='PLAIN'>{b64}</auth>".encode())
    await w.drain()
    assert b"<success" in (await r.read(4096))
    w.write(b"<stream:stream to='127.0.0.1' xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams' version='1.0'>")
    await w.drain()
    await r.read(4096)
    w.write(f"<iq type='set' id='b1'><bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'><resource>{res}</resource></bind></iq>".encode())
    await w.drain()
    assert f"{uid}@127.0.0.1/{res}".encode() in (await r.read(4096))
    return r, w


async def relay_read_inner(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    while True:
        hdr = struct.unpack("<H", await reader.readexactly(2))[0]
        if hdr == 0:
            continue
        data = await reader.readexactly(hdr)
        mid, tlen = struct.unpack_from("<BH", data, 0)
        return mid, data[3:tlen]


async def relay_send_inner(writer: asyncio.StreamWriter, mid: int, payload: bytes = b""):
    inner = struct.pack("<BH", mid, 3 + len(payload)) + payload
    writer.write(struct.pack("<H", len(inner)) + inner)
    await writer.drain()


async def main():
    tmp = tempfile.mkdtemp(prefix="twa_selfcheck_")
    db_mod.db = ArenaDatabase(db_path=os.path.join(tmp, "selfcheck.db"))

    import server.xmpp_server as xmpp_mod
    import server.handlers.auth_handler as auth_mod
    import server.handlers.profile_handler as prof_mod
    import server.handlers.mm_party_handler as mm_mod
    import server.handlers.custom_battle_handler as cb_mod
    import server.handlers.casa_handler as casa_mod
    import server.handlers.replays_leaderboard_handler as rl_mod
    import server.handlers.monetization_handler as mon_mod

    for m in (xmpp_mod, auth_mod, prof_mod, mm_mod, cb_mod, casa_mod, rl_mod, mon_mod):
        m.db = db_mod.db

    http_port, xmpp_port, udp_port, relay_port, voice_port = 18090, 15232, 55663, 55664, 55665
    xmpp = DualXmppServer(bind_host="127.0.0.1", port=xmpp_port)
    relay = BattleRelayServer(bind_host="127.0.0.1", udp_port=udp_port, tcp_port=relay_port, tick_interval_ms=50)
    voice = VoiceRelayServer(bind_host="127.0.0.1", udp_port=voice_port)
    app = create_app(xmpp_server=xmpp, relay_server=relay, voice_server=voice)

    await xmpp.start()
    await relay.start()
    await voice.start()
    await app["matchmaker"].start()

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", http_port).start()
    base = f"http://127.0.0.1:{http_port}"

    try:
        async with ClientSession() as http:
            # 1. Health, S3 Game Data & Catalog
            async with http.get(f"{base}/healthcheck") as r:
                assert r.status == 200
            meta = get_catalog_meta()
            assert len(meta["commanders"]) == 25 and len(meta["units"]) == 317
            async with http.get(f"{base}/twa-game-data.local/packages.json") as r:
                pkgs = await r.json()
                assert len(pkgs) >= 5
            print("[OK 1/10] Game Data S3 & Shop Runtime Overlay")

            # 2. Register + Profile + VIP Purchase + Missions
            async with http.post(f"{base}/api/auth/register", json={"username": "SelfTest1", "password": "pw1"}) as r:
                p1 = await r.json()
                tok1 = p1["auth_token"]
            async with http.post(f"{base}/api/auth/register", json={"username": "SelfTest2", "password": "pw2"}) as r:
                p2 = await r.json()
                tok2 = p2["auth_token"]
            async with http.post(
                f"{base}/event/",
                json={"headers": {"user_id": "10001", "key": tok1}, "events": [{"po": "purchase_premium_account_1_day", "parent_id": 0, "po_quantity": 1}]},
            ) as r:
                ev = await r.json()
                assert ev["result"] == "ok"
                prem_id = int(meta["currencies"]["premium_one_minute"])
                assert any(e["receiving_item_id"] == prem_id and e["receiving_quantity"] == 1440 for e in ev["events"])
            async with http.post(f"{base}/v3/missions", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                ms = await r.json()
                assert len(ms["new_state"]["active"]) == 4
            print("[OK 2/10] Accounts, VIP (+1d = 1440m), Profile & Daily Missions")

            # 3. XMPP + Custom Battle + PvP Matchmaking
            n1_r, n1_w = await xmpp_bind(xmpp_port, "10001", tok1, "twa_notifications")
            n2_r, n2_w = await xmpp_bind(xmpp_port, "10002", tok2, "twa_notifications")
            async with http.post(f"{base}/v8/matchmake", json={"headers": {"key": tok1}, "game_mode": "pvp"}) as r:
                assert (await r.json())["status"] == "in_mm"
            async with http.post(f"{base}/v8/matchmake", json={"headers": {"key": tok2}, "game_mode": "pvp"}) as r:
                assert (await r.json())["status"] == "in_mm"
            async with http.post(f"{base}/force_queue", json={"headers": {"key": tok1}}) as r:
                assert (await r.json())["result"] == "ok"
            async with http.post(f"{base}/check", json={"headers": {"key": tok1}}) as r:
                chk = await r.json()
                assert chk["status"] == "battle_ready"
            print("[OK 3/10] Dual XMPP & 2-Player PvP Matchmaking")

            # 4. CAReconn01 Battle Relay Handshake + Mid-Battle TCP Drop & Seamless Reconnect Replay!
            async def _send_framed(w, mid_b: int, pay_b: bytes) -> int:
                inner = struct.pack("<BH", mid_b, 3 + len(pay_b)) + pay_b
                w.write(struct.pack("<H", len(inner)) + inner)
                await w.drain()
                return len(inner)

            rx_stream_buf = bytearray()
            rx_total = [0]

            async def _read_tracked(r) -> tuple[int, bytes]:
                while True:
                    if len(rx_stream_buf) >= 3:
                        mlen = struct.unpack_from("<H", rx_stream_buf, 1)[0]
                        if len(rx_stream_buf) >= mlen:
                            m_id = rx_stream_buf[0]
                            m_pay = bytes(rx_stream_buf[3:mlen])
                            del rx_stream_buf[:mlen]
                            return m_id, m_pay
                    hdr = struct.unpack("<H", await asyncio.wait_for(r.readexactly(2), timeout=3.0))[0]
                    if hdr == 0:
                        continue
                    chunk = await asyncio.wait_for(r.readexactly(hdr), timeout=3.0)
                    rx_total[0] += hdr
                    rx_stream_buf.extend(chunk)

            sid, sec = 54082228209999, 0xCAFEBABE12345678
            rr, rw = await asyncio.open_connection("127.0.0.1", relay.tcp_port)
            rw.write(CARECONN_MAGIC + struct.pack("<BQQIQ", 0, sid, sec, 0, 0))
            await rw.drain()
            st0, srx0, to0 = struct.unpack("<BQQ", await rr.readexactly(17))
            assert st0 == 0 and srx0 == 0 and to0 == 30000

            c_tx = 0
            mid, pay = await _read_tracked(rr)
            assert mid == 0x0D and struct.unpack("<I", pay)[0] == PROTOCOL_MESSAGE_VERSION

            # Create ad-hoc 1-player battle room, join, load & start ticking!
            join_pay = (
                struct.pack("<I", PROTOCOL_MESSAGE_VERSION)
                + b"9001".ljust(37, b"\x00")
                + struct.pack("<Q", 0x00002329AABBCCDD)
                + b"10001".ljust(37, b"\x00")
                + bytes([1])
            )
            c_tx += await _send_framed(rw, 0x00, join_pay)
            mid, pay = await _read_tracked(rr)
            assert mid == 0x00  # GAME_CONFIRM

            c_tx += await _send_framed(rw, 0x01, struct.pack("<I", 4) + b"\x01ABC")
            mid, _ = await _read_tracked(rr); assert mid == 0x02  # GAME_JOIN_PAYLOADS
            mid, _ = await _read_tracked(rr); assert mid == 0x01  # GAME_JOINING_CLOSED

            c_tx += await _send_framed(rw, 0x05, b"")  # READY_FOR_TICKING
            mid, _ = await _read_tracked(rr); assert mid == 0x08  # PLAYER_FINISHED_LOADING
            mid, _ = await _read_tracked(rr); assert mid == 0x03  # GAME_TICKING
            mid, pay = await _read_tracked(rr)
            assert mid == 0x05 and struct.unpack("<I", pay)[0] == 1  # Tick #1

            # HARD-DROP TCP mid-battle and wait 350ms while ticks #2..#4 accumulate in TX replay buffer!
            rw.close()
            await asyncio.sleep(0.35)

            # Reconnect with is_reconnect=1, same (sid, sec), and exact rx_total!
            rr2, rw2 = await asyncio.open_connection("127.0.0.1", relay.tcp_port)
            rw2.write(CARECONN_MAGIC + struct.pack("<BQQIQ", 1, sid, sec, 1, rx_total[0]))
            await rw2.drain()
            st1, srx1, to1 = struct.unpack("<BQQ", await rr2.readexactly(17))
            assert st1 == 0 and srx1 == c_tx and to1 == 30000, f"Reconnect reply mismatch: st={st1} srx={srx1} expected={c_tx}"

            # Verify missed ticks #2, #3, #4 + live #5 replay seamlessly WITHOUT duplicate 0x0D!
            replayed_ticks = []
            for _ in range(4):
                mid, pay = await _read_tracked(rr2)
                assert mid == 0x05, f"Expected TICK_END 0x05 after reconnect, got 0x{mid:02x}"
                replayed_ticks.append(struct.unpack("<I", pay)[0])
            assert replayed_ticks == [2, 3, 4, 5], f"Tick continuity broken after reconnect: {replayed_ticks}"

            # Also verify half-open reconnect (new socket arrives BEFORE old socket closes!)
            rr3, rw3 = await asyncio.open_connection("127.0.0.1", relay.tcp_port)
            rw3.write(CARECONN_MAGIC + struct.pack("<BQQIQ", 1, sid, sec, 2, rx_total[0]))
            await rw3.drain()
            st2, srx2, _ = struct.unpack("<BQQ", await rr3.readexactly(17))
            assert st2 == 0 and srx2 == c_tx
            mid, pay = await _read_tracked(rr3)
            assert mid == 0x05 and struct.unpack("<I", pay)[0] == 6, f"Half-open reconnect tick mismatch: {mid}, {pay!r}"

            rw2.close()
            rw3.close()
            n1_w.close()
            n2_w.close()
            print("[OK 4/11] TCP CAReconn01 Lockstep Battle Relay + Mid-Battle & Half-Open Reconnect Replay")

            # 5. Monetization, Admin API, Promo Codes & HMAC Webhook
            mcfg = load_server_config().get("monetization") or {}
            adm_k = mcfg["admin_api_key"]
            wh_s = mcfg["webhook_secret"]
            async with http.get(f"{base}/shop") as r:
                assert r.status == 200
            async with http.get(f"{base}/admin") as r:
                assert r.status == 200
            async with http.post(
                f"{base}/api/admin/promos",
                headers={"X-Admin-Key": adm_k},
                json={"code": "SELFCHECK", "gold": 500, "vip_days": 1, "max_uses": 5},
            ) as r:
                assert r.status == 200
            async with http.post(f"{base}/api/promo/redeem", headers={"X-Session-Token": tok1}, json={"code": "SELFCHECK"}) as r:
                assert r.status == 200 and (await r.json())["granted"]["gold"] == 500
            pl = json.dumps({"tx_id": "sc_1", "user": "SelfTest1", "product_id": "gold_1000"}).encode()
            sig = hmac.new(wh_s.encode(), pl, hashlib.sha256).hexdigest()
            async with http.post(f"{base}/api/webhooks/donate", data=pl, headers={"Content-Type": "application/json", "X-Webhook-Signature": sig}) as r:
                assert r.status == 200 and (await r.json())["granted"]["gold"] == 1000
            print("[OK 5/10] Web Store, Admin Panel, Promo Codes & HMAC Webhooks")

            # 6. XMPP vjud. Player Search + Bidirectional Friend Roster + MUC + 2-Client UDP Voice Relay!
            c1_r, c1_w = await xmpp_bind(xmpp_port, "10001", tok1, "chat")
            c2_r, c2_w = await xmpp_bind(xmpp_port, "10002", tok2, "chat")

            # 6a. vjud. player search (Add Friend search box!)
            c1_w.write(
                b"<iq type='set' id='s1' to='vjud.127.0.0.1'><query xmlns='jabber:iq:search'>"
                b"<x xmlns='jabber:x:data' type='submit'><field var='nick'><value>SelfTest2</value></field></x>"
                b"</query></iq>"
            )
            await c1_w.drain()
            s_resp = (await asyncio.wait_for(c1_r.read(8192), timeout=2.0)).decode("utf-8")
            assert "10002@127.0.0.1" in s_resp and "SelfTest2#10002" in s_resp, f"vjud search failed: {s_resp}"

            # 6b. Friend add -> bidirectional roster push + live online presence on BOTH clients!
            c1_w.write(b"<presence to='10002@127.0.0.1' type='subscribe'/>")
            await c1_w.drain()
            r1 = (await asyncio.wait_for(c1_r.read(8192), timeout=2.0)).decode("utf-8")
            r2 = (await asyncio.wait_for(c2_r.read(8192), timeout=2.0)).decode("utf-8")
            assert "subscription=\"both\"" in r1 and "10002@127.0.0.1" in r1
            assert "subscription=\"both\"" in r2 and "10001@127.0.0.1" in r2

            # 6c. 2-Client UDP Voice Relay (`OP_JOIN` -> `OP_AUDIO` forwarding -> `OP_SPEAKERS` -> `OP_LEAVE`)
            loop = asyncio.get_running_loop()
            vq1: asyncio.Queue[bytes] = asyncio.Queue()
            vq2: asyncio.Queue[bytes] = asyncio.Queue()

            class _VClient(asyncio.DatagramProtocol):
                def __init__(self, q):
                    self.q = q
                def datagram_received(self, data, addr):
                    self.q.put_nowait(data)

            vt1, _ = await loop.create_datagram_endpoint(lambda: _VClient(vq1), remote_addr=("127.0.0.1", voice.udp_port))
            vt2, _ = await loop.create_datagram_endpoint(lambda: _VClient(vq2), remote_addr=("127.0.0.1", voice.udp_port))
            room_id = 424242
            vt1.sendto(struct.pack(HDR_FMT, VOICE_MAGIC, OP_JOIN, room_id, 10001))
            vt2.sendto(struct.pack(HDR_FMT, VOICE_MAGIC, OP_JOIN, room_id, 10002))
            await asyncio.sleep(0.15)
            # Drain join acks / members
            saw_members_2 = False
            while not vq2.empty():
                p = vq2.get_nowait()
                if p[4] == OP_MEMBERS:
                    cnt = struct.unpack_from("<H", p, 9)[0]
                    if cnt == 2:
                        saw_members_2 = True
            assert saw_members_2, "Voice room did not report 2 members!"

            # Player 1 speaks -> Player 2 receives forwarded audio + OP_SPEAKERS reports uid=10001!
            audio_pkt = struct.pack(HDR_FMT, VOICE_MAGIC, OP_AUDIO, room_id, 10001) + struct.pack("<IH", 1, 85) + b"\x7f" * 320
            vt1.sendto(audio_pkt)
            rx_audio = await asyncio.wait_for(vq2.get(), timeout=2.0)
            assert rx_audio == audio_pkt, "Voice audio packet was not forwarded cleanly!"

            vt2.sendto(struct.pack(HDR_FMT, VOICE_MAGIC, OP_GET_SPEAKERS, room_id, 10002))
            sp_pkt = await asyncio.wait_for(vq2.get(), timeout=2.0)
            assert sp_pkt[4] == OP_SPEAKERS and struct.unpack_from("<H", sp_pkt, 9)[0] == 1
            assert struct.unpack_from("<Q", sp_pkt, 11)[0] == 10001

            vt1.sendto(struct.pack(HDR_FMT, VOICE_MAGIC, OP_LEAVE, room_id, 10001))
            vt2.sendto(struct.pack(HDR_FMT, VOICE_MAGIC, OP_LEAVE, room_id, 10002))
            vt1.close()
            vt2.close()
            c1_w.close()
            c2_w.close()
            print("[OK 6/10] XMPP vjud. Friend Search, Bidirectional Roster & 2-Client UDP Voice Relay")

            # 7. Hangar Progression, Squad REPLACE (10-event batch), Equipment, Commander Switch,
            #    Portraits, Unit Dyes, Consumables, Ability Reset & S3 `user-storage`/`carpg-replays`!
            # 7a. Verify full profile & find Germanicus + Pedites squad records
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                prof0 = await r.json()
                assert prof0["result"] == "ok"
                recs0 = prof0["profile"]["profile_records"]
                germ_uid = int(meta["commanders"]["rom_germanicus"]["uid"])
                ped_uid1 = int(meta["units"]["rom_pedites"]["uid1"])
                tir_uid1 = int(meta["units"]["rom_tirones"]["uid1"])
                germ_rec = next(x[2] for x in recs0 if x[0] == 0 and x[1] == germ_uid)
                ped_sqs = [x[2] for x in recs0 if x[0] == germ_rec and x[1] == ped_uid1]
                assert len(ped_sqs) == 3, f"Expected 3 Pedites in Germanicus squad, got {ped_sqs}"
                slot1_id = ped_sqs[0]
                slot1_children = [x for x in recs0 if x[0] == slot1_id]
                assert len(slot1_children) >= 7

            # 7b. Exact 10-event Squad REPLACE batch (`Pedites -> Tirones` via faction POs + unequip_ability!)
            uid2_ped = int(meta["units"]["rom_pedites"]["uid2"])
            uid2_rec = next(x[2] for x in slot1_children if x[1] == uid2_ped)
            replace_events = [
                {"parent_id": slot1_id, "po": "unequip_ability_rom_peditesunit_jab", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "unequip_ability_rom_peditesunit_light_pila_1", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "refund_cost_rom_rome_rom_pedites", "po_quantity": 100, "receiving_instance_id": uid2_rec},
                {"parent_id": slot1_id, "po": "unequip_rom_pedites_no_helmet", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "unequip_rom_pedites_no_greaves_roman", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "unequip_rom_pedites_rom_tunic_ragged", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "unequip_rom_pedites_rom_scutum_republican_worn", "po_quantity": 1},
                {"parent_id": slot1_id, "po": "unequip_rom_pedites_rom_gladius_battle_scarred", "po_quantity": 1},
                {"parent_id": germ_rec, "po": "unequip_rom_rome_rom_pedites", "po_quantity": 1, "receiving_instance_id": slot1_id},
                {"parent_id": germ_rec, "po": "equip_rom_rome_rom_tirones", "po_quantity": 1},
            ]
            async with http.post(f"{base}/event/", json={"headers": {"user_id": "10001", "key": tok1}, "events": replace_events}) as r:
                rep_res = await r.json()
                assert rep_res["result"] == "ok"
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs1 = (await r.json())["profile"]["profile_records"]
                sq_after = [x[1] for x in recs1 if x[0] == germ_rec and x[1] in (ped_uid1, tir_uid1)]
                assert sq_after.count(tir_uid1) == 1 and sq_after.count(ped_uid1) == 2, f"Squad replace failed: {sq_after}"

            # 7c. Equipment Unlock + Buy + Auto-Equip (`Worn Gladius`), Consumable Buy + Refund, Unit Dye Buy (`Argos`)
            async with http.post(
                f"{base}/event/",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "events": [
                        {"parent_id": 0, "po": "unlock_rom_gladius_worn_unit_xp_cents", "po_quantity": 1},
                        {"parent_id": 0, "po": "purchase_rom_pedites_rom_gladius_worn", "po_quantity": 1},
                        {"parent_id": 0, "po": "purchase_colour_pack_argos", "po_quantity": 1},
                        {"parent_id": 0, "po": "purchase_consumable_con_acrid_smoke_1silver_cents", "po_quantity": 2},
                        {"parent_id": 0, "po": "refund_consumable_con_acrid_smoke_1silver_cents", "po_quantity": 1},
                    ],
                },
            ) as r:
                assert (await r.json())["result"] == "ok"

            # 7d. Buy Julius Caesar + Switch Active Commander + Equip Elephant Portrait + Persist across `/profile/`
            async with http.post(
                f"{base}/event/",
                json={"headers": {"user_id": "10001", "key": tok1}, "events": [{"parent_id": 0, "po": "purchase_rom_caesar_free_xp_cents", "po_quantity": 1}]},
            ) as r:
                assert (await r.json())["result"] == "ok"
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs2 = (await r.json())["profile"]["profile_records"]
                caesar_uid = int(meta["commanders"]["rom_caesar"]["uid"])
                caesar_rec = next(x[2] for x in recs2 if x[0] == 0 and x[1] == caesar_uid)
            elephant_uid = int(meta["portraits"][5]["uid"])
            async with http.post(
                f"{base}/profile/",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "active_commander": caesar_rec,
                    "active_title": elephant_uid,
                },
            ) as r:
                p_upd = await r.json()
                pmap = {p[0]: p[3] for p in p_upd["profile"]["properties"]}
                assert pmap["active_commander"] == caesar_rec and pmap["active_title"] == elephant_uid

            # 7e. AWS S3 `user-storage` & `carpg-replays` PUT/GET/HEAD + Catalogue cosmetic & premium-unit checks
            blob = struct.pack("<II", 1, 0) + b"\x00" * 16
            async with http.put(f"{base}/user-storage/10001/blob", data=blob) as r:
                assert r.status == 200
            async with http.get(f"{base}/user-storage/10001/blob") as r:
                assert r.status == 200 and (await r.read()) == blob
            async with http.get(f"{base}/twa-game-data.local/catalogue.json") as r:
                cat_live = await r.json()
                po_map = {p["id"]: p for p in cat_live["purchase_options"]}
                po_ids = set(po_map.keys())
                assert "equip_rom_rome_rom_tirones" in po_ids and "unequip_rom_rome_rom_pedites" in po_ids
                assert "unequip_ability_rom_peditesunit_jab" in po_ids and "refund_consumable_con_acrid_smoke_1silver_cents" in po_ids
                assert "unlock_rom_pre_auxilia_palatina_unit_xp_cents" not in po_ids  # No bogus FREE on Premium Units!
                scenes_vis = [p for p in cat_live["purchase_options"] if p["id"].startswith("purchase_scene") and p.get("metadata", {}).get("display_in_shop")]
                assert len(scenes_vis) >= 12
                # Verify authentic non-placeholder Tier I-X economy prices (no NetEase 100-cent placeholders!)
                assert po_map["tier_2_rom_germanicus_cxp"]["currency_quantity"] == 80000
                assert po_map["tier_3_rom_germanicus_cxp"]["currency_quantity"] == 220000
                assert po_map["unlock_rom_milites_unit_xp_cents"]["currency_quantity"] == 40000
                assert po_map["unlock_rom_accensi_unit_xp_cents"]["currency_quantity"] == 120000
                assert po_map["unlock_rom_hastati_unit_xp_cents"]["currency_quantity"] == 350000
                assert po_map["purchase_rom_pedites_rom_gladius_worn"]["currency_quantity"] == 40000
                assert po_map["convert_unit_xp_cents_to_free_xp_cents_gold"]["currency_quantity"] == 4
            async with http.get(f"{base}/twa-game-data.local/mappings.json") as r:
                mp_live = await r.json()
                child_links = mp_live["purchase_option_children"][0]["children"]
                assert any(
                    l["parent_purchase_option"] == "convert_unit_xp_cents_to_free_xp_cents"
                    and l["purchase_option"] == "convert_unit_xp_cents_to_free_xp_cents_gold"
                    for l in child_links
                ), "Missing XP conversion parent->child PO link in mappings.json!"
            print("[OK 7/10] Squad REPLACE, Equipment, Caesar Switch, Portraits, Dyes, Consumables & Authentic Prices")

            # 8. Commander Tier I->III paired `/event/` deltas (burn_effect unlock!), Ability Upgrade & Reset,
            #    Unit Tier I->IV progression (`convert_free_xp_cents_to_unit_xp_cents`), XP Conversion (25+1->25),
            #    Background Purchase, Silver Conversion & Legacy Profile Auto-Heal!
            # 8a. Give player 1 enough Free XP & Silver & Gold to exercise full progression cleanly
            db_mod.db.grant_player_rewards(10001, silver=500000, gold=5000, free_xp=50000)

            # 8b. Commander Tier I -> II -> III with paired spend+receive `/event/` deltas (exact wire flow of `Arena.exe`!)
            cxp_id = int(meta["currencies"]["commander_xp_cents"])
            fxp_id = int(meta["currencies"]["free_xp_cents"])
            tp_uid = int(meta["commanders"]["rom_germanicus"]["tp_uid"])
            for tier_po, expected_cxp in (
                ("tier_2_rom_germanicus_cxp", 80000),
                ("tier_3_rom_germanicus_cxp", 220000),
            ):
                # Step 1: Client converts Free XP -> Commander XP (triggers `commander_exp_bar` burn_effect!)
                async with http.post(
                    f"{base}/event/",
                    json={
                        "headers": {"user_id": "10001", "key": tok1},
                        "events": [
                            {"parent_id": germ_rec, "po": "convert_free_xp_cents_to_commander_xp_cents", "po_quantity": expected_cxp // 100},
                        ],
                    },
                ) as r:
                    c_res = await r.json()
                    assert c_res["result"] == "ok"
                    # `commander_exp_bar::on_events` (`0x10e109f0`) requires currency_quantity > 0 AND receiving_item_id == cxp_id in SAME event!
                    assert any(
                        e.get("receiving_item_id") == cxp_id and e.get("currency_quantity", 0) > 0
                        for e in c_res["events"]
                    ), f"Missing paired cxp delta for {tier_po}: {c_res['events']}"
                # Step 2: Client unlocks the Commander Tier (grants tier record + base abilities + root cat-23 TP!)
                async with http.post(
                    f"{base}/event/",
                    json={
                        "headers": {"user_id": "10001", "key": tok1},
                        "events": [
                            {"parent_id": germ_rec, "po": tier_po, "po_quantity": 1},
                        ],
                    },
                ) as r:
                    assert (await r.json())["result"] == "ok"
            # Verify `cat 23` Talent Points are on ROOT (`parent_id == 0`) with 6 TP (2 from Tier II + 4 from Tier III)!
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs_tp = (await r.json())["profile"]["profile_records"]
                tp_rows = [x for x in recs_tp if x[0] == 0 and x[1] == tp_uid]
                assert len(tp_rows) == 1 and tp_rows[0][3] == 6, f"Expected 6 TP at parent_id=0, got {tp_rows}"

            # 8c. Multi-level Ability Upgrade + Full `refund_ability_*` Reset back to 6 TP!
            ab_node = meta["commander_abilities"]["rom_germanicus"][0]
            ab_key = ab_node["ability_key"]
            async with http.post(
                f"{base}/event/",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "events": [
                        {"parent_id": germ_rec, "po": f"unlock_ability_{ab_key}_2", "po_quantity": 1},
                        {"parent_id": germ_rec, "po": f"refund_ability_{ab_key}_2", "po_quantity": 1},
                    ],
                },
            ) as r:
                assert (await r.json())["result"] == "ok"
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs_tp2 = (await r.json())["profile"]["profile_records"]
                tp_after = next(x[3] for x in recs_tp2 if x[0] == 0 and x[1] == tp_uid)
                assert tp_after == 6, f"Ability refund did not restore TP to 6 (got {tp_after})"

            # 8d. Unit Tier I -> II -> III (`Pedites -> Milites -> Accensi`) & verify zero bogus root `unit_xp_cents`!
            async with http.post(
                f"{base}/event/",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "events": [
                        {"parent_id": 0, "po": "unlock_rom_milites_unit_xp_cents", "po_quantity": 1},
                        {"parent_id": 0, "po": "unlock_rom_accensi_unit_xp_cents", "po_quantity": 1},
                    ],
                },
            ) as r:
                assert (await r.json())["result"] == "ok"
            uxp_id = int(meta["currencies"]["unit_xp_cents"])
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs_u = (await r.json())["profile"]["profile_records"]
                assert not any(x[0] == 0 and x[1] == uxp_id and x[3] > 0 for x in recs_u), "Found bogus root unit_xp_cents row!"
                acc_uid1 = int(meta["units"]["rom_accensi"]["uid1"])
                assert any(x[0] == 0 and x[1] == acc_uid1 and x[3] > 0 for x in recs_u), "Tier III Accensi not unlocked!"

            # 8e. Authentic XP Conversion (`500 Unit XP + 20 Gold -> 500 Free XP`), Background & Silver Conversion!
            tir_root = next(x[2] for x in recs_u if x[0] == 0 and x[1] == tir_uid1)
            tir_uxp_rec = next(x[2] for x in recs_u if x[0] == tir_root and x[1] == uxp_id)
            gold_id = int(meta["currencies"]["gold_cents"])
            sil_id = int(meta["currencies"]["silver_cents"])
            gold_before = next(x[3] for x in recs_u if x[0] == 0 and x[1] == gold_id)
            fxp_before = next(x[3] for x in recs_u if x[0] == 0 and x[1] == fxp_id)
            async with http.post(
                f"{base}/event/",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "events": [
                        {"parent_id": 0, "po": "convert_unit_xp_cents_to_free_xp_cents", "po_quantity": 500, "currency_instance_id": tir_uxp_rec},
                        {"parent_id": 0, "po": "convert_gold_cents_to_silver_cents", "po_quantity": 10},
                        {"parent_id": 0, "po": "purchase_scenecarthage_city", "po_quantity": 1},
                    ],
                },
            ) as r:
                assert (await r.json())["result"] == "ok"
            async with http.post(f"{base}/profile/", json={"headers": {"user_id": "10001", "key": tok1}}) as r:
                recs_f = (await r.json())["profile"]["profile_records"]
                gold_after = next(x[3] for x in recs_f if x[0] == 0 and x[1] == gold_id)
                fxp_after = next(x[3] for x in recs_f if x[0] == 0 and x[1] == fxp_id)
                # -20 Gold (2000c) for 500 Unit XP -> Free XP, plus -10 Gold (1000c) for Silver = -3000 gold_cents!
                assert gold_before - gold_after == 3000, f"Expected -3000 gold_cents, got -{gold_before - gold_after}"
                assert fxp_after - fxp_before == 50000, f"Expected +50000 free_xp_cents, got +{fxp_after - fxp_before}"
            print("[OK 8/10] Tier I-V Commander Paired Deltas, Ability Reset, Tier I-III Units, XP Conversion (25:1) & Backgrounds")

            # 9. Admin Control Center v2 (`/admin2` & `/api/admin2/*`):
            #    Account Create/Edit/Level/Resources(+/-)/Commanders/Units/Ban/Unban/Delete,
            #    PFH5 Mod Builder & Inspector, Live Python Plugin Chat Commands, News, Audit & DB Backup!
            adm_h = {"X-Admin-Key": adm_k}
            for asset_p in ("/admin2", "/admin2/assets/app.css", "/admin2/assets/app.js"):
                async with http.get(f"{base}{asset_p}") as r:
                    assert r.status == 200, f"{asset_p} returned {r.status}"

            async with http.get(f"{base}/api/admin2/dashboard", headers=adm_h) as r:
                dash = await r.json()
                assert r.status == 200 and dash["status"] == "ok" and dash["plugins_total"] >= 3

            # 9a. Create account -> edit resources (+/- & exact), level 42, stats, commander tier 5, unit unlock
            async with http.post(
                f"{base}/api/admin2/players/create",
                headers=adm_h,
                json={"username": "AdminTestUser", "password": "pw_init", "display_name": "Tribune", "role": "moderator", "gold": 5000, "silver": 100000},
            ) as r:
                cr = await r.json()
                assert r.status == 200, f"create failed: {cr}"
                t_uid = cr["player"]["user_id"]
                assert cr["player"]["balances"]["gold"] == 5000 and cr["player"]["role"] == "moderator"

            async with http.post(
                f"{base}/api/admin2/players/{t_uid}/update",
                headers=adm_h,
                json={"delta_gold": -1500, "delta_silver": 50000, "player_level": 42, "clear_vip": True, "stats": {"battles": 12, "wins": 9, "mmr": 1450}},
            ) as r:
                up = await r.json()
                assert r.status == 200
                pl = up["player"]
                assert pl["balances"]["gold"] == 3500 and pl["balances"]["silver"] == 150000
                assert pl["player_level"] == 42 and not pl["balances"]["vip_active"] and pl["stats"]["mmr"] == 1450

            async with http.post(
                f"{base}/api/admin2/players/{t_uid}/commander",
                headers=adm_h,
                json={"commander_key": "rom_caesar", "action": "update", "tier": 5, "talent_points": 25},
            ) as r:
                cm = await r.json()
                assert r.status == 200
                caesar = next(c for c in cm["player"]["commanders"] if c["key"] == "rom_caesar")
                assert caesar["owned"] and caesar["tier"] == 5 and caesar["talent_points"] == 25

            async with http.post(
                f"{base}/api/admin2/players/{t_uid}/unit",
                headers=adm_h,
                json={"unit_key": "rom_hastati", "action": "grant", "unit_xp": 12345},
            ) as r:
                un = await r.json()
                assert r.status == 200
                hast = next(u for u in un["player"]["units"] if u["key"] == "rom_hastati")
                assert hast["owned"] and hast["unit_xp"] == 12345

            # 9b. Ban enforces login rejection -> Unban allows login -> Delete wipes account cleanly!
            async with http.post(
                f"{base}/api/admin2/players/{t_uid}/ban",
                headers=adm_h,
                json={"reason": "SelfCheck ban test", "duration_hours": 24},
            ) as r:
                assert r.status == 200 and (await r.json())["is_banned"]
            async with http.post(f"{base}/api/auth/login", json={"username": "AdminTestUser", "password": "pw_init"}) as r:
                assert r.status == 401 and "заблокирован" in (await r.json())["message"].lower()
            async with http.post(f"{base}/api/admin2/players/{t_uid}/unban", headers=adm_h) as r:
                assert r.status == 200 and not (await r.json())["is_banned"]
            async with http.post(f"{base}/api/auth/login", json={"username": "AdminTestUser", "password": "pw_init"}) as r:
                assert r.status == 200
            async with http.delete(f"{base}/api/admin2/players/{t_uid}", headers=adm_h) as r:
                assert r.status == 200 and (await r.json())["deleted"]
            async with http.get(f"{base}/api/admin2/players/{t_uid}", headers=adm_h) as r:
                assert r.status == 404

            # 9c. PFH5 Mod Builder + PFH5 Pack Inspector + Clean Delete
            async with http.post(
                f"{base}/api/admin2/mods/build",
                headers=adm_h,
                json={
                    "filename": "_selfcheck_tmp_mod.pack",
                    "version": "1.2",
                    "description": "Automated PFH5 test mod",
                    "files": [{"path": "script\\hello_arena.lua", "content": "-- test\nprint('hi')\n"}],
                },
            ) as r:
                bm = await r.json()
                assert r.status == 200 and bm["mod"]["files_count"] == 1
            async with http.get(f"{base}/api/admin2/mods/_selfcheck_tmp_mod.pack/inspect", headers=adm_h) as r:
                ins = await r.json()
                assert r.status == 200 and ins["pack"]["magic"] == "PFH5" and ins["pack"]["pack_type"] == "mod"
                assert ins["pack"]["files"][0]["path"] == "script\\hello_arena.lua"
            async with http.delete(f"{base}/api/admin2/mods/_selfcheck_tmp_mod.pack", headers=adm_h) as r:
                assert r.status == 200 and (await r.json())["deleted"]

            # 9d. Live Python Plugin Engine (XMPP `/ping` command + Syntax validation + Save/Delete test plugin)
            p_r, p_w = await xmpp_bind(xmpp_port, "10001", tok1, "chat_plg")
            p_w.write(b"<presence to='global@conference.127.0.0.1/SelfTest1#10001'/>")
            await p_w.drain()
            await asyncio.wait_for(p_r.read(8192), timeout=2.0)
            p_w.write(b"<message to='global@conference.127.0.0.1' type='groupchat'><body>/ping</body></message>")
            await p_w.drain()
            # Drain echo + plugin SERVER reply
            chat_buf = ""
            for _ in range(3):
                try:
                    chat_buf += (await asyncio.wait_for(p_r.read(8192), timeout=0.6)).decode("utf-8", errors="ignore")
                    if "Pong!" in chat_buf:
                        break
                except asyncio.TimeoutError:
                    break
            p_w.close()
            assert "Pong!" in chat_buf, f"Built-in chat_commands plugin did not respond to /ping: {chat_buf}"

            async with http.post(
                f"{base}/api/admin2/plugins/save",
                headers=adm_h,
                json={"name": "_selfcheck_bad", "code": "def broken(:\n pass\n", "enabled": True},
            ) as r:
                assert r.status == 400  # Syntax error rejected before saving!
            async with http.post(
                f"{base}/api/admin2/plugins/save",
                headers=adm_h,
                json={"name": "selfcheck_tmp_plg", "code": "PLUGIN_META={'name':'Tmp'}\ndef on_load(ctx): ctx.log('ok')\n", "enabled": True},
            ) as r:
                sp = await r.json()
                assert r.status == 200 and sp["plugin"]["active"]
            async with http.delete(f"{base}/api/admin2/plugins/selfcheck_tmp_plg", headers=adm_h) as r:
                assert r.status == 200 and (await r.json())["deleted"]

            # 9e. Audit Log, News & Safe SQLite Online Backup
            async with http.post(f"{base}/api/admin2/news", headers=adm_h, json={"title": "Patch 2.0", "content": "Admin v2 live!"}) as r:
                nw = await r.json()
                assert r.status == 200
                nid = nw["item"]["id"]
            async with http.get(f"{base}/news") as r:
                assert any(n["title"] == "Patch 2.0" for n in (await r.json())["news"])
            async with http.delete(f"{base}/api/admin2/news/{nid}", headers=adm_h) as r:
                assert r.status == 200
            async with http.get(f"{base}/api/admin2/audit", headers=adm_h) as r:
                assert len((await r.json())["audit"]) >= 5
            async with http.get(f"{base}/api/admin2/backup/db", headers=adm_h) as r:
                bak_bytes = await r.read()
                assert r.status == 200 and bak_bytes.startswith(b"SQLite format 3\x00")
            print("[OK 9/10] Master Control Center v2 (/admin2): Accounts, Ban/Delete, PFH5 Mods, Python Plugins & DB Backup")

            # ------------------------------------------------------------------
            # 10. Password-Protected Server Access + LAN UDP Discovery Beacon
            # ------------------------------------------------------------------
            import socket
            from server.beacon_service import BeaconService

            # 10a. Open server by default
            os.environ["TWA_SERVER_PASSWORD"] = ""
            async with http.get(f"{base}/api/server/info") as r:
                si_open = await r.json()
                assert r.status == 200 and si_open["password_protected"] is False

            # 10b. Enable server password dynamically & verify enforcement on all entry endpoints
            os.environ["TWA_SERVER_PASSWORD"] = "gladiator_secret_2026"
            try:
                async with http.get(f"{base}/api/server/info") as r:
                    si_lock = await r.json()
                    assert r.status == 200 and si_lock["password_protected"] is True
                    assert "gladiator_secret_2026" not in json.dumps(si_lock)

                async with http.post(f"{base}/api/server/verify_password", json={"server_password": "wrong"}) as r:
                    assert r.status == 403
                async with http.post(f"{base}/api/server/verify_password", headers={"X-Server-Password": "gladiator_secret_2026"}) as r:
                    assert r.status == 200 and (await r.json())["password_protected"] is True

                async with http.post(f"{base}/api/auth/register", json={"username": "LockedUser", "password": "pw123"}) as r:
                    assert r.status == 403 and (await r.json()).get("error") == "server_password_required"
                async with http.post(
                    f"{base}/api/auth/register",
                    headers={"X-Server-Password": "gladiator_secret_2026"},
                    json={"username": "LockedUser", "password": "pw123"},
                ) as r:
                    lu = await r.json()
                    assert r.status == 200 and lu["status"] == "ok"
                    lu_tok = lu["session_token"]

                async with http.post(f"{base}/api/auth/login", json={"username": "LockedUser", "password": "pw123"}) as r:
                    assert r.status == 403
                async with http.post(
                    f"{base}/api/auth/login",
                    headers={"X-Server-Password": "gladiator_secret_2026"},
                    json={"username": "LockedUser", "password": "pw123"},
                ) as r:
                    assert r.status == 200

                async with http.post(f"{base}/api/server/set_active_player", json={"token": lu_tok}) as r:
                    assert r.status == 403
                async with http.post(
                    f"{base}/api/server/set_active_player",
                    headers={"X-Server-Password": "gladiator_secret_2026"},
                    json={"token": lu_tok},
                ) as r:
                    assert r.status == 200

                # 10c. LAN UDP Discovery Beacon responder reflects live locked status
                os.environ["TWA_BEACON_ENABLED"] = "false"  # skip external DHT during offline unit self-check
                beacon = BeaconService(bind_host="127.0.0.1", http_port=http_port, lan_port=0, xmpp_server=xmpp)
                await beacon.start()
                try:
                    lan_port_actual = beacon._lan_transport.get_extra_info("sockname")[1]
                    probe_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    probe_sock.settimeout(2.0)
                    probe_sock.sendto(b"TWAMP_DISCOVER_V1|twamp-server-beacon-v1", ("127.0.0.1", lan_port_actual))
                    raw_b, _ = await asyncio.to_thread(probe_sock.recvfrom, 4096)
                    probe_sock.close()
                    b_info = json.loads(raw_b.decode("utf-8"))
                    assert b_info["magic"] == "TWAMP_BEACON_V1" and b_info["password_protected"] is True
                finally:
                    await beacon.stop()
                    os.environ.pop("TWA_BEACON_ENABLED", None)
            finally:
                os.environ.pop("TWA_SERVER_PASSWORD", None)

            print("[OK 10/11] Password-Protected Server Access (403/200 Enforcement) & LAN UDP Discovery Beacon")

            # ------------------------------------------------------------------
            # 11. Progressive IP Anti-Bruteforce (5->5m, +5->15m, +5->1h, +5->24h, reset on login)
            # ------------------------------------------------------------------
            from server.security import BAN_DURATIONS_SEC, FAILS_PER_BAN, ip_guard

            ip_guard.clear_all()
            # 11a. Live HTTP test on 127.0.0.1: 4 bad logins -> 401, 5th -> 429 (300s)
            for attempt in range(1, FAILS_PER_BAN):
                async with http.post(f"{base}/api/auth/login", json={"username": "SelfTest1", "password": f"bad_{attempt}"}) as r:
                    d_bad = await r.json()
                    assert r.status == 401 and d_bad.get("attempts_remaining") == (FAILS_PER_BAN - attempt)

            async with http.post(f"{base}/api/auth/login", json={"username": "SelfTest1", "password": "bad_5"}) as r:
                d_ban = await r.json()
                assert r.status == 429 and d_ban.get("code") == "rate_limited"
                assert d_ban.get("ban_level") == 1 and d_ban.get("retry_after") == 300
                assert r.headers.get("Retry-After") == "300"

            # 11b. While IP is banned, EVEN valid creds for a DIFFERENT username are blocked with 429!
            async with http.post(f"{base}/api/auth/login", json={"username": "SelfTest2", "password": "pw2"}) as r:
                assert r.status == 429

            # 11c. Verify Admin v2 security bans list + unban works (simulate unban via guard so admin auth itself isn't blocked on 127.0.0.1)
            ip_guard.unban_ip("127.0.0.1")
            async with http.post(f"{base}/api/auth/login", json={"username": "SelfTest2", "password": "pw2"}) as r:
                assert r.status == 200

            # 11d. Verify exact 4-tier escalation schedule on isolated synthetic IP (5m -> 15m -> 1h -> 24h -> 24h) + full reset on success
            sim_ip = "203.0.113.77"
            sim_t = 1_800_000_000.0
            for expected_level, expected_dur in enumerate((300, 900, 3600, 86400, 86400), start=1):
                for miss in range(FAILS_PER_BAN - 1):
                    st = ip_guard.record_failure(sim_ip, now=sim_t + miss)
                    assert st["blocked"] is False and st["attempts_remaining"] == (FAILS_PER_BAN - 1 - miss)
                st_ban = ip_guard.record_failure(sim_ip, now=sim_t + 4)
                assert st_ban["blocked"] is True
                assert st_ban["retry_after"] == expected_dur, f"Level {expected_level}: expected {expected_dur}, got {st_ban}"
                assert st_ban["strike_level"] == expected_level
                # During active ban, check_blocked returns True and remaining seconds
                is_blk, rem, lvl = ip_guard.check_blocked(sim_ip, now=sim_t + 10)
                assert is_blk is True and rem == (expected_dur - 6) and lvl == expected_level
                # Advance simulated clock past ban expiry
                sim_t += expected_dur + 10

            # Verify Admin v2 lists the simulated IP & unbans cleanly
            async with http.get(f"{base}/api/admin2/security/bans", headers={"X-Admin-Key": adm_k}) as r:
                sb = await r.json()
                assert r.status == 200 and any(rec["ip"] == sim_ip for rec in sb["records"])

            # Successful login resets strike level completely -> next 5 misses start back at 5 min (300s)!
            ip_guard.record_success(sim_ip)
            is_blk, _, lvl = ip_guard.check_blocked(sim_ip, now=sim_t)
            assert is_blk is False and lvl == 0
            for _ in range(FAILS_PER_BAN - 1):
                assert ip_guard.record_failure(sim_ip, now=sim_t)["blocked"] is False
            st_reset = ip_guard.record_failure(sim_ip, now=sim_t)
            assert st_reset["blocked"] is True and st_reset["retry_after"] == 300 and st_reset["strike_level"] == 1
            async with http.post(f"{base}/api/admin2/security/unban", headers={"X-Admin-Key": adm_k}, json={"ip": sim_ip}) as r:
                assert r.status == 200 and (await r.json())["removed"] is True

            print("[OK 11/12] Progressive IP Anti-Bruteforce (5m -> 15m -> 1h -> 24h, 429 Enforcement & Login Reset)")

            # ------------------------------------------------------------------
            # 12. Disk-Backed SQLite battle_results + Admin v2 Maintenance & Retention Cleanup
            # ------------------------------------------------------------------
            from server.db.database import db as live_db

            # 12a. Post battle result via CASA /event -> stored in SQLite (0 bytes in RAM) and retrievable via /battle_results/*
            async with http.post(
                f"{base}/event",
                json={
                    "headers": {"user_id": "10001", "key": tok1},
                    "battle_key": "bk_disk_test_1",
                    "events": [{"type": "results", "data": {"won": True, "duration": 420}}],
                },
            ) as r:
                assert r.status == 200
            async with http.get(
                f"{base}/battle_results/bk_disk_test_1",
                headers={"X-Auth-Token": tok1},
            ) as r:
                br_doc = await r.json()
                assert r.status == 200 and br_doc["battle_key"] == "bk_disk_test_1" and br_doc["duration"] == 420

            # Seed an old battle_result (40d ago), an old normal replay (45d ago), an old favourite replay (45d ago),
            # and 8 sessions for user 10001 to verify exact retention & favourite preservation!
            old_ts = int(time.time()) - 45 * 86400
            live_db.save_battle_result("bk_expired_old", 10001, {"battle_key": "bk_expired_old"}, created_at=old_ts)
            with live_db._connect() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO replays (battle_id, user_id, map_name, mode, commander_key, won, duration_s, is_favourite, header_json, created_at) "
                    "VALUES ('rep_old_del', 10001, 'alps', 'pve', 'rom_germanicus', 1, 100, 0, '{}', ?)",
                    (old_ts,),
                )
                conn.execute(
                    "INSERT OR REPLACE INTO replays (battle_id, user_id, map_name, mode, commander_key, won, duration_s, is_favourite, header_json, created_at) "
                    "VALUES ('rep_old_fav', 10001, 'alps', 'pve', 'rom_germanicus', 1, 100, 1, '{}', ?)",
                    (old_ts,),
                )
                for si in range(8):
                    conn.execute(
                        "INSERT OR REPLACE INTO sessions (token, user_id, refresh_token, created_at, expires_at) VALUES (?, 10001, ?, ?, ?)",
                        (f"tok_stale_{si}", f"ref_stale_{si}", old_ts + si, old_ts + 86400),
                    )

            # 12b. Admin v2 GET/POST /api/admin2/maintenance + POST /api/admin2/maintenance/run (with VACUUM)
            async with http.get(f"{base}/api/admin2/maintenance", headers={"X-Admin-Key": adm_k}) as r:
                m_get = await r.json()
                assert r.status == 200 and m_get["storage"]["counts"]["battle_results"] >= 2
            async with http.post(
                f"{base}/api/admin2/maintenance",
                headers={"X-Admin-Key": adm_k},
                json={
                    "auto_cleanup_enabled": True,
                    "cleanup_interval_minutes": 30,
                    "log_max_mb": 12,
                    "log_backup_count": 4,
                    "battle_results_retention_days": 14,
                    "replays_retention_days": 30,
                    "replays_max_per_player": 50,
                    "sessions_retention_days": 30,
                    "sessions_max_per_player": 5,
                    "audit_log_retention_days": 90,
                },
            ) as r:
                m_sav = await r.json()
                assert r.status == 200 and m_sav["maintenance"]["log_max_mb"] == 12 and m_sav["maintenance"]["cleanup_interval_minutes"] == 30
            async with http.post(
                f"{base}/api/admin2/maintenance/run",
                headers={"X-Admin-Key": adm_k},
                json={"vacuum": True},
            ) as r:
                m_run = await r.json()
                rep = m_run["report"]
                assert r.status == 200 and rep["vacuumed"] is True
                assert rep["deleted"]["battle_results"] >= 1
                assert rep["deleted"]["replays"] >= 1
                assert rep["deleted"]["sessions"] >= 8
            # Verify fresh battle result and favourite replay survived, expired ones removed!
            assert live_db.get_battle_result("bk_disk_test_1", 10001)["battle_key"] == "bk_disk_test_1"
            assert live_db.get_battle_result("bk_expired_old") is None
            with live_db._connect() as conn:
                rids = {row[0] for row in conn.execute("SELECT battle_id FROM replays WHERE user_id = 10001").fetchall()}
                assert "rep_old_fav" in rids and "rep_old_del" not in rids

            print("[OK 12/13] Disk-Backed SQLite battle_results, Log Rotation & Admin v2 Maintenance Cleanup (VACUUM)")

            # ------------------------------------------------------------------
            # 13. Unlocked 16 Battlefields × 2 Modes (32 Maps), Player Mode/Map Prefs,
            #     In-Game `queue_modes` RPC (`map`), Chat Commands (`/mode`, `/map`, `/maps`) & Mod Isolation
            # ------------------------------------------------------------------
            # 13a. `/api/server/info` exposes all 16 verified battlefields including hidden 4
            async with http.get(f"{base}/api/server/info") as r:
                info13 = await r.json()
                mkeys = {m["key"] for m in info13.get("maps", [])}
                assert r.status == 200 and len(mkeys) == 16, f"Expected 16 maps, got {len(mkeys)}"
                for hidden_k in ("oasis", "changban", "vesuvius", "mycale"):
                    assert hidden_k in mkeys, f"Hidden map {hidden_k} missing from /api/server/info!"

            # 13b. `maps.json` & Custom Battle lobby expose all 32 presets (16 Territory + 16 Classic)
            async with http.get(f"{base}/maps.json") as r:
                mj = await r.json()
                assert r.status == 200 and len(mj["maps"]) == 32, f"Expected 32 maps in maps.json, got {len(mj['maps'])}"

            # 13c. `/v2/rpc/queue_modes?unwrap` saves modes + map AND starts strictly with `{"modes"` (<=255B)
            async with http.post(
                f"{base}/v2/rpc/queue_modes?unwrap",
                headers={"Authorization": f"Bearer {tok1}"},
                json={"modes": ["annihilation"], "map": "oasis"},
            ) as r:
                raw_qm = await r.text()
                assert r.status == 200 and raw_qm.startswith('{"modes"') and len(raw_qm) < 255, f"Bad queue_modes wire: {raw_qm!r}"
                qm_doc = json.loads(raw_qm)
                assert qm_doc["modes"] == ["annihilation"] and qm_doc["map"] == "oasis"

            # 13d. Matchmaking honors chosen Classic mode + Oasis map even with AI bots (PvE)!
            mm_mgr = app["matchmaker"]
            picked_classic_oasis = mm_mgr._pick_battle_map(["annihilation"], preferred_map="oasis", has_ai_bots=True)
            assert picked_classic_oasis == "oasis", f"Expected 'oasis', got {picked_classic_oasis!r}"
            picked_terr_changban = mm_mgr._pick_battle_map(["territory"], preferred_map="changban", has_ai_bots=True)
            assert picked_terr_changban == "changban_territory", f"Expected 'changban_territory', got {picked_terr_changban!r}"

            # 13e. `/api/player/match_prefs` GET/POST + `/api/server/set_active_player` preference sync
            async with http.post(
                f"{base}/api/player/match_prefs",
                headers={"X-Session-Token": tok1},
                json={"modes": ["territory"], "map": "vesuvius"},
            ) as r:
                mp_r = await r.json()
                assert r.status == 200 and mp_r["modes"] == ["territory"] and mp_r["map"] == "vesuvius"
            async with http.post(
                f"{base}/api/server/set_active_player",
                json={"token": tok1, "preferred_modes": ["annihilation"], "preferred_map": "mycale"},
            ) as r:
                sap = await r.json()
                mp_sap = sap["match_prefs"]
                assert r.status == 200 and mp_sap["modes"] == ["annihilation"] and mp_sap["map"] == "mycale" and mp_sap["maps"] == ["mycale"] and mp_sap["mask"] == "0010"

            # 13f. In-game chat commands `/mode`, `/map`, `/maps`
            from server.plugin_manager import plugin_manager as pm13

            r_maps = " ".join(await pm13.emit_chat_message(10001, "Alpha", "global", "/maps"))
            assert r_maps and "Оазис" in r_maps and "Чанбань" in r_maps and "Везувий" in r_maps and "Микале" in r_maps
            r_map_set = " ".join(await pm13.emit_chat_message(10001, "Alpha", "global", "/map оазис"))
            assert r_map_set and "Оазис" in r_map_set
            r_mode_set = " ".join(await pm13.emit_chat_message(10001, "Alpha", "global", "/mode territory"))
            assert r_mode_set and "Территория" in r_mode_set
            p13 = live_db.get_match_prefs(10001)
            assert p13["modes"] == ["territory"] and p13["maps"] == ["oasis"] and p13["mask"] == "0002"

            # 13g. Launcher Bulletproof Mod Isolation (`data/_twa_mod_cache/` + `cleanup_inactive_server_mods`)
            launcher_root = os.path.abspath(os.path.join(BASE_DIR, "..", "TWA_Launcher"))
            if os.path.isdir(launcher_root):
                if launcher_root not in sys.path:
                    sys.path.insert(0, launcher_root)
                from launcher.process_manager import cleanup_inactive_server_mods

                import shutil as _shutil

                fake_game = tempfile.mkdtemp(prefix="twa_mod_iso_")
                try:
                    fake_data = os.path.join(fake_game, "data")
                    os.makedirs(fake_data, exist_ok=True)
                    # Simulate leftover movie-type mod from Server A + active mod for Server B + vanilla pack
                    with open(os.path.join(fake_data, "srvmod_srvA_8000_movie.pack"), "wb") as f:
                        f.write(b"PFH5\x04\x00\x00\x00")
                    with open(os.path.join(fake_data, "srvmod_srvB_8000_mod.pack"), "wb") as f:
                        f.write(b"PFH5\x03\x00\x00\x00")
                    with open(os.path.join(fake_data, "twa_loc_ru.pack"), "wb") as f:
                        f.write(b"PFH5\x03\x00\x00\x00")
                    removed_cnt = cleanup_inactive_server_mods(fake_game, ["srvmod_srvB_8000_mod.pack"])
                    assert removed_cnt == 1
                    assert not os.path.exists(os.path.join(fake_data, "srvmod_srvA_8000_movie.pack"))
                    assert os.path.exists(os.path.join(fake_data, "srvmod_srvB_8000_mod.pack"))
                    assert os.path.exists(os.path.join(fake_data, "twa_loc_ru.pack"))
                finally:
                    _shutil.rmtree(fake_game, ignore_errors=True)

            print("[OK 13/14] 16 Battlefields × 2 Modes (32 Maps), Mode/Map Prefs, Chat Commands & Mod Cache Isolation")

            # ------------------------------------------------------------------
            # 14. Multi-Map Bitmask Prefs (twa_mod.lua <=255B RPC), Multi-Map Chat Commands,
            #     and Smart Multi-Player Intersection Matchmaking!
            # ------------------------------------------------------------------
            # 14a. Bitmask RPC (`mask="0006"` => oasis + changban) fits well inside 255B & starts with `{"modes"`
            async with http.post(
                f"{base}/v2/rpc/queue_modes?unwrap",
                headers={"Authorization": f"Bearer {tok1}"},
                json={"modes": ["territory", "annihilation"], "mask": "0006"},
            ) as r:
                raw_m14 = await r.text()
                assert r.status == 200 and raw_m14.startswith('{"modes"') and len(raw_m14) < 120
                doc_m14 = json.loads(raw_m14)
                assert doc_m14["mask"] == "0006"
            assert live_db.get_match_prefs(10001)["maps"] == ["oasis", "changban"]

            # 14b. Multi-map chat commands: `/map оазис, везувий`, `/map +микале`, `/map -оазис`, `/map all`
            await pm13.emit_chat_message(10001, "Alpha", "global", "/map оазис, везувий")
            assert live_db.get_match_prefs(10001)["maps"] == ["oasis", "vesuvius"]
            await pm13.emit_chat_message(10001, "Alpha", "global", "/map +микале")
            assert live_db.get_match_prefs(10001)["maps"] == ["oasis", "vesuvius", "mycale"]
            await pm13.emit_chat_message(10001, "Alpha", "global", "/map -оазис")
            assert live_db.get_match_prefs(10001)["maps"] == ["vesuvius", "mycale"]
            await pm13.emit_chat_message(10001, "Alpha", "global", "/map all")
            assert live_db.get_match_prefs(10001)["all_maps"] is True

            # 14c. Real multi-ticket intersection matchmaking!
            from server.handlers.mm_party_handler import QueueTicket

            mm_mgr.tickets.clear()
            mm_mgr.user_ticket.clear()
            mm_mgr.ready_matches_by_user.clear()
            now_t = time.time() - 5.0
            tA = QueueTicket("t_A", "pvp", ["10001"], "", 1, ["territory", "annihilation"], now_t, preferred_maps=["oasis", "changban"])
            tB = QueueTicket("t_B", "pvp", ["10002"], "", 1, ["annihilation"], now_t, preferred_maps=["changban", "vesuvius"])
            tC = QueueTicket("t_C", "pvp", ["99999"], "", 1, ["territory"], now_t + 4.5, preferred_maps=["rubicon"])
            # Exact intersection checks:
            assert mm_mgr._intersect_ticket_variants([tA, tB], has_ai_bots=True) == ["changban"]
            assert mm_mgr._intersect_ticket_variants([tA, tC], has_ai_bots=True) == []
            # Run matchmaker: A & B must pair together onto `changban`, while incompatible C stays queued!
            for t_obj in (tA, tB, tC):
                mm_mgr.tickets[t_obj.ticket_id] = t_obj
                for u_id in t_obj.user_ids:
                    mm_mgr.user_ticket[u_id] = t_obj.ticket_id
            await mm_mgr._try_form_matches()
            assert "10001" in mm_mgr.ready_matches_by_user and "10002" in mm_mgr.ready_matches_by_user
            asgn_a = mm_mgr.ready_matches_by_user["10001"]
            asgn_b = mm_mgr.ready_matches_by_user["10002"]
            assert asgn_a.battle_id == asgn_b.battle_id and asgn_a.map_name == "changban"
            assert "99999" not in mm_mgr.ready_matches_by_user and "t_C" in mm_mgr.tickets
            mm_mgr.tickets.clear()
            mm_mgr.user_ticket.clear()

            print("[OK 14/15] Multi-Map Bitmask RPC, Multi-Map Chat Filter & Smart Multi-Player Intersection Matchmaking")

            # ------------------------------------------------------------------
            # 15. v1.7.0 GitHub Auto-Updater (Server + Launcher), Spanish Map Names
            #     & Complete 3-Language (RU/EN/ES) Parity Checks!
            # ------------------------------------------------------------------
            # 15a. `/api/server/info` exposes `server_version` + `name_es` on all 16 battlefields
            async with http.get(f"{base}/api/server/info") as r:
                info15 = await r.json()
                assert r.status == 200 and str(info15.get("server_version") or "").startswith("v1.7")
                maps15 = info15.get("maps") or []
                assert len(maps15) == 16 and all(m.get("name_es") for m in maps15), "Missing name_es in /api/server/info maps!"
            from server.maps_catalog import normalize_preferred_map as _norm_map
            assert _norm_map("Rubicón") == "rubicon" and _norm_map("Vesubio") == "vesuvius"
            assert _norm_map("Mícala") == "mycale" and _norm_map("Muro de Adriano") == "hadrians_wall"
            assert _norm_map("aleatoria") == "random"

            # 15b. `/api/admin2/updates` GET & `/api/admin2/updates/config` POST + semver + protected-file guard
            async with http.get(f"{base}/api/admin2/updates", headers=adm_h) as r:
                upd_st = await r.json()
                assert r.status == 200 and upd_st["status"] == "ok"
                assert str(upd_st.get("current_version") or "").startswith("v1.7")
            async with http.post(
                f"{base}/api/admin2/updates/config",
                headers=adm_h,
                json={"auto_check_enabled": True, "auto_install_enabled": False, "wait_for_empty_battles": True, "check_interval_minutes": 45},
            ) as r:
                upd_cfg_r = await r.json()
                assert r.status == 200 and upd_cfg_r["config"]["check_interval_minutes"] == 45
                assert upd_cfg_r["config"]["auto_check_enabled"] is True and upd_cfg_r["config"]["auto_install_enabled"] is False

            from server.updater import _is_protected_rel, is_newer_version, parse_semver
            assert parse_semver("v1.7.0") == (1, 7, 0) and is_newer_version("v1.8.0", "1.7.0") is True
            assert is_newer_version("v1.7.0", "1.7.0") is False and is_newer_version("v1.6.9", "1.7.0") is False
            for prot in ("arena.db", "server_config.json", "shop_config.json", "mods/custom.pack", "s3_storage/u1/blob", "server.log"):
                assert _is_protected_rel(prot) is True, f"Protected path NOT protected: {prot}"
            assert _is_protected_rel("server/app.py") is False

            # 15c. Spanish UI in `/shop`, `/admin`, `/admin2/assets/i18n.js`
            async with http.get(f"{base}/shop") as r:
                sh_html = await r.text()
                assert r.status == 200 and "setLang('es')" in sh_html and "DEFAULT_ES_PRODUCTS" in sh_html
            async with http.get(f"{base}/admin") as r:
                ad_html = await r.text()
                assert r.status == 200 and "setAdminLang('es')" in ad_html
            async with http.get(f"{base}/admin2/assets/i18n.js") as r:
                i18n_js = await r.text()
                assert r.status == 200 and "EXACT_ES" in i18n_js and "Автообновление сервера с GitHub" in i18n_js

            # 15d. Battle Points Config (`game_config.json`), Rotating Daily Missions, Reroll & Claim
            async with http.get(f"{base}/game_config.json") as r:
                gc_cfg = await r.json()
                bpc = (gc_cfg.get("game_client_config") or {}).get("battle_points_config", {}).get("*", {})
                assert r.status == 200 and len(bpc.get("battle_points_multipliers") or {}) == 17, f"Missing battle_points_multipliers: {list(bpc.keys())}"
                assert len(bpc.get("unit_type_reward_modifiers") or {}) == 23, "Expected 23 unit_type_reward_modifiers"
                assert len(bpc.get("stat_buff_rewards") or {}) == 14, "Expected 14 stat_buff_rewards"

            # Verify consecutive days rotate missions (no identical day-to-day set)
            day_a = live_db.get_missions_state(10001, day_override=20818)
            keys_a = {m["key"] for m in day_a["missions"]}
            day_b = live_db.get_missions_state(10001, day_override=20819)
            keys_b = {m["key"] for m in day_b["missions"]}
            assert keys_a and keys_b and keys_a.isdisjoint(keys_b), f"Daily missions did not rotate: {keys_a} vs {keys_b}"

            # Reset to today, test real reroll (swaps mission to a brand-new key & increments rerolls_used)
            today_state = live_db.get_missions_state(10001)
            orig_keys = [m["key"] for m in today_state["missions"]]
            reroll_target = orig_keys[0]
            async with http.post(
                f"{base}/v3/reroll_mission",
                json={"headers": {"user_id": "10001", "key": tok1}, "request": {"mission_key": reroll_target}},
            ) as r:
                rr = await r.json()
                new_keys = [m["key"] for m in (rr.get("missions") or [])]
                assert r.status == 200 and rr.get("result") == "ok"
                assert reroll_target not in new_keys and len(new_keys) == len(orig_keys), f"Reroll failed: {orig_keys} -> {new_keys}"
                assert rr["new_state"]["mission_data"]["rerolls_used"] == 1

            # Complete first active mission and claim (`/v3/claim_mission_reward` with nested `request.mission_key`)
            claim_key = new_keys[0]
            with live_db._connect() as conn:
                conn.execute(
                    "UPDATE daily_missions SET progress = target WHERE user_id = 10001 AND mission_key = ?",
                    (claim_key,),
                )
            live_db.award_battle_rewards(10001, won=True, commander_key="rom_germanicus", kills=40, damage=20000)
            async with http.post(
                f"{base}/v3/claim_mission_reward",
                json={"headers": {"user_id": "10001", "key": tok1}, "request": {"mission_key": claim_key}},
            ) as r:
                clm = await r.json()
                assert r.status == 200 and clm.get("result") == "ok" and len(clm.get("events") or []) >= 2
                assert not any(m["key"] == claim_key for m in (clm.get("missions") or []))

            # 15e. Launcher 3-language i18n parity (`RU == EN == ES`) & Launcher updater safety checks
            if os.path.isdir(launcher_root):
                if launcher_root not in sys.path:
                    sys.path.insert(0, launcher_root)
                from launcher.i18n import STRINGS as L_STRINGS, SUPPORTED_LANGS as L_LANGS
                from launcher.updater import (
                    APP_VERSION as L_APP_VER,
                    _build_ps_swap_script,
                    clean_relaunch_env,
                    cleanup_old_update_artifacts,
                    is_newer_version as l_is_newer,
                    parse_semver as l_semver,
                )
                from server.updater import SERVER_VERSION as S_VER

                assert set(L_LANGS) == {"ru", "en", "es"}
                ru_keys = set(L_STRINGS["ru"].keys())
                en_keys = set(L_STRINGS["en"].keys())
                es_keys = set(L_STRINGS["es"].keys())
                assert ru_keys == en_keys == es_keys, f"i18n key mismatch: ru-en={ru_keys-en_keys} ru-es={ru_keys-es_keys}"
                assert l_semver("v1.8.0") == (1, 8, 0) and l_is_newer("v1.8.0", "1.7.0") is True and l_is_newer("v1.7.0", "1.7.0") is False
                assert L_APP_VER == S_VER, f"Version mismatch: launcher={L_APP_VER} server={S_VER}"

                # Verify PyInstaller env sanitization strips _PYI_*/_MEI*/TCL_LIBRARY/TK_LIBRARY
                dirty_env = {
                    "_PYI_ARCHIVE_FILE": "C:\\tmp\\a.exe",
                    "_PYI_PARENT_PROCESS_LEVEL": "1",
                    "_MEIPASS2": "C:\\tmp\\_MEI123",
                    "TCL_LIBRARY": "C:\\tmp\\_MEI123\\tcl",
                    "TK_LIBRARY": "C:\\tmp\\_MEI123\\tk",
                    "SystemRoot": "C:\\Windows",
                }
                clean_env = clean_relaunch_env(dirty_env)
                assert "SystemRoot" in clean_env
                for bad_k in ("_PYI_ARCHIVE_FILE", "_PYI_PARENT_PROCESS_LEVEL", "_MEIPASS2", "TCL_LIBRARY", "TK_LIBRARY"):
                    assert bad_k not in clean_env, f"Failed to strip {bad_k}"

                # Verify PowerShell swap script quoting for Cyrillic + single-quote paths & artifact cleanup
                ps_txt = _build_ps_swap_script(r"D:\Игры 'тест'\TWA.exe.new", r"D:\Игры 'тест'\TWA.exe", 111, 222)
                assert "D:\\Игры ''тест''\\TWA.exe" in ps_txt and "$parentPid = 222" in ps_txt
                with tempfile.TemporaryDirectory() as td_upd:
                    fake_exe = os.path.join(td_upd, "TWA_Fake.exe")
                    for suf in (".old", ".new", ".swap.bat"):
                        with open(fake_exe + suf, "wb") as ff:
                            ff.write(b"tmp")
                    assert cleanup_old_update_artifacts(fake_exe) >= 3
                    assert not os.path.exists(fake_exe + ".new") and not os.path.exists(fake_exe + ".swap.bat")

                # Verify foreign launcher revert manifest structure & tail cleanup safety (v1.7.4)
                from launcher import game_patcher as l_gp
                f_rev = l_gp.load_foreign_reverts()
                assert f_rev and f_rev.get("format_version") == 1 and len(f_rev.get("profiles") or []) >= 1
                assert len(f_rev["profiles"][0]["entries"]) >= 90
                with tempfile.TemporaryDirectory() as td_mig:
                    os.makedirs(os.path.join(td_mig, "data"))
                    open(os.path.join(td_mig, "data", "wad.pack"), "wb").write(b"MOD_WAD")
                    open(os.path.join(td_mig, "data", "wad.pack.revival"), "wb").write(b"ORIG_WAD")
                    open(os.path.join(td_mig, "data", "ad_arma.pack"), "wb").write(b"MOD_AA")
                    open(os.path.join(td_mig, "version.dll"), "wb").write(b"PROXY")
                    assert len(l_gp.detect_foreign_launcher_tails(td_mig)) == 3
                    l_gp.cleanup_foreign_launcher_files(td_mig)
                    assert l_gp.detect_foreign_launcher_tails(td_mig) == []
                    assert open(os.path.join(td_mig, "data", "wad.pack"), "rb").read() == b"ORIG_WAD"
                    assert os.path.isfile(os.path.join(td_mig, l_gp.FOREIGN_BACKUP_DIR, "data", "ad_arma.pack"))

            print("[OK 15/15] GitHub Auto-Updater (Server + Launcher), Spanish Maps/Web Panels, i18n Parity & Foreign Migration")
            print("\nALL 15 STANDALONE SERVER SELF-CHECKS PASSED!")
    finally:
        await app["matchmaker"].stop()
        await voice.stop()
        await relay.stop()
        await xmpp.stop()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=20.0))
