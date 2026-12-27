"""
Total War: Arena — Dual XMPP Server on Port 5222 (`server/xmpp_server.py`)

Handles BOTH simultaneous XMPP connections opened by `game.dll` over plain TCP
when `stack` starts with `"local"` (`0x10c23d0c` & `0x10c23e65`):
  1. Notifications XMPP (`resource = "twa_notifications"`, custom `xmlns="http://arenatw.co.uk/xmpp"`,
     supports all 27 Arena notification extensions: `mm_*`, `cg_*`, `profile_update`, `season_update`, etc.)
  2. Social / Chat XMPP (`resource` = general/chat client, `urn:xmpp:blocking`, `vcard-temp`,
     `jabber:iq:roster` friends & presence, MUC rooms `conference.<domain>` for global, party & lobby chat,
     and direct player whispers).
"""

import asyncio
import base64
import html
import logging
import re
import time
import uuid
from xml.sax.saxutils import escape as xml_escape

from server.db.database import db

logger = logging.getLogger("twa.xmpp")

ARENA_XMPP_NS = "http://arenatw.co.uk/xmpp"


class XmppSession:
    def __init__(self, server: "DualXmppServer", reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.server = server
        self.reader = reader
        self.writer = writer
        self.peer = writer.get_extra_info("peername")
        self.domain = "127.0.0.1"
        self.user_id = "10001"
        self.display_name = "Commander"
        self.resource = f"res_{uuid.uuid4().hex[:6]}"
        self.authenticated = False
        self.bound = False
        self.closed = False
        self.joined_rooms: set[str] = set()
        self.presence_inner: str = ""

    @property
    def bare_jid(self) -> str:
        return f"{self.user_id}@{self.domain}"

    @property
    def full_jid(self) -> str:
        return f"{self.user_id}@{self.domain}/{self.resource}"

    @property
    def is_notifications(self) -> bool:
        return "notification" in self.resource.lower()

    async def send_raw(self, data: str):
        if self.closed:
            return
        try:
            self.writer.write(data.encode("utf-8"))
            await self.writer.drain()
        except Exception:
            self.closed = True


class DualXmppServer:
    def __init__(self, bind_host: str = "0.0.0.0", port: int = 5222):
        self.bind_host = bind_host
        self.port = port
        self._server: asyncio.AbstractServer | None = None
        # user_id (str) -> list[XmppSession]
        self.sessions_by_uid: dict[str, list[XmppSession]] = {}
        # room_bare_jid -> dict[nick, XmppSession]
        self.muc_rooms: dict[str, dict[str, XmppSession]] = {}
        # room_bare_jid -> list[(sender_nick, body_xml, utc_iso)] (recent MUC history replay)
        self.muc_history: dict[str, list[tuple[str, str, str]]] = {}

    async def start(self):
        self._server = await asyncio.start_server(self._handle_client, self.bind_host, self.port)
        logger.info(f"[XMPP] Dual Notifications + Chat XMPP listening on {self.bind_host}:{self.port}")

    async def stop(self):
        for sess_list in list(self.sessions_by_uid.values()):
            for s in sess_list:
                s.closed = True
                try:
                    s.writer.close()
                except Exception:
                    pass
        if self._server:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=1.0)
            except Exception:
                pass
            self._server = None

    def online_user_ids(self) -> set[str]:
        return {uid for uid, sess_list in self.sessions_by_uid.items() if any(not s.closed for s in sess_list)}

    def is_user_online(self, user_id: str | int) -> bool:
        uid = str(user_id)
        return any(not s.closed for s in self.sessions_by_uid.get(uid, []))

    async def kick_user(self, user_id: str | int, reason: str = "Отключён администратором") -> int:
        """Immediately closes all live XMPP sessions for `user_id` and broadcasts offline presence."""
        uid = str(user_id)
        sessions = list(self.sessions_by_uid.get(uid, []))
        kicked = 0
        for s in sessions:
            if not s.closed:
                try:
                    await s.send_raw(
                        f'<stream:error><conflict xmlns="urn:ietf:params:xml:ns:xmpp-streams"/>'
                        f'<text xmlns="urn:ietf:params:xml:ns:xmpp-streams">{xml_escape(reason)}</text>'
                        f"</stream:error></stream:stream>"
                    )
                except Exception:
                    pass
                s.closed = True
                try:
                    s.writer.close()
                except Exception:
                    pass
                kicked += 1
            for rjid in list(s.joined_rooms):
                occ = self.muc_rooms.get(rjid, {})
                for n, osess in list(occ.items()):
                    if osess is s:
                        occ.pop(n, None)
            s.joined_rooms.clear()
        self.sessions_by_uid.pop(uid, None)
        return kicked

    async def broadcast_system_message(self, text: str, sender_nick: str = "SERVER") -> int:
        """Broadcasts a system announcement to all active MUC rooms and online chat sessions."""
        body_xml = xml_escape(str(text))
        delivered = 0
        # 1. Send to all MUC rooms (Global / Party / Lobby chats)
        for room_jid, occupants in list(self.muc_rooms.items()):
            hist = self.muc_history.setdefault(room_jid, [])
            hist.append((sender_nick, body_xml, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
            if len(hist) > 25:
                del hist[:-25]
            for _, osess in list(occupants.items()):
                if not osess.closed:
                    await osess.send_raw(
                        f'<message from="{xml_escape(room_jid)}/{xml_escape(sender_nick)}" '
                        f'to="{xml_escape(osess.full_jid)}" type="groupchat">'
                        f"<body>{body_xml}</body></message>"
                    )
                    delivered += 1
        # 2. Also whisper to online players who haven't joined any MUC room yet
        room_sessions = {s for occ in self.muc_rooms.values() for s in occ.values()}
        for uid, s_list in list(self.sessions_by_uid.items()):
            targets = [s for s in s_list if not s.closed and s.bound and not s.is_notifications and s not in room_sessions]
            for ts in targets[:1]:
                await ts.send_raw(
                    f'<message from="{xml_escape(sender_nick.lower())}@{ts.domain}" '
                    f'to="{xml_escape(ts.full_jid)}" type="chat">'
                    f"<body>[{xml_escape(sender_nick)}] {body_xml}</body></message>"
                )
                delivered += 1
        return delivered

    async def push_arena_notification(
        self,
        user_id: str | int,
        tag_name: str,
        sender: str = "camm.xmpp.twa",
        children: dict[str, object] | None = None,
        attrs: dict[str, str] | None = None,
        inner_xml: str = "",
    ) -> bool:
        """
        Pushes a verified Arena XMPP notification stanza to the user's `twa_notifications` session.
        Verified against `mp_xmpp_notifications_callbacks.cpp` (`0x10c29b00..0x10c2a5a0`) & `0x10b68c30..0x10b6c000`:
          - `from` MUST match the exact service JID (`camm.xmpp.twa`, `cacugs.xmpp.twa`, `casag.xmpp.twa`,
            `causer.xmpp.twa`, `carpg.xmpp.twa`, `casa.xmpp.twa`, `caprofile.xmpp.twa`) or `game.dll` drops it!
          - All fields inside `<tag xmlns="http://arenatw.co.uk/xmpp">` are XML CHILD ELEMENTS (`<k>v</k>`)
            read via `gloox::Tag::findChild` (`0x10c664f0`) -> `Tag::cdata` (`0x10c65290`).
        """
        uid = str(user_id)
        sessions = [s for s in self.sessions_by_uid.get(uid, []) if not s.closed and s.bound]
        if not sessions:
            logger.debug(f"[XMPP] Drop {tag_name} -> uid={uid} (no bound session)")
            return False

        attr_str = "".join(f' {k}="{xml_escape(str(v))}"' for k, v in (attrs or {}).items())
        child_parts = []
        if children:
            for k, v in children.items():
                if v is None:
                    continue
                child_parts.append(f"<{k}>{xml_escape(str(v))}</{k}>")
        if inner_xml:
            child_parts.append(inner_xml)
        body_xml = "".join(child_parts)

        if body_xml:
            payload = f'<{tag_name} xmlns="{ARENA_XMPP_NS}"{attr_str}>{body_xml}</{tag_name}>'
        else:
            payload = f'<{tag_name} xmlns="{ARENA_XMPP_NS}"{attr_str}/>'

        targets = [s for s in sessions if s.is_notifications] or sessions
        for s in targets:
            stanza = (
                f'<message id="{uuid.uuid4().hex[:8]}" from="{xml_escape(sender)}" to="{xml_escape(s.full_jid)}" type="headline">'
                f"{payload}</message>"
            )
            await s.send_raw(stanza)
        logger.info(f"[XMPP PUSH] from={sender} to={uid} tag={tag_name} children={children}")
        return True

    async def broadcast_arena_notification(
        self,
        user_ids: list[str | int],
        tag_name: str,
        sender: str = "camm.xmpp.twa",
        children: dict[str, object] | None = None,
        attrs: dict[str, str] | None = None,
        inner_xml: str = "",
    ):
        for uid in user_ids:
            await self.push_arena_notification(
                uid, tag_name, sender=sender, children=children, attrs=attrs, inner_xml=inner_xml
            )

    async def push_subject_notification(
        self,
        user_id: str | int,
        sender: str,
        subject: str,
        body: str = "",
    ) -> bool:
        """
        Pushes a `<subject>...</subject><body>...</body>` notification stanza used by
        `caprofile.xmpp.twa` (`profile_updated`) and `casa.xmpp.twa` (`battle_results_saved`).
        """
        uid = str(user_id)
        sessions = [s for s in self.sessions_by_uid.get(uid, []) if not s.closed and s.bound]
        if not sessions:
            return False
        targets = [s for s in sessions if s.is_notifications] or sessions
        for s in targets:
            stanza = (
                f'<message id="{uuid.uuid4().hex[:8]}" from="{xml_escape(sender)}" to="{xml_escape(s.full_jid)}" type="headline">'
                f"<subject>{xml_escape(subject)}</subject>"
                f"<body>{xml_escape(body)}</body>"
                f"</message>"
            )
            await s.send_raw(stanza)
        logger.info(f"[XMPP PUSH] from={sender} to={uid} subject={subject}")
        return True

    # ------------------------------------------------------------------
    # Client Stream Lifecycle
    # ------------------------------------------------------------------
    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        sess = XmppSession(self, reader, writer)
        buf = ""
        try:
            while not sess.closed:
                chunk = await reader.read(8192)
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="ignore")
                buf = await self._process_buffer(sess, buf)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug(f"[XMPP] Session error ({sess.peer}): {e}")
        finally:
            await self._cleanup_session(sess)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _cleanup_session(self, sess: XmppSession):
        sess.closed = True
        lst = self.sessions_by_uid.get(sess.user_id, [])
        if sess in lst:
            lst.remove(sess)
        if not lst and sess.user_id in self.sessions_by_uid:
            del self.sessions_by_uid[sess.user_id]
            await self._broadcast_friend_presence(sess, unavailable=True)

        # Leave MUC rooms
        for room_jid in list(sess.joined_rooms):
            occupants = self.muc_rooms.get(room_jid, {})
            for nick, occ in list(occupants.items()):
                if occ is sess:
                    del occupants[nick]
                    for other_nick, other_sess in list(occupants.items()):
                        await other_sess.send_raw(
                            f'<presence from="{room_jid}/{xml_escape(nick)}" to="{other_sess.full_jid}" type="unavailable">'
                            f'<x xmlns="http://jabber.org/protocol/muc#user"><item affiliation="member" role="none"/></x>'
                            f"</presence>"
                        )

    async def _process_buffer(self, sess: XmppSession, buf: str) -> str:
        # Strip XML prologs
        buf = re.sub(r"<\?xml[^>]*\?>", "", buf)

        while buf:
            buf_lstrip = buf.lstrip()
            if not buf_lstrip:
                return ""
            buf = buf_lstrip

            # 1. Stream open `<stream:stream ...>`
            m_open = re.match(r"^<stream:stream\b[^>]*>", buf, re.IGNORECASE)
            if m_open:
                header = m_open.group(0)
                buf = buf[m_open.end() :]
                m_to = re.search(r'\bto=["\']([^"\']+)["\']', header)
                if m_to:
                    sess.domain = m_to.group(1).split(":")[0]
                sid = uuid.uuid4().hex[:12]
                if not sess.authenticated:
                    features = (
                        "<stream:features>"
                        '<mechanisms xmlns="urn:ietf:params:xml:ns:xmpp-sasl">'
                        "<mechanism>PLAIN</mechanism>"
                        "<mechanism>ANONYMOUS</mechanism>"
                        "</mechanisms>"
                        '<auth xmlns="http://jabber.org/features/iq-auth"/>'
                        "</stream:features>"
                    )
                else:
                    features = (
                        "<stream:features>"
                        '<bind xmlns="urn:ietf:params:xml:ns:xmpp-bind"/>'
                        '<session xmlns="urn:ietf:params:xml:ns:xmpp-session"/>'
                        "</stream:features>"
                    )
                await sess.send_raw(
                    f"<?xml version='1.0'?>"
                    f"<stream:stream xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams' "
                    f"id='{sid}' from='{sess.domain}' version='1.0'>"
                    f"{features}"
                )
                continue

            # 2. Stream close
            if buf.startswith("</stream:stream>"):
                await sess.send_raw("</stream:stream>")
                sess.closed = True
                return ""

            # 3. Whitespace keepalive or incomplete tag
            if not buf.startswith("<"):
                idx = buf.find("<")
                if idx == -1:
                    return ""
                buf = buf[idx:]

            stanza, rest = self._extract_next_stanza(buf)
            if stanza is None:
                return buf
            buf = rest
            await self._handle_stanza(sess, stanza)

        return buf

    @staticmethod
    def _extract_next_stanza(buf: str) -> tuple[str | None, str]:
        # Self-closing top-level tag `<tag .../>`
        m_self = re.match(r"^<([A-Za-z0-9_:.-]+)(?:\s[^>]*)?/>", buf, re.DOTALL)
        if m_self:
            return m_self.group(0), buf[m_self.end() :]

        m_start = re.match(r"^<([A-Za-z0-9_:.-]+)(?:\s[^>]*)?>", buf, re.DOTALL)
        if not m_start:
            return None, buf
        tag = m_start.group(1)
        # Find matching closing tag accounting for nested identical tags
        depth = 1
        pos = m_start.end()
        open_pat = re.compile(rf"<{re.escape(tag)}(?:\s[^>]*)?(/?)>", re.DOTALL)
        close_pat = re.compile(rf"</{re.escape(tag)}\s*>", re.DOTALL)

        while depth > 0:
            mo = open_pat.search(buf, pos)
            mc = close_pat.search(buf, pos)
            if not mc:
                return None, buf
            if mo and mo.start() < mc.start():
                if mo.group(1) != "/":
                    depth += 1
                pos = mo.end()
            else:
                depth -= 1
                pos = mc.end()
        return buf[:pos], buf[pos:]

    async def _handle_stanza(self, sess: XmppSession, stanza: str):
        # 1. SASL `<auth ...>`
        if stanza.startswith("<auth"):
            m_body = re.search(r">([^<]*)</auth>", stanza)
            b64 = m_body.group(1).strip() if m_body else ""
            if b64 and b64 != "=":
                try:
                    raw = base64.b64decode(b64).decode("utf-8", errors="ignore")
                    parts = raw.split("\x00")
                    # PLAIN format: [authzid, authcid, passwd]
                    user_part = parts[1] if len(parts) > 1 and parts[1] else parts[0]
                    pwd_part = parts[2] if len(parts) > 2 else ""
                    user_node = user_part.split("@")[0].strip()
                    resolved = db.resolve_token(pwd_part)
                    if resolved:
                        sess.user_id = str(resolved["user_id"])
                        sess.display_name = resolved["display_name"]
                    elif user_node.isdigit():
                        acc = db.get_account_by_id(int(user_node))
                        sess.user_id = user_node
                        sess.display_name = acc["display_name"] if acc else f"Commander{user_node}"
                    elif user_node:
                        acc = db.get_account_by_name(user_node)
                        if acc:
                            sess.user_id = str(acc["user_id"])
                            sess.display_name = acc["display_name"]
                except Exception:
                    pass
            sess.authenticated = True
            await sess.send_raw('<success xmlns="urn:ietf:params:xml:ns:xmpp-sasl"/>')
            return

        # 2. `<iq ...>`
        if stanza.startswith("<iq"):
            m_id = re.search(r'\bid=["\']([^"\']+)["\']', stanza)
            iq_id = m_id.group(1) if m_id else "1"
            m_type = re.search(r'\btype=["\']([^"\']+)["\']', stanza)
            iq_type = (m_type.group(1) if m_type else "get").lower()
            m_to = re.search(r'\bto=["\']([^"\']+)["\']', stanza)
            iq_to = m_to.group(1) if m_to else sess.domain

            # Resource Bind
            if "urn:ietf:params:xml:ns:xmpp-bind" in stanza:
                m_res = re.search(r"<resource>([^<]+)</resource>", stanza)
                if m_res:
                    sess.resource = m_res.group(1).strip()
                sess.bound = True
                self.sessions_by_uid.setdefault(sess.user_id, [])
                if sess not in self.sessions_by_uid[sess.user_id]:
                    self.sessions_by_uid[sess.user_id].append(sess)
                logger.info(f"[XMPP BIND] uid={sess.user_id} ({sess.display_name}) jid={sess.full_jid}")
                await sess.send_raw(
                    f'<iq id="{xml_escape(iq_id)}" type="result">'
                    f'<bind xmlns="urn:ietf:params:xml:ns:xmpp-bind">'
                    f"<jid>{xml_escape(sess.full_jid)}</jid>"
                    f"</bind></iq>"
                )
                return

            # Session establishment
            if "urn:ietf:params:xml:ns:xmpp-session" in stanza:
                await sess.send_raw(f'<iq id="{xml_escape(iq_id)}" type="result"/>')
                return

            # XMPP Ping (`urn:xmpp:ping`)
            if "urn:xmpp:ping" in stanza:
                await sess.send_raw(
                    f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result"/>'
                )
                return

            # Blocking (`urn:xmpp:blocking`)
            if "urn:xmpp:blocking" in stanza:
                if iq_type == "get":
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" type="result"><blocklist xmlns="urn:xmpp:blocking"/></iq>'
                    )
                else:
                    await sess.send_raw(f'<iq id="{xml_escape(iq_id)}" type="result"/>')
                return

            # vCard (`vcard-temp`) -> returns player's `FN` / `NICKNAME` (`DisplayName#UserId`)
            if "vcard-temp" in stanza:
                target_uid = iq_to.split("@")[0] if "@" in iq_to else sess.user_id
                acc = db.get_account_by_id(target_uid)
                dname = f"{acc['display_name']}#{acc['user_id']}" if acc else f"{sess.display_name}#{sess.user_id}"
                await sess.send_raw(
                    f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                    f'<vCard xmlns="vcard-temp">'
                    f"<FN>{xml_escape(dname)}</FN>"
                    f"<NICKNAME>{xml_escape(dname)}</NICKNAME>"
                    f"</vCard></iq>"
                )
                return

            # Roster (`jabber:iq:roster`)
            if "jabber:iq:roster" in stanza:
                logger.info(f"[XMPP ROSTER] uid={sess.user_id} type={iq_type} stanza={stanza[:160]}")
                if iq_type == "get":
                    friends = db.get_friends_list(int(sess.user_id)) if sess.user_id.isdigit() else []
                    items_xml = "".join(
                        f'<item jid="{f["user_id"]}@{sess.domain}" name="{xml_escape(f["name"])}" subscription="both"/>'
                        for f in friends
                    )
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="jabber:iq:roster">{items_xml}</query></iq>'
                    )
                elif iq_type == "set":
                    m_jid = re.search(r'\bjid=["\']([^"\']+)["\']', stanza)
                    m_sub = re.search(r'\bsubscription=["\']([^"\']+)["\']', stanza)
                    await sess.send_raw(f'<iq id="{xml_escape(iq_id)}" type="result"/>')
                    if m_jid and sess.user_id.isdigit():
                        f_node = m_jid.group(1).split("@")[0]
                        target_acc = db.get_account_by_id(f_node) if f_node.isdigit() else db.get_account_by_name(f_node)
                        if target_acc:
                            fid = int(target_acc["user_id"])
                            if m_sub and m_sub.group(1) == "remove":
                                db.remove_friend(int(sess.user_id), fid)
                                await self._push_roster_update(sess, target_acc, removed=True)
                            else:
                                db.add_friend(int(sess.user_id), fid)
                                await self._push_roster_update(sess, target_acc, removed=False)
                return

            # XEP-0055 + XEP-0004 Player Directory Search (`jabber:iq:search` on `vjud.<domain>`)
            # Used directly by Total War: Arena's in-game "Add Friend / Find Player" box (`0x10c36301`)!
            if "jabber:iq:search" in stanza:
                logger.info(f"[XMPP SEARCH] uid={sess.user_id} type={iq_type} stanza={stanza[:200]}")
                if iq_type == "get":
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="jabber:iq:search">'
                        f"<instructions>Enter player nickname or ID</instructions>"
                        f"<nick/>"
                        f'<x xmlns="jabber:x:data" type="form">'
                        f'<field type="hidden" var="FORM_TYPE"><value>jabber:iq:search</value></field>'
                        f'<field type="text-single" label="Nickname" var="nick"/>'
                        f"</x></query></iq>"
                    )
                else:
                    q_val = ""
                    m_df = re.search(
                        r'<field[^>]*var=["\'](?:nick|user|fn|name)["\'][^>]*>.*?<value>([^<]*)</value>',
                        stanza,
                        re.DOTALL | re.IGNORECASE,
                    )
                    if m_df:
                        q_val = html.unescape(m_df.group(1)).strip()
                    else:
                        m_simple = re.search(r"<(?:nick|user|fn)>([^<]*)</(?:nick|user|fn)>", stanza, re.IGNORECASE)
                        if m_simple:
                            q_val = html.unescape(m_simple.group(1)).strip()

                    matches = db.search_accounts(q_val, limit=25)
                    df_items = []
                    legacy_items = []
                    for acc in matches:
                        uid_s = str(acc["user_id"])
                        jid_s = f"{uid_s}@{sess.domain}"
                        nick_s = f"{acc['display_name']}#{uid_s}"
                        df_items.append(
                            "<item>"
                            f'<field var="jid"><value>{xml_escape(jid_s)}</value></field>'
                            f'<field var="nick"><value>{xml_escape(nick_s)}</value></field>'
                            f'<field var="user"><value>{xml_escape(acc["display_name"])}</value></field>'
                            f'<field var="fn"><value>{xml_escape(nick_s)}</value></field>'
                            "</item>"
                        )
                        legacy_items.append(
                            f'<item jid="{xml_escape(jid_s)}">'
                            f"<nick>{xml_escape(nick_s)}</nick>"
                            f"<first>{xml_escape(acc['display_name'])}</first>"
                            f"<last>{xml_escape(uid_s)}</last>"
                            "</item>"
                        )
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="jabber:iq:search">'
                        f'<x xmlns="jabber:x:data" type="result">'
                        f'<field type="hidden" var="FORM_TYPE"><value>jabber:iq:search</value></field>'
                        f"<reported>"
                        f'<field var="jid" type="jid-single" label="JID"/>'
                        f'<field var="nick" type="text-single" label="Nick"/>'
                        f'<field var="user" type="text-single" label="User"/>'
                        f'<field var="fn" type="text-single" label="Name"/>'
                        f"</reported>"
                        f"{''.join(df_items)}"
                        f"</x>{''.join(legacy_items)}</query></iq>"
                    )
                return

            # XEP-0045 MUC Room Configuration (`muc#owner`) — immediately unlock newly created rooms!
            if "http://jabber.org/protocol/muc#owner" in stanza:
                if iq_type == "get":
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="http://jabber.org/protocol/muc#owner">'
                        f'<x xmlns="jabber:x:data" type="form">'
                        f'<field type="hidden" var="FORM_TYPE"><value>http://jabber.org/protocol/muc#roomconfig</value></field>'
                        f"</x></query></iq>"
                    )
                else:
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result"/>'
                    )
                return

            # Service Discovery (`disco#info`, `disco#items`)
            if "http://jabber.org/protocol/disco#info" in stanza:
                if iq_to.startswith("vjud."):
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="http://jabber.org/protocol/disco#info">'
                        f'<identity category="directory" type="user" name="Arena User Directory"/>'
                        f'<feature var="jabber:iq:search"/>'
                        f'<feature var="jabber:x:data"/>'
                        f"</query></iq>"
                    )
                else:
                    await sess.send_raw(
                        f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                        f'<query xmlns="http://jabber.org/protocol/disco#info">'
                        f'<identity category="conference" type="text" name="Arena Chat"/>'
                        f'<feature var="http://jabber.org/protocol/muc"/>'
                        f'<feature var="http://jabber.org/protocol/muc#owner"/>'
                        f'<feature var="jabber:iq:search"/>'
                        f'<feature var="urn:xmpp:ping"/>'
                        f'<feature var="urn:xmpp:blocking"/>'
                        f'<feature var="vcard-temp"/>'
                        f"</query></iq>"
                    )
                return

            if "http://jabber.org/protocol/disco#items" in stanza:
                await sess.send_raw(
                    f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result">'
                    f'<query xmlns="http://jabber.org/protocol/disco#items">'
                    f'<item jid="global@conference.{sess.domain}" name="Global Chat"/>'
                    f'<item jid="vjud.{sess.domain}" name="User Directory"/>'
                    f"</query></iq>"
                )
                return

            # Default IQ ack so client never stalls waiting for a result
            await sess.send_raw(
                f'<iq id="{xml_escape(iq_id)}" from="{xml_escape(iq_to)}" to="{xml_escape(sess.full_jid)}" type="result"/>'
            )
            return

        # 3. `<presence ...>`
        if stanza.startswith("<presence"):
            m_to = re.search(r'\bto=["\']([^"\']+)["\']', stanza)
            m_type = re.search(r'\btype=["\']([^"\']+)["\']', stanza)
            ptype = (m_type.group(1) if m_type else "").lower()

            # MUC room join / leave (`to="room@conference.domain/nick"`)
            if m_to and ("conference" in m_to.group(1) or "/" in m_to.group(1) and "@" in m_to.group(1)):
                to_val = html.unescape(m_to.group(1))
                if "/" in to_val and ("conference" in to_val or "muc" in stanza):
                    room_jid, nick = to_val.split("/", 1)
                    occupants = self.muc_rooms.setdefault(room_jid, {})
                    if ptype == "unavailable":
                        occupants.pop(nick, None)
                        sess.joined_rooms.discard(room_jid)
                        for onick, osess in list(occupants.items()):
                            await osess.send_raw(
                                f'<presence from="{xml_escape(room_jid)}/{xml_escape(nick)}" to="{xml_escape(osess.full_jid)}" type="unavailable">'
                                f'<x xmlns="http://jabber.org/protocol/muc#user"><item affiliation="member" role="none"/></x>'
                                f"</presence>"
                            )
                    else:
                        occupants[nick] = sess
                        sess.joined_rooms.add(room_jid)
                        # Send existing occupants to joiner
                        for onick, osess in list(occupants.items()):
                            if osess is not sess:
                                await sess.send_raw(
                                    f'<presence from="{xml_escape(room_jid)}/{xml_escape(onick)}" to="{xml_escape(sess.full_jid)}">'
                                    f'<x xmlns="http://jabber.org/protocol/muc#user">'
                                    f'<item jid="{xml_escape(osess.full_jid)}" affiliation="member" role="participant"/>'
                                    f"</x></presence>"
                                )
                        # Broadcast joiner to others + self (status 110 = self-presence required by XEP-0045!)
                        for onick, osess in list(occupants.items()):
                            status_xml = '<status code="110"/><status code="201"/>' if osess is sess else ""
                            await osess.send_raw(
                                f'<presence from="{xml_escape(room_jid)}/{xml_escape(nick)}" to="{xml_escape(osess.full_jid)}">'
                                f'<x xmlns="http://jabber.org/protocol/muc#user">'
                                f'<item jid="{xml_escape(sess.full_jid)}" affiliation="owner" role="moderator"/>'
                                f"{status_xml}</x></presence>"
                            )
                        # Replay recent MUC history to newly joined occupant
                        for h_nick, h_body, h_stamp in self.muc_history.get(room_jid, [])[-15:]:
                            await sess.send_raw(
                                f'<message from="{xml_escape(room_jid)}/{xml_escape(h_nick)}" '
                                f'to="{xml_escape(sess.full_jid)}" type="groupchat">'
                                f"<body>{h_body}</body>"
                                f'<delay xmlns="urn:xmpp:delay" from="{xml_escape(room_jid)}" stamp="{h_stamp}"/>'
                                f"</message>"
                            )
                    return

            # Friend subscription requests (`subscribe` -> auto-accept mutual friendship + bidirectional roster push!)
            if m_to and ptype in ("subscribe", "subscribed", "unsubscribe"):
                target_node = m_to.group(1).split("@")[0]
                target_acc = db.get_account_by_id(target_node) if target_node.isdigit() else db.get_account_by_name(target_node)
                if target_acc and sess.user_id.isdigit():
                    if ptype == "unsubscribe":
                        db.remove_friend(int(sess.user_id), int(target_acc["user_id"]))
                        await self._push_roster_update(sess, target_acc, removed=True)
                    else:
                        db.add_friend(int(sess.user_id), int(target_acc["user_id"]))
                        await sess.send_raw(
                            f'<presence from="{target_acc["user_id"]}@{sess.domain}" to="{sess.full_jid}" type="subscribed"/>'
                        )
                        await self._push_roster_update(sess, target_acc, removed=False)
                return

            # General initial/updated presence: store inner status XML, echo self, and notify ALL friends' sessions!
            m_inner = re.match(r"^<presence\b[^>]*>(.*)</presence>$", stanza, re.DOTALL)
            if m_inner:
                sess.presence_inner = m_inner.group(1)
            logger.info(f"[XMPP PRESENCE] uid={sess.user_id}/{sess.resource} type={ptype or 'online'} inner={sess.presence_inner[:120]}")
            if sess.presence_inner:
                await sess.send_raw(f'<presence from="{xml_escape(sess.full_jid)}" to="{xml_escape(sess.full_jid)}">{sess.presence_inner}</presence>')
            else:
                await sess.send_raw(f'<presence from="{xml_escape(sess.full_jid)}" to="{xml_escape(sess.full_jid)}"/>')
            await self._broadcast_friend_presence(sess, unavailable=(ptype == "unavailable"))
            return

        # 4. `<message ...>` (MUC groupchat or direct 1-on-1 whisper)
        if stanza.startswith("<message"):
            m_to = re.search(r'\bto=["\']([^"\']+)["\']', stanza)
            m_type = re.search(r'\btype=["\']([^"\']+)["\']', stanza)
            m_body = re.search(r"<body[^>]*>(.*?)</body>", stanza, re.DOTALL)
            if not m_to or not m_body:
                return
            to_jid = html.unescape(m_to.group(1))
            msg_type = (m_type.group(1) if m_type else "chat").lower()
            body_xml = m_body.group(1)

            if msg_type == "groupchat" or "conference" in to_jid:
                room_jid = to_jid.split("/")[0]
                occupants = self.muc_rooms.get(room_jid, {})
                sender_nick = next(
                    (n for n, s in occupants.items() if s is sess),
                    f"{sess.display_name}#{sess.user_id}",
                )
                hist = self.muc_history.setdefault(room_jid, [])
                hist.append((sender_nick, body_xml, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
                if len(hist) > 25:
                    del hist[:-25]
                for onick, osess in list(occupants.items()):
                    await osess.send_raw(
                        f'<message from="{xml_escape(room_jid)}/{xml_escape(sender_nick)}" '
                        f'to="{xml_escape(osess.full_jid)}" type="groupchat">'
                        f"<body>{body_xml}</body></message>"
                    )
                # Dispatch to Server Plugins (e.g. `/help`, `/online`, `/stats`, `/balance`!)
                try:
                    from server.plugin_manager import plugin_manager
                    plain_text = html.unescape(body_xml)
                    replies = await plugin_manager.emit_chat_message(sess.user_id, sess.display_name, room_jid, plain_text)
                    for rep in replies:
                        r_xml = xml_escape(rep)
                        await sess.send_raw(
                            f'<message from="{xml_escape(room_jid)}/SERVER" '
                            f'to="{xml_escape(sess.full_jid)}" type="groupchat">'
                            f"<body>{r_xml}</body></message>"
                        )
                except Exception:
                    pass
            else:
                target_node = to_jid.split("@")[0]
                target_sessions = [
                    s for s in self.sessions_by_uid.get(target_node, []) if not s.closed and s.bound
                ]
                chat_targets = [s for s in target_sessions if not s.is_notifications] or target_sessions
                logger.info(f"[XMPP CHAT] from={sess.user_id} to={target_node} targets={len(chat_targets)}")
                for ts in chat_targets:
                    await ts.send_raw(
                        f'<message from="{xml_escape(sess.full_jid)}" to="{xml_escape(ts.full_jid)}" type="chat">'
                        f"<body>{body_xml}</body></message>"
                    )
                try:
                    from server.plugin_manager import plugin_manager
                    plain_text = html.unescape(body_xml)
                    replies = await plugin_manager.emit_chat_message(sess.user_id, sess.display_name, to_jid, plain_text)
                    for rep in replies:
                        await sess.send_raw(
                            f'<message from="server@{sess.domain}" to="{xml_escape(sess.full_jid)}" type="chat">'
                            f"<body>{xml_escape(rep)}</body></message>"
                        )
                except Exception:
                    pass

    async def _broadcast_friend_presence(self, sess: XmppSession, unavailable: bool = False):
        if not sess.user_id.isdigit():
            return
        friends = db.get_friends_list(int(sess.user_id))
        t_attr = ' type="unavailable"' if unavailable else ""
        my_inner = "" if unavailable else (sess.presence_inner or "")
        for f in friends:
            fid = str(f["user_id"])
            # Notify ALL bound sessions of friend (including `twa_notifications` which Arena.exe uses for Friends + Chat!)
            for fs in [s for s in self.sessions_by_uid.get(fid, []) if not s.closed and s.bound]:
                if my_inner:
                    await fs.send_raw(
                        f'<presence from="{sess.user_id}@{fs.domain}/{xml_escape(sess.resource)}" to="{xml_escape(fs.full_jid)}"{t_attr}>{my_inner}</presence>'
                    )
                else:
                    await fs.send_raw(
                        f'<presence from="{sess.user_id}@{fs.domain}/{xml_escape(sess.resource)}" to="{xml_escape(fs.full_jid)}"{t_attr}/>'
                    )
            # Tell sess about every online friend (prefer the friend's chat session for rich presence!)
            if not unavailable:
                friend_sessions = [s for s in self.sessions_by_uid.get(fid, []) if not s.closed and s.bound]
                chat_friend_sessions = [s for s in friend_sessions if not s.is_notifications] or friend_sessions
                if chat_friend_sessions:
                    f_sess = chat_friend_sessions[0]
                    f_inner = f_sess.presence_inner or ""
                    if f_inner:
                        await sess.send_raw(
                            f'<presence from="{fid}@{sess.domain}/{xml_escape(f_sess.resource)}" to="{xml_escape(sess.full_jid)}">{f_inner}</presence>'
                        )
                    else:
                        await sess.send_raw(
                            f'<presence from="{fid}@{sess.domain}/{xml_escape(f_sess.resource)}" to="{xml_escape(sess.full_jid)}"/>'
                        )

    async def _push_roster_update(self, sess: XmppSession, target_acc: dict, removed: bool = False):
        fid = str(target_acc["user_id"])
        fname = f"{target_acc['display_name']}#{fid}"
        my_name = f"{sess.display_name}#{sess.user_id}"
        sub = "remove" if removed else "both"
        pres_attr = ' type="unavailable"' if removed else ""

        # Push to ALL bound sessions of initiating user (including `twa_notifications`!)
        for ms in [s for s in self.sessions_by_uid.get(sess.user_id, []) if not s.closed and s.bound]:
            await ms.send_raw(
                f'<iq id="rp_{uuid.uuid4().hex[:6]}" to="{xml_escape(ms.full_jid)}" type="set">'
                f'<query xmlns="jabber:iq:roster">'
                f'<item jid="{fid}@{ms.domain}" name="{xml_escape(fname)}" subscription="{sub}"/>'
                f"</query></iq>"
            )
            if removed or self.is_user_online(fid):
                await ms.send_raw(f'<presence from="{fid}@{ms.domain}/twa_notifications" to="{xml_escape(ms.full_jid)}"{pres_attr}/>')

        # Push to ALL bound sessions of target friend
        for fs in [s for s in self.sessions_by_uid.get(fid, []) if not s.closed and s.bound]:
            await fs.send_raw(
                f'<iq id="rp_{uuid.uuid4().hex[:6]}" to="{xml_escape(fs.full_jid)}" type="set">'
                f'<query xmlns="jabber:iq:roster">'
                f'<item jid="{sess.user_id}@{fs.domain}" name="{xml_escape(my_name)}" subscription="{sub}"/>'
                f"</query></iq>"
            )
            await fs.send_raw(f'<presence from="{sess.user_id}@{fs.domain}/{xml_escape(sess.resource)}" to="{xml_escape(fs.full_jid)}"{pres_attr}/>')
