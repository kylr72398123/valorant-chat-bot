"""Riot Client local HTTPS + WebSocket helpers (lockfile auth).

Talks only to 127.0.0.1 using credentials from the Riot Client lockfile.
Does not inject into VALORANT.exe / Vanguard.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Optional

import urllib3
from urllib3.exceptions import InsecureRequestWarning

urllib3.disable_warnings(InsecureRequestWarning)

DEFAULT_LOCKFILE = Path(
    os.environ.get("LOCALAPPDATA", "")
) / "Riot Games" / "Riot Client" / "Config" / "lockfile"


@dataclass(frozen=True)
class LockfileAuth:
    name: str
    pid: int
    port: int
    password: str
    protocol: str

    @property
    def base_url(self) -> str:
        return f"{self.protocol}://127.0.0.1:{self.port}"

    @property
    def basic_header(self) -> str:
        token = base64.b64encode(f"riot:{self.password}".encode()).decode()
        return f"Basic {token}"

    @property
    def ws_url(self) -> str:
        # Local client websocket is always wss on the lockfile port.
        return f"wss://127.0.0.1:{self.port}"


def read_lockfile(path: Path | None = None) -> LockfileAuth:
    path = path or DEFAULT_LOCKFILE
    if not path.is_file():
        raise FileNotFoundError(
            f"Riot Client lockfile not found at {path}. "
            "Start the Riot Client (Valorant) first — this project will not launch it."
        )
    raw = path.read_text(encoding="utf-8").strip()
    name, pid, port, password, protocol = raw.split(":")
    return LockfileAuth(
        name=name,
        pid=int(pid),
        port=int(port),
        password=password,
        protocol=protocol,
    )


class LocalRiotClient:
    """Thin wrapper around the local chat REST endpoints."""

    def __init__(self, auth: LockfileAuth):
        self.auth = auth
        self._http = urllib3.PoolManager(
            cert_reqs="CERT_NONE",
            assert_hostname=False,
        )

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": self.auth.basic_header,
            "Content-Type": "application/json",
        }

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self.auth.base_url}{path}"
        encoded = json.dumps(body).encode() if body is not None else None
        resp = self._http.request(
            method,
            url,
            body=encoded,
            headers=self._headers(),
            timeout=urllib3.Timeout(connect=2.0, read=5.0),
        )
        if resp.status >= 400:
            raise RuntimeError(
                f"Local API {method} {path} → HTTP {resp.status}: {resp.data[:300]!r}"
            )
        if not resp.data:
            return None
        return json.loads(resp.data.decode("utf-8"))

    def get_session(self) -> dict[str, Any]:
        return self.request("GET", "/chat/v1/session")

    def set_presence_rank(self, tier: int, leaderboard: int | None = None) -> None:
        me = str(self.get_session().get("puuid") or "")
        presences = (self.request("GET", "/chat/v4/presences") or {}).get("presences") or []
        mine = next(
            (p for p in presences if p.get("puuid") == me and p.get("product") == "valorant" and p.get("private")),
            None,
        )
        if mine is None:
            raise RuntimeError("Valorant status not found, open Valorant first")
        data = json.loads(base64.b64decode(mine["private"]).decode("utf-8"))
        player = data.setdefault("playerPresenceData", {})
        player["competitiveTier"] = int(tier)
        if leaderboard is not None:
            player["leaderboardPosition"] = int(leaderboard)
        self.request(
            "PUT",
            "/chat/v2/me",
            {
                "state": mine.get("state"),
                "private": base64.b64encode(json.dumps(data).encode("utf-8")).decode("ascii"),
                "shared": {
                    "actor": "",
                    "details": "",
                    "location": "",
                    "product": "valorant",
                    "time": int(time.time() * 1000) + 35000,
                },
            },
        )

    def get_conversations(self) -> list[dict[str, Any]]:
        data = self.request("GET", "/chat/v6/conversations") or {}
        return list(data.get("conversations") or [])

    def get_coregame_conversations(self) -> list[dict[str, Any]]:
        data = self.request("GET", "/chat/v6/conversations/ares-coregame") or {}
        return list(data.get("conversations") or [])

    def get_party_conversations(self) -> list[dict[str, Any]]:
        data = self.request("GET", "/chat/v6/conversations/ares-parties") or {}
        return list(data.get("conversations") or [])

    def get_pregame_conversations(self) -> list[dict[str, Any]]:
        data = self.request("GET", "/chat/v6/conversations/ares-pregame") or {}
        return list(data.get("conversations") or [])

    def find_game_chat_cid(self, target: str = "all") -> str | None:
        """
        Return an in-game / party conversation cid only (never friend DMs).
        """
        target = target.lower().strip()
        if target == "party":
            pools = [self.get_party_conversations()]
        else:
            pools = [
                self.get_coregame_conversations(),
                self.get_pregame_conversations(),
                self.get_party_conversations(),
            ]

        convos: list[dict[str, Any]] = []
        for pool in pools:
            convos.extend(pool or [])

        # Prefer MUCs that look like match/party rooms.
        ranked: list[tuple[int, str]] = []
        for c in convos:
            cid = str(c.get("cid") or "")
            low = cid.lower()
            if "@" not in low:
                continue
            # Friend whispers look like puuid@region.pvp.net without ares-*.
            if "ares-coregame" in low or "ares-pregame" in low or "ares-parties" in low:
                score = 0
                if target == "all" and "-all@" in low:
                    score = 3
                elif target == "team" and "-all@" not in low:
                    score = 3
                elif target == "party" and "ares-parties" in low:
                    score = 3
                else:
                    score = 1
                ranked.append((score, cid))
        ranked.sort(key=lambda x: x[0], reverse=True)
        return ranked[0][1] if ranked else None

    def resolve_cid(self, target: str = "all") -> str:
        cid = self.find_game_chat_cid(target)
        if cid:
            return cid
        raise RuntimeError(
            "No game chat yet. Open team/all chat in-game once "
            "(custom games often don't join MUC until chat is used)."
        )

    def try_join_muc(self, muc_jid: str, password: str = "") -> bool:
        """Best-effort join via POST /chat/v6/conversations."""
        if "@" not in muc_jid:
            return False
        room_id, domain = muc_jid.split("@", 1)
        body = {
            "id": room_id,
            "domain": domain,
            "type": "groupchat",
            "password": password or "",
        }
        try:
            self.request("POST", "/chat/v6/conversations", body)
            return True
        except Exception:
            return False

    @staticmethod
    def message_type_for_cid(cid: str, fallback: str = "groupchat") -> str:
        low = (cid or "").lower()
        # Friend / whisper CIDs are puuid@shard.pvp.net (no ares-*).
        if "ares-" in low:
            return "groupchat"
        if "@" in low:
            return "chat"
        return fallback

    def send_chat(
        self,
        cid: str,
        message: str,
        msg_type: str | None = None,
        *,
        mid: str | None = None,
    ) -> dict[str, Any]:
        """
        POST /chat/v6/messages

        Documented body: {cid, message, type}.
        Optional `mid` is experimental (community reports that resending with the
        same mid can edit an existing bubble — and has been linked to bans).
        """
        body: dict[str, Any] = {
            "cid": cid,
            "message": message,
            "type": msg_type or self.message_type_for_cid(cid),
        }
        if mid is not None:
            body["mid"] = mid
        return self.request("POST", "/chat/v6/messages", body)

    def get_history(self, cid: str | None = None) -> list[dict[str, Any]]:
        path = "/chat/v6/messages"
        if cid:
            path = f"{path}?cid={cid}"
        data = self.request("GET", path) or {}
        return list(data.get("messages") or [])

    def get_entitlements(self) -> dict[str, Any]:
        return self.request("GET", "/entitlements/v1/token")

    def get_friends(self) -> dict[str, Any]:
        return self.request("GET", "/chat/v4/friends") or {}

    def get_presences(self) -> list[dict[str, Any]]:
        data = self.request("GET", "/chat/v4/presences") or {}
        return list(data.get("presences") or [])

    def get_sessions(self) -> dict[str, Any]:
        return self.request("GET", "/product-session/v1/external-sessions") or {}

    def get_region_locale(self) -> dict[str, Any]:
        return self.request("GET", "/riotclient/region-locale") or {}


def _ssl_context_insecure() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def watch_chat_messages(
    auth: LockfileAuth,
    on_message: Callable[[dict[str, Any]], Any],
    *,
    stop_event: Optional[asyncio.Event] = None,
) -> None:
    """
    Subscribe to OnJsonApiEvent_/chat/v6/messages over the local websocket.
    """
    try:
        import websockets
    except ImportError as exc:
        raise RuntimeError(
            "websockets package required for live mode: pip install websockets"
        ) from exc

    headers = [("Authorization", auth.basic_header)]
    ssl_ctx = _ssl_context_insecure()

    async with websockets.connect(
        auth.ws_url,
        additional_headers=headers,
        ssl=ssl_ctx,
        max_size=8 * 1024 * 1024,
        ping_interval=20,
    ) as ws:
        # Riot's filtered chat topic is silent; subscribe broadly then filter.
        await ws.send(json.dumps([5, "OnJsonApiEvent"]))

        seen_fire: set[str] = set()
        while True:
            if stop_event and stop_event.is_set():
                break
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
            except asyncio.TimeoutError:
                continue

            if not raw or not str(raw).strip():
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue

            # Typical shape: [8, "OnJsonApiEvent", { "data": {...}, "uri": "...", "eventType": "..." }]
            if not isinstance(payload, list) or len(payload) < 3:
                continue
            event = payload[2]
            if not isinstance(event, dict):
                continue
            uri = str(event.get("uri") or "")
            # Same message is fan-out across /chat/v5|v6|v7/messages[/chat]
            if "/messages" not in uri:
                continue
            data = event.get("data") or {}
            msgs: list[dict[str, Any]] = []
            if isinstance(data, dict) and "messages" in data:
                msgs = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
            elif isinstance(data, dict) and data.get("body") is not None:
                msgs = [data]

            for msg in msgs:
                mid = str(msg.get("id") or msg.get("mid") or "")
                dedupe = f"{uri.split('/messages')[0]}::{mid}" if mid else ""
                # Collapse v5/v6/v7 duplicates of the same id.
                key = mid or dedupe
                if key:
                    if key in seen_fire:
                        continue
                    seen_fire.add(key)
                    if len(seen_fire) > 4000:
                        seen_fire = set(list(seen_fire)[-1500:])
                result = on_message(msg)
                if asyncio.iscoroutine(result):
                    await result


async def iter_chat_events(auth: LockfileAuth) -> AsyncIterator[dict[str, Any]]:
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def _push(msg: dict[str, Any]) -> None:
        queue.put_nowait(msg)

    task = asyncio.create_task(watch_chat_messages(auth, _push))
    try:
        while True:
            msg = await queue.get()
            yield msg
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

