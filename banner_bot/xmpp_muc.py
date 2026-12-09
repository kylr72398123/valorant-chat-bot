"""Minimal Riot XMPP client for joining/sending match all/team MUC chat."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import ssl
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any

import urllib3

from .riot_client import LocalRiotClient, LockfileAuth, read_lockfile

# PAS affinity → chat host (from Riot chat.si docs)
AFFINITY_HOST = {
    "us-br1": "br.chat.si.riotgames.com",
    "br1": "br.chat.si.riotgames.com",
    "na1": "na2.chat.si.riotgames.com",
    "na2": "na2.chat.si.riotgames.com",
    "la1": "la1.chat.si.riotgames.com",
    "la2": "la2.chat.si.riotgames.com",
    "eu": "eu3.chat.si.riotgames.com",
    "eu3": "eu3.chat.si.riotgames.com",
    "euw1": "euw1.chat.si.riotgames.com",
    "eun1": "eun1.chat.si.riotgames.com",
    "ap": "as2.chat.si.riotgames.com",
    "as2": "as2.chat.si.riotgames.com",
    "kr1": "kr1.chat.si.riotgames.com",
    "jp1": "jp1.chat.si.riotgames.com",
    "oc1": "oc1.chat.si.riotgames.com",
}


@dataclass
class XmppCreds:
    access_token: str
    entitlements_token: str
    pas_token: str
    puuid: str
    affinity: str
    xmpp_domain: str
    chat_host: str
    chat_port: int = 5223


def affinity_to_domain(affinity: str) -> str:
    """PAS affinity (e.g. us-br1) → XMPP stream domain (br1.pvp.net)."""
    a = affinity.lower().strip()
    if a.startswith("us-") and len(a) > 3:
        a = a.split("-", 1)[1]
    return f"{a}.pvp.net"


def _b64url_json(token: str) -> dict[str, Any]:
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(part))


def _chat_pas_token(local: LocalRiotClient, access: str, hint: str | None = None) -> str:
    """
    Prefer local player-affinity chat service token (can carry desired.affinity
    for NA MUCs on BR-affinity accounts). Fall back to PAS geo endpoint.
    """
    bodies: list[dict[str, str]] = []
    if hint:
        bodies.append({"service": "chat", "hint": hint})
        bodies.append({"service": "chat", "hint": hint.upper()})
        bodies.append({"service": "chat", "hint": hint.lower()})
    bodies.append({"service": "chat"})
    for body in bodies:
        try:
            raw = local.request("POST", "/player-affinity/service/v1/token", body)
            tok = (raw or {}).get("token")
            if tok:
                return str(tok)
        except Exception:
            continue

    http = urllib3.PoolManager(cert_reqs="CERT_NONE", assert_hostname=False)
    resp = http.request(
        "GET",
        "https://riot-geo.pas.si.riotgames.com/pas/v1/service/chat",
        headers={"Authorization": f"Bearer {access}"},
        timeout=urllib3.Timeout(connect=3.0, read=8.0),
    )
    if resp.status >= 400:
        raise RuntimeError(f"PAS chat token HTTP {resp.status}")
    return resp.data.decode("utf-8")


def load_xmpp_creds(
    auth: LockfileAuth | None = None, *, chat_hint: str | None = None
) -> XmppCreds:
    auth = auth or read_lockfile()
    local = LocalRiotClient(auth)
    ent = local.request("GET", "/entitlements/v1/token")
    # Prefer valorant-client access when available (matches game GLZ calls).
    access = str(ent["accessToken"])
    try:
        val = local.request("GET", "/rso-auth/v2/authorizations/valorant-client")
        tok = (
            ((val or {}).get("authorization") or {}).get("accessToken") or {}
        ).get("token")
        if tok:
            access = str(tok)
    except Exception:
        pass
    entitlements = str(ent["token"])
    puuid = str(ent["subject"])

    pas = _chat_pas_token(local, access, hint=chat_hint)
    claims = _b64url_json(pas)
    affinity = str(claims.get("affinity") or "na2").lower()
    desired = str(claims.get("desired.affinity") or claims.get("desired_affinity") or "")
    host = AFFINITY_HOST.get(affinity) or AFFINITY_HOST.get(affinity.replace("_", "-"))
    if not host:
        # best-effort: us-br1 → try br., else na2
        host = f"{affinity.split('-')[-1]}.chat.si.riotgames.com"
        if affinity.startswith("us-") and affinity != "us-br1":
            host = "na2.chat.si.riotgames.com"
    return XmppCreds(
        access_token=access,
        entitlements_token=entitlements,
        pas_token=pas,
        puuid=puuid,
        affinity=f"{affinity}|want:{desired}" if desired else affinity,
        xmpp_domain=affinity_to_domain(affinity),
        chat_host=host,
    )


def _xml(tag: str, attrib: dict[str, str] | None = None, text: str | None = None) -> ET.Element:
    el = ET.Element(tag, attrib or {})
    if text is not None:
        el.text = text
    return el


def _tostring(el: ET.Element) -> bytes:
    return ET.tostring(el, encoding="utf-8")


class MatchMucClient:
    """Connect, auth, join one match MUC, send groupchat bodies."""

    def __init__(self, creds: XmppCreds):
        self.creds = creds
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.joined_muc: str | None = None
        self._iq = 0

    def _next_id(self, prefix: str) -> str:
        self._iq += 1
        return f"{prefix}_{self._iq}"

    async def connect(self) -> None:
        ctx = ssl.create_default_context()
        self.reader, self.writer = await asyncio.open_connection(
            self.creds.chat_host, self.creds.chat_port, ssl=ctx
        )

    async def close(self) -> None:
        if self.writer is not None:
            try:
                self.writer.close()
                await self.writer.wait_closed()
            except Exception:
                pass
        self.reader = None
        self.writer = None
        self.joined_muc = None

    async def _send(self, data: bytes | str) -> None:
        assert self.writer is not None
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.writer.write(data)
        await self.writer.drain()

    async def _recv_some(self, timeout: float = 8.0) -> str:
        assert self.reader is not None
        raw = await asyncio.wait_for(self.reader.read(65536), timeout=timeout)
        return raw.decode("utf-8", errors="replace")

    async def _recv_until(self, needle: str, timeout: float = 10.0) -> str:
        assert self.reader is not None
        buf = ""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            chunk = await asyncio.wait_for(
                self.reader.read(65536), timeout=max(0.1, end - time.monotonic())
            )
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
            if needle in buf or "<failure" in buf or "<fail" in buf:
                return buf
        return buf

    def _stream_open(self) -> bytes:
        domain = self.creds.xmpp_domain
        return (
            f'<?xml version="1.0"?>'
            f'<stream:stream to="{domain}" version="1.0" '
            f'xmlns:stream="http://etherx.jabber.org/streams" xmlns="jabber:client">'
        ).encode()

    def _rso_pas_auth(self) -> bytes:
        auth = _xml(
            "auth",
            {
                "mechanism": "X-Riot-RSO-PAS",
                "xmlns": "urn:ietf:params:xml:ns:xmpp-sasl",
            },
        )
        rso = _xml("rso_token")
        rso.text = self.creds.access_token
        pas = _xml("pas_token")
        pas.text = self.creds.pas_token
        auth.append(rso)
        auth.append(pas)
        return _tostring(auth)

    def _bind(self) -> bytes:
        # Matches ValoUtils: puuid-mode + RC-VALORANT-NODE resource.
        iq = _xml("iq", {"id": self._next_id("bind"), "type": "set"})
        bind = _xml("bind", {"xmlns": "urn:ietf:params:xml:ns:xmpp-bind"})
        bind.append(_xml("puuid-mode", {"enabled": "true"}))
        res = _xml("resource")
        res.text = "RC-VALORANT-NODE"
        bind.append(res)
        iq.append(bind)
        return _tostring(iq)

    def _rxcep(self) -> bytes:
        iq = _xml("iq", {"id": self._next_id("rxep"), "type": "set"})
        rx = _xml("rxcep", {"xmlns": "urn:riotgames:rxep"})
        rx.append(_xml("last-online-state", {"enabled": "true"}))
        iq.append(rx)
        return _tostring(iq)

    def _entitlements(self) -> bytes:
        iq = _xml("iq", {"id": self._next_id("ent"), "type": "set"})
        ent = _xml("entitlements", {"xmlns": "urn:riotgames:entitlements"})
        tok = _xml("token")
        tok.text = self.creds.entitlements_token
        ent.append(tok)
        iq.append(ent)
        return _tostring(iq)

    def _session(self) -> bytes:
        # ValoUtils uses empty session IQ (no <platform>).
        iq = _xml("iq", {"id": self._next_id("sess"), "type": "set"})
        iq.append(_xml("session", {"xmlns": "urn:ietf:params:xml:ns:xmpp-session"}))
        return _tostring(iq)

    def _initial_presence(self) -> bytes:
        """ValoUtils-style available presence (keystone games block)."""
        presence = _xml("presence", {"id": "presence_1"})
        show = _xml("show")
        show.text = "chat"
        presence.append(show)
        presence.append(_xml("status"))
        games = _xml("games")
        keystone = _xml("keystone")
        st = _xml("st")
        st.text = "chat"
        ts = _xml("s.t")
        ts.text = str(int(time.time() * 1000))
        sp = _xml("s.p")
        sp.text = "keystone"
        keystone.append(st)
        keystone.append(ts)
        keystone.append(_xml("m"))
        keystone.append(sp)
        games.append(keystone)
        presence.append(games)
        return _tostring(presence)

    def _roster_query(self) -> bytes:
        iq = _xml("iq", {"id": self._next_id("roster"), "type": "get"})
        iq.append(_xml("query", {"xmlns": "jabber:iq:riotgames:roster"}))
        return _tostring(iq)

    def _pbtoken_iq(self, pb_jwt: str) -> bytes:
        """Attach Player Behavior Token (chat.require_pbtoken_for_muc)."""
        iq = _xml("iq", {"id": self._next_id("pbtoken"), "type": "set"})
        for xmlns in (
            "urn:riotgames:pbtoken",
            "urn:riotgames:playerbehavior:token",
            "urn:riotgames:iq:pbtoken",
        ):
            # Only one will be accepted; we send the first and callers can retry.
            node = _xml("pbtoken", {"xmlns": xmlns})
            node.text = pb_jwt
            iq.append(node)
            break
        return _tostring(iq)

    async def authenticate(self) -> None:
        await self._send(self._stream_open())
        feat = await self._recv_until("stream:features")
        if "X-Riot-RSO-PAS" not in feat and "X-Riot-RSO" not in feat:
            raise RuntimeError(f"XMPP stream missing SASL: {feat[:240]}")

        await self._send(self._rso_pas_auth())
        auth = await self._recv_until("success")
        if "<success" not in auth:
            raise RuntimeError(f"XMPP RSO/PAS auth failed: {auth[:300]}")

        await self._send(self._stream_open())
        await self._recv_until("stream:features")

        await self._send(self._bind())
        bind = await self._recv_until("</iq>")
        if "type='error'" in bind or 'type="error"' in bind:
            raise RuntimeError(f"XMPP bind failed: {bind[:300]}")

        # ValoUtils path: rxcep → session → presence → roster (no entitlements IQ).
        await self._send(self._rxcep())
        with contextlib.suppress(asyncio.TimeoutError):
            await self._recv_until("</iq>", timeout=3.0)

        await self._send(self._session())
        sess = await self._recv_until("</iq>")
        if "type='error'" in sess or 'type="error"' in sess:
            raise RuntimeError(f"XMPP session failed: {sess[:300]}")

        await self._send(self._initial_presence())
        await self._send(self._roster_query())
        with contextlib.suppress(asyncio.TimeoutError):
            await self._recv_some(timeout=1.5)

    def _join_presence_xml(
        self, muc_jid: str, match_token: str = "", *, style: str = "token"
    ) -> bytes:
        # ValoUtils: token-only + history maxstanzas=100.
        presence = _xml("presence", {"to": f"{muc_jid}/{self.creds.puuid}"})
        x = _xml("x", {"xmlns": "http://jabber.org/protocol/muc"})
        x.append(_xml("history", {"maxstanzas": "100"}))
        if match_token and style in {"password", "both"}:
            pw = _xml("password")
            pw.text = match_token
            x.append(pw)
        presence.append(x)
        if match_token and style in {"token", "both"}:
            tok = _xml("token", {"xmlns": "urn:riotgames:match:token"})
            tok.text = match_token
            presence.append(tok)
        return _tostring(presence)

    async def join_muc(
        self, muc_jid: str, match_token: str = "", *, style: str = "token"
    ) -> None:
        # Default: ValoUtils token-only. Caller may pass style="both"/"password".
        styles = [style] if match_token or style else ["token"]

        last_err = ""
        for attempt in styles:
            await self._send(
                self._join_presence_xml(muc_jid, match_token, style=attempt)
            )
            buf = ""
            try:
                for _ in range(6):
                    chunk = await self._recv_some(timeout=2.0)
                    if not chunk:
                        break
                    buf += chunk
                    if self._muc_join_failed(buf):
                        last_err = self._muc_join_error_message(buf)
                        break
                    if "<presence" in buf and (
                        "status code='110'" in buf
                        or 'status code="110"' in buf
                        or f"{muc_jid}/{self.creds.puuid}" in buf
                    ):
                        self.joined_muc = muc_jid
                        return
            except asyncio.TimeoutError:
                pass
            if self._muc_join_failed(buf):
                last_err = self._muc_join_error_message(buf)
                continue
            # No explicit error — treat as joined (some shards omit 110).
            if buf and not self._muc_join_failed(buf):
                self.joined_muc = muc_jid
                return
        raise RuntimeError(last_err or f"MUC join failed for {muc_jid}")

    @staticmethod
    def _muc_join_failed(buf: str) -> bool:
        low = (buf or "").lower()
        return (
            "not-authorized" in low
            or "conflict" in low
            or "bad-request" in low
            or 'type="error"' in low
            or "type='error'" in low
        )

    @staticmethod
    def _muc_join_error_message(buf: str) -> str:
        low = (buf or "").lower()
        kind = "error"
        for key in ("bad-request", "not-authorized", "forbidden", "conflict", "item-not-found"):
            if key in low:
                kind = key
                break
        return f"MUC join {kind}: {buf[-240:]}"

    async def send_groupchat(self, body: str, muc_jid: str | None = None) -> None:
        muc = muc_jid or self.joined_muc
        if not muc:
            raise RuntimeError("No MUC joined")
        msg = _xml(
            "message",
            {
                "id": f"{int(time.time() * 1000)}:1",
                "to": muc,
                "type": "groupchat",
            },
        )
        b = _xml("body")
        b.text = body
        msg.append(b)
        await self._send(_tostring(msg))

    @classmethod
    async def join_and_ready(
        cls,
        muc_jid: str,
        match_token: str = "",
        auth: LockfileAuth | None = None,
    ) -> "MatchMucClient":
        creds = load_xmpp_creds(auth)
        client = cls(creds)
        await client.connect()
        try:
            await client.authenticate()
            await client.join_muc(muc_jid, match_token)
        except Exception:
            await client.close()
            raise
        return client
