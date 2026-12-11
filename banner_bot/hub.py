"""Unified live hub: teammate ;banner + chat log + optional smack-talk."""

from __future__ import annotations

import asyncio
import contextlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from .bot import BannerBot, BotConfig
from .chat_commands import is_stats_command, try_chat_command
from .chat_log import ChatLogger
from .effects import CommandGate, parse_effect_command, play_effect, play_led_marquee_banner
from .henrik import HenrikClient
from .riot_client import LocalRiotClient, read_lockfile, watch_chat_messages
from .smacktalk import SmackConfig, SmackTalker
from .status import HubStatus, clear_status, write_pid
from .triggers import TriggerFrom, allow_trigger, sender_label
from .xmpp_muc import MatchMucClient, load_xmpp_creds


def _is_match_cid(cid: str | None) -> bool:
    low = (cid or "").lower()
    return "ares-coregame" in low or "ares-pregame" in low


def _is_party_cid(cid: str | None) -> bool:
    return "ares-parties" in (cid or "").lower()


def _is_game_target_cid(cid: str | None, target: str) -> bool:
    if target == "party":
        return _is_party_cid(cid)
    return _is_match_cid(cid)


@dataclass
class HubConfig:
    bot: BotConfig = field(default_factory=BotConfig)
    smack: SmackConfig = field(default_factory=SmackConfig)
    log_dir: Path = Path("logs")
    log_enabled: bool = True
    banner_enabled: bool = True
    commands_enabled: bool = True
    stats_enabled: bool = True
    roster_enabled: bool = True
    allow_triggers_from: TriggerFrom = "anyone"
    henrik_api_key: str = ""
    henrik_region: str = "na"
    henrik_env: str = "HENRIKDEV_API_KEY"
    disabled_commands: frozenset[str] = frozenset()
    cooldown_user: float = 8.0
    cooldown_global: float = 2.5
    banner_speed: str = "normal"
    loops: int = 2
    project_root: Path = field(default_factory=Path.cwd)


# Commands waiting longer than this are dropped rather than played late.
JOB_MAX_WAIT = 25.0
JOB_QUEUE_SIZE = 3
# Pause between two commands, and the minimum gap between any two edits.
JOB_GAP = 0.8
SEND_GAP = 0.3

Job = Callable[[Callable[[], bool]], Awaitable[Any]]


class LiveHub:
    def __init__(self, config: HubConfig):
        self.config = config
        self.banner = BannerBot(config.bot)
        self.smack = SmackTalker(config.smack)
        self.logger: ChatLogger | None = None
        self._self_puuid: str | None = None
        self._api = None
        self._henrik: HenrikClient | None = None
        self._teammates: set[str] = set()
        self._seen_ids: set[str] = set()
        self._status = HubStatus(
            dry_run=config.bot.dry_run,
            chat_target=config.bot.target_chat,
        )
        self._reply_cid: str | None = None
        self._match_all_cid: str = ""
        self._match_team_cid: str = ""
        self._match_token: str = ""
        self._xmpp: MatchMucClient | None = None
        self._xmpp_lock = asyncio.Lock()
        # Riot silently drops messages when chat is flooded; rate-limit commands.
        self._gate = CommandGate(per_user=config.cooldown_user, global_gap=config.cooldown_global)
        self._local_client: LocalRiotClient | None = None
        self._xmpp_fail_until: float = 0.0
        self._muc_token_blocked: bool = False
        # Commands play one at a time from this queue, so reading chat never
        # waits on an animation. Created in run() on the hub's event loop.
        self._jobs: asyncio.Queue | None = None
        self._last_send = 0.0

    def _status_path(self) -> Path:
        return self.config.project_root / "logs" / "hub-status.json"

    def _publish(self, **fields: Any) -> None:
        for k, v in fields.items():
            setattr(self._status, k, v)
        self._status.dry_run = self.config.bot.dry_run
        self._status.chat_target = self.config.bot.target_chat
        self._status.write(self._status_path())

    def _target_muc(self) -> str:
        target = self.config.bot.target_chat
        if target == "team":
            return self._match_team_cid or self._match_all_cid
        if target == "party":
            return ""
        return self._match_all_cid or self._match_team_cid

    def _refresh_teammates(self) -> None:
        if self._api is None or not self._self_puuid:
            return
        try:
            roster = self._api.match_roster()
        except Exception:
            return
        my_team = None
        for row in roster:
            if row.get("puuid") == self._self_puuid:
                my_team = row.get("team")
                break
        if my_team is None:
            return
        self._teammates = {
            str(r["puuid"])
            for r in roster
            if r.get("team") == my_team and r.get("puuid")
        }

    def _resolve_muc_token(self) -> str:
        """Return the room's chat token, or "" if Riot refused to issue one.

        TeamMatchToken is not a chat-room password: joining with it always
        fails with a confusing MUC bad-request, so never fall back to it.
        """
        if self._api is None or not self._status.match_id:
            return ""
        kind = (
            "allchatmuctoken"
            if self.config.bot.target_chat != "team"
            else "teamchatmuctoken"
        )
        try:
            raw = self._api.remote_request(
                "GET",
                f"{self._api.glz}/core-game/v1/matches/{self._status.match_id}/{kind}",
            )
            if isinstance(raw, dict) and raw.get("Token"):
                return str(raw["Token"])
            reason = f"no Token in response: {str(raw)[:120]}"
        except Exception as exc:
            reason = str(exc)
        print(
            f"[hub] Riot refused the {kind} for this match ({reason[:200]}). "
            "The bot can't join this chat room; not retrying with TeamMatchToken."
        )
        return ""

    async def _ensure_xmpp(self, muc: str) -> MatchMucClient | None:
        if not muc:
            return None
        if self._muc_token_blocked:
            return None
        now = asyncio.get_running_loop().time()
        if now < self._xmpp_fail_until:
            return None
        async with self._xmpp_lock:
            if self._xmpp and self._xmpp.joined_muc == muc:
                return self._xmpp
            if self._xmpp:
                await self._xmpp.close()
                self._xmpp = None
            token = self._resolve_muc_token()
            if not token:
                self._muc_token_blocked = True
                self._publish(
                    chat_ready=False,
                    hint=f"Riot won't issue a {self.config.bot.target_chat} chat token for this account",
                    last_error="chat room token request refused by Riot (glz)",
                )
                return None
            try:
                print(f"[hub] XMPP join {muc}")
                # Hint NA1/BR1/… from MUC host so PAS carries desired.affinity.
                hint = None
                if "@" in muc:
                    host = muc.split("@", 1)[1]
                    parts = host.split(".")
                    if len(parts) >= 2 and parts[1]:
                        hint = parts[1]
                creds = load_xmpp_creds(read_lockfile(), chat_hint=hint)
                self._xmpp = MatchMucClient(creds)
                try:
                    await self._xmpp.connect()
                    await self._xmpp.authenticate()
                    await self._xmpp.join_muc(muc, token)
                except Exception:
                    await self._xmpp.close()
                    self._xmpp = None
                    raise
                print("[hub] XMPP match chat ready")
                self._xmpp_fail_until = 0.0
                self._muc_token_blocked = False
                return self._xmpp
            except Exception as exc:
                print(f"[hub] XMPP join failed: {exc}")
                self._xmpp_fail_until = now + 15.0
                err = str(exc).lower()
                if any(
                    k in err
                    for k in (
                        "bad-request",
                        "not-authorized",
                        "forbidden",
                        "muc join",
                    )
                ):
                    self._muc_token_blocked = True
                    self._publish(
                        chat_ready=False,
                        hint="riot chat token broken — all/team join rejected",
                        last_error=str(exc)[:240],
                    )
                else:
                    self._publish(last_error=f"xmpp: {exc}")
                return None

    def _proxy_status(self) -> dict[str, Any] | None:
        path = self.config.log_dir / "proxy-status.json"
        if not path.is_file():
            return None
        try:
            import json as _json

            data = _json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("control_url"):
                return data
        except Exception:
            return None
        return None

    async def _send_via_proxy(
        self,
        text: str,
        *,
        msg_id: str | None = None,
        muc_override: str | None = None,
    ) -> str | None:
        st = self._proxy_status()
        if not st or not st.get("xmpp_connected"):
            return None
        target = self.config.bot.target_chat
        muc = muc_override or (
            st.get("team_muc")
            if target == "team"
            else st.get("party_muc")
            if target == "party"
            else st.get("all_muc")
        )
        if not muc:
            return None
        # Strip federated relay suffix if an older status file still has it.
        if muc.lower().count(".pvp.net") > 1:
            muc = muc[: muc.lower().index(".pvp.net") + len(".pvp.net")]
        import json as _json
        import urllib3 as _u3

        url = f"{st['control_url']}/_bot/send"
        payload: dict[str, Any] = {"channel": target, "muc": muc, "text": text}
        if msg_id:
            payload["msg_id"] = msg_id

        def _post() -> dict[str, Any]:
            http = _u3.PoolManager()
            resp = http.request(
                "POST",
                url,
                body=_json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                timeout=_u3.Timeout(connect=1.5, read=3.0),
            )
            return _json.loads(resp.data.decode("utf-8"))

        res = await asyncio.to_thread(_post)
        if res.get("ok"):
            mid = str(res.get("id") or msg_id or "")
            print(f"[hub][proxy:{target}] id={mid} {text.split(chr(10))[0][:48]}")
            return mid
        raise RuntimeError(f"proxy send failed: {res.get('error')}")

    async def _send_game(
        self,
        text: str,
        *,
        mid: str | None = None,
        muc_override: str | None = None,
    ) -> str | None:
        """Send only to configured all/team match chat — never whispers."""
        wait = SEND_GAP - (time.monotonic() - self._last_send)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_send = time.monotonic()
        muc = muc_override or self._target_muc()
        local = self._local_client
        cid = None
        if local is not None:
            cid = local.find_game_chat_cid(self.config.bot.target_chat)
            if not cid and self._reply_cid and _is_game_target_cid(
                self._reply_cid, self.config.bot.target_chat
            ):
                cid = self._reply_cid

        if self.config.bot.dry_run:
            print(f"[hub DRY][{cid or muc or 'proxy'}] {text}")
            return mid

        try:
            got = await self._send_via_proxy(
                text, msg_id=mid, muc_override=muc_override
            )
            if got is not None:
                return got
        except Exception as exc:
            print(f"[hub] proxy send failed: {exc}")

        if cid and local is not None:
            resp = local.send_chat(cid, text, mid=mid)
            print(f"[hub][local:{cid}] {text.split(chr(10))[0][:48]}")
            msgs = (resp or {}).get("messages") or []
            return str(msgs[0].get("mid") or mid or "") if msgs else mid

        if not muc:
            raise RuntimeError("No all/team match chat target (launch via proxy)")

        xmpp = await self._ensure_xmpp(muc)
        if not xmpp:
            raise RuntimeError("Match chat not joined (proxy + local + XMPP unavailable)")
        await xmpp.send_groupchat(text, muc)
        print(f"[hub][xmpp:{muc}] {text.split(chr(10))[0][:48]}")
        return mid

    def _probe_match_chat(self, client: LocalRiotClient) -> None:
        match_id = ""
        phase = ""
        hint = ""
        cid = client.find_game_chat_cid(self.config.bot.target_chat)

        if self._api is not None:
            try:
                match = self._api.current_match()
            except Exception:
                match = None
            if match:
                match_id = str(match.get("MatchID") or "")
                if match_id and match_id != self._status.match_id:
                    # New match → clear sticky join failures from previous game.
                    self._muc_token_blocked = False
                    self._xmpp_fail_until = 0.0
                    if self._xmpp:
                        # close lazily on next ensure
                        pass
                phase = str(match.get("State") or "IN_MATCH")
                self._match_all_cid = str(match.get("AllMUCName") or "")
                self._match_team_cid = str(match.get("TeamMUCName") or "")
                self._match_token = str(match.get("TeamMatchToken") or "")
                want = self._target_muc()
                if want and not cid:
                    client.try_join_muc(want, self._match_token)
                    cid = client.find_game_chat_cid(self.config.bot.target_chat)
                if cid:
                    hint = f"listening on {self.config.bot.target_chat} chat"
                elif self._muc_token_blocked:
                    hint = "launch via proxy for all/team API chat"
                elif want:
                    hint = f"joining {self.config.bot.target_chat} chat…"
                else:
                    hint = "in match, waiting for all/team chat"
            else:
                phase = "NO_MATCH"
                self._match_all_cid = ""
                self._match_team_cid = ""
                self._match_token = ""
                self._muc_token_blocked = False
                self._xmpp_fail_until = 0.0
                if not cid:
                    hint = "not in a match"
        elif not cid:
            hint = "waiting for match chat"

        # Only keep all/team/party cids — never friend DMs.
        if cid and _is_game_target_cid(cid, self.config.bot.target_chat):
            self._reply_cid = cid
        elif self._reply_cid and not _is_game_target_cid(
            self._reply_cid, self.config.bot.target_chat
        ):
            self._reply_cid = None

        xmpp_ready = bool(self._xmpp and self._xmpp.joined_muc)
        pst = self._proxy_status()
        proxy_muc = ""
        if pst and pst.get("xmpp_connected"):
            t = self.config.bot.target_chat
            proxy_muc = str(
                pst.get("team_muc")
                if t == "team"
                else pst.get("party_muc")
                if t == "party"
                else pst.get("all_muc")
                or ""
            )
        proxy_ready = bool(proxy_muc)
        ready = proxy_ready or bool(self._reply_cid) or xmpp_ready
        if ready:
            if proxy_ready:
                via = "proxy"
            elif self._reply_cid:
                via = "client"
            else:
                via = "xmpp"
            hint = f"{self.config.bot.target_chat} chat ready ({via})"
        elif self._target_muc():
            hint = hint or f"attaching {self.config.bot.target_chat} chat…"

        self._publish(
            match_id=match_id,
            valorant_phase=phase or self._status.valorant_phase,
            chat_ready=ready,
            chat_cid=proxy_muc or self._reply_cid or self._target_muc() or "",
            hint=hint or self._status.hint,
            last_error="",
        )

    async def _status_loop(self, client: LocalRiotClient, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                self._probe_match_chat(client)
                # If local client still missing match chat, join over XMPP.
                if (
                    not self._reply_cid
                    and self._target_muc()
                    and not (self._xmpp and self._xmpp.joined_muc)
                ):
                    xmpp = await self._ensure_xmpp(self._target_muc())
                    if xmpp:
                        self._publish(
                            chat_ready=True,
                            chat_cid=self._target_muc(),
                            hint=f"{self.config.bot.target_chat} chat ready (xmpp)",
                            last_error="",
                        )
            except Exception as exc:
                self._publish(last_error=str(exc))
            try:
                await asyncio.wait_for(stop.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                pass

    async def run(self) -> None:
        if not self.config.bot.live_enabled:
            raise RuntimeError("Set [live] enabled = true in config.toml")

        write_pid(self.config.project_root)
        self._publish(
            riot_lockfile=False,
            riot_session=False,
            last_event="starting",
            hint="connecting…",
        )

        try:
            auth = read_lockfile()
        except Exception as exc:
            self._publish(last_error=str(exc), hint="riot lockfile missing")
            raise

        client = LocalRiotClient(auth)
        self._local_client = client
        self._publish(riot_lockfile=True, last_event="lockfile ok")

        session = client.get_session()
        self._self_puuid = session.get("puuid") or session.get("subject")
        self.banner._self_puuid = self._self_puuid
        self._publish(
            riot_session=True,
            game_name=str(session.get("game_name") or ""),
            game_tag=str(session.get("game_tag") or ""),
        )

        if self.config.commands_enabled:
            try:
                from .remote_api import ValorantAPI

                self._api = ValorantAPI(auth)
                self._api.bootstrap()
                print(
                    f"[hub] riot remote ok  region={self._api.bundle.region} "
                    f"shard={self._api.bundle.shard}"
                )
                self._refresh_teammates()
            except Exception as exc:
                print(f"[hub] riot remote bootstrap skipped: {exc}")
                self._api = None

        try:
            self._henrik = HenrikClient.from_env(
                env_var=self.config.henrik_env,
                region=self.config.henrik_region,
                key=self.config.henrik_api_key or None,
            )
            print(f"[hub] HenrikDev ok  region={self._henrik.region}")
        except Exception as exc:
            self._henrik = None
            print(f"[hub] HenrikDev skipped: {exc}")

        if self.config.log_enabled:
            log_dir = self.config.log_dir
            if not log_dir.is_absolute():
                log_dir = self.config.project_root / log_dir
            self.logger = ChatLogger(log_dir)
            print(f"[hub] logging → {self.logger.txt_path}")

        # Riot answers 503 until its chat connects (login/loading); _status_loop retries.
        try:
            self._probe_match_chat(client)
        except Exception as exc:
            print(f"[hub] chat not ready yet, will retry: {exc}")
            self._publish(last_error=str(exc), hint="waiting for Riot chat…")
        print(
            f"[hub] live dry_run={self.config.bot.dry_run} "
            f"chat_ready={self._status.chat_ready} cid={self._status.chat_cid or '-'}"
        )
        print(f"[hub] hint: {self._status.hint}")
        print(
            "[hub] teammates can type `;banner hi` — replies go to configured all/team chat"
        )

        stop = asyncio.Event()
        probe_task = asyncio.create_task(self._status_loop(client, stop))

        async def on_msg(msg: dict[str, Any]) -> None:
            try:
                await self._handle_msg(msg, client)
            except Exception as exc:
                print(f"[hub] message handler error: {exc}")
                self._publish(last_error=str(exc), last_event="handler error")

        proxy_poll_task = asyncio.create_task(self._proxy_event_loop(on_msg, stop))
        self._jobs = asyncio.Queue(maxsize=JOB_QUEUE_SIZE)
        worker_task = asyncio.create_task(self._job_worker(stop))

        try:
            self._publish(last_event="websocket listening")
            failures = 0
            while not stop.is_set():
                started = time.monotonic()
                try:
                    await watch_chat_messages(auth, on_msg, stop_event=stop)
                except Exception as exc:
                    # the Riot Client drops this socket now and then; reconnect
                    if time.monotonic() - started > 60:
                        failures = 0
                    failures += 1
                    if failures > 10:
                        raise
                    print(f"[hub] chat connection lost ({exc}); reconnecting")
                    await asyncio.sleep(min(2.0 * failures, 10.0))
                    continue
                if not stop.is_set():
                    print("[hub] chat connection closed; reconnecting")
                    await asyncio.sleep(2.0)
        finally:
            stop.set()
            probe_task.cancel()
            proxy_poll_task.cancel()
            worker_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await probe_task
            with contextlib.suppress(asyncio.CancelledError):
                await proxy_poll_task
            if self._xmpp:
                await self._xmpp.close()
                self._xmpp = None
            if self.logger:
                self.logger.close()
                print(f"[hub] wrote {self.logger.count} messages")
            clear_status(self.config.project_root)
            print("[hub] stopped")

    async def _proxy_event_loop(
        self,
        on_msg,
        stop: asyncio.Event,
    ) -> None:
        """Poll local XMPP proxy for live match chat stanzas (both self & others)."""
        import json as _json
        import urllib3 as _u3

        http = _u3.PoolManager()
        since = 0
        last_url = ""

        while not stop.is_set():
            st = self._proxy_status()
            url = str((st or {}).get("control_url") or "")
            if not url or not (st or {}).get("xmpp_connected"):
                await asyncio.sleep(0.8)
                continue
            if url != last_url:
                last_url = url
                since = -1  # skip what the proxy saw before we connected

            def _fetch(u: str, s: int) -> dict[str, Any] | None:
                try:
                    resp = http.request(
                        "GET",
                        f"{u}/_bot/events?since={s}",
                        timeout=_u3.Timeout(connect=0.8, read=1.5),
                    )
                    if resp.status == 200:
                        return _json.loads(resp.data.decode("utf-8"))
                except Exception:
                    return None
                return None

            data = await asyncio.to_thread(_fetch, url, max(since, 0))
            if since < 0:
                # old chat would replay commands that already ran
                if data:
                    since = int(data.get("latest") or 0)
                await asyncio.sleep(0.25)
                continue
            if data and isinstance(data.get("events"), list):
                for ev in data["events"]:
                    seq = int(ev.get("seq") or 0)
                    if seq > since:
                        since = seq
                    if ev.get("is_self") and self._self_puuid and not ev.get("puuid"):
                        ev["puuid"] = self._self_puuid
                    await on_msg(ev)
            await asyncio.sleep(0.25)

    def _enqueue(self, label: str, job: Job) -> None:
        if self._jobs is None:
            return
        if self._jobs.full():
            print(f"[hub] {label} skipped (queue full)")
            return
        self._jobs.put_nowait((time.monotonic(), label, job))

    async def _job_worker(self, stop: asyncio.Event) -> None:
        assert self._jobs is not None
        jobs = self._jobs
        while not stop.is_set():
            queued_at, label, job = await jobs.get()
            if time.monotonic() - queued_at > JOB_MAX_WAIT:
                print(f"[hub] {label} dropped (waited too long)")
                continue
            self._publish(last_event=label)
            try:
                # a waiting command fast-forwards the current one
                await job(lambda: not jobs.empty())
            except Exception as exc:
                print(f"[hub] {label} failed: {exc}")
                self._publish(last_error=str(exc), last_event=f"{label} failed")
            await asyncio.sleep(JOB_GAP)

    async def _handle_msg(self, msg: dict[str, Any], client: LocalRiotClient) -> None:
        mid = str(msg.get("id") or msg.get("mid") or "")
        if mid:
            if mid in self._seen_ids:
                return
            self._seen_ids.add(mid)
            if len(self._seen_ids) > 8000:
                self._seen_ids = set(list(self._seen_ids)[-3000:])

        if self.logger:
            if self.logger.log(msg):
                name = msg.get("game_name") or msg.get("name") or "?"
                print(f"[chat] {name}: {msg.get('body')}")

        body = str(msg.get("body") or "")
        msg_cid = str(msg.get("cid") or "")

        # Triggers only from match (all/team) or party — never friend DMs.
        target = self.config.bot.target_chat
        if target == "party":
            allowed = _is_party_cid(msg_cid)
        else:
            allowed = _is_match_cid(msg_cid)
        if not allowed:
            if self.banner.parse_command(body):
                print(
                    f"[hub] ignoring ;banner outside all/team "
                    f"(from {msg_cid or 'dm'})"
                )
            return

        if msg_cid and _is_match_cid(msg_cid):
            # Prefer the configured all/team room when both exist.
            preferred = self._target_muc()
            self._reply_cid = preferred if preferred else msg_cid
            self._publish(
                chat_ready=True,
                chat_cid=self._reply_cid,
                hint=f"{target} chat ready (client)",
                last_event=f"chat from {sender_label(msg)}",
            )

        if not allow_trigger(
            msg,
            mode=self.config.allow_triggers_from,
            self_puuid=self._self_puuid,
            teammate_puuids=self._teammates,
        ):
            return

        who = sender_label(msg)
        is_self = bool(msg.get("is_self")) or (
            bool(self._self_puuid) and str(msg.get("puuid") or "") == self._self_puuid
        )
        reply_muc = msg_cid if _is_match_cid(msg_cid) else None

        async def send_fn(text: str, edit_mid: str | None = None) -> str | None:
            return await self._send_game(
                text, mid=edit_mid, muc_override=reply_muc
            )

        if self.config.banner_enabled:
            eff = parse_effect_command(body, self.config.disabled_commands)
            if eff is not None:
                cmd, arg = eff
                # If the user running the bot issued the command, edit their own
                # message in place so chat stays clean; otherwise reply in
                # a fresh message!
                initial_mid = mid if (is_self and mid) else None
                print(
                    f"[hub] effect {cmd} by {who} (self_edit={bool(initial_mid)}) → {arg!r}"
                )
                if not self._gate.allow(who, exempt=is_self):
                    print(f"[hub] {cmd} from {who} skipped (cooldown)")
                    return
                self._enqueue(
                    f"{cmd} from {who}",
                    lambda skip, cmd=cmd, arg=arg, initial_mid=initial_mid: play_effect(
                        cmd, arg, send_fn, initial_mid=initial_mid,
                        disabled=self.config.disabled_commands,
                        loops=self.config.loops, skip=skip,
                    ),
                )
                return

            text = self.banner.parse_command(body)
            if text and "banner" not in self.config.disabled_commands:
                initial_mid = mid if (is_self and mid) else None
                print(
                    f"[hub] ;banner by {who} (self_edit={bool(initial_mid)}) → {text!r}"
                )
                if not self._gate.allow(who, exempt=is_self):
                    print(f"[hub] ;banner from {who} skipped (cooldown)")
                    return
                self._enqueue(
                    f";banner from {who}",
                    lambda skip, text=text, initial_mid=initial_mid: play_led_marquee_banner(
                        text, send_fn, speed=self.config.banner_speed,
                        initial_mid=initial_mid, skip=skip,
                    ),
                )
                return

        if self.config.commands_enabled and is_stats_command(body, self.config.disabled_commands):
            loop = asyncio.get_running_loop()

            def send_line(t: str) -> None:
                asyncio.run_coroutine_threadsafe(
                    self._send_game(t, muc_override=reply_muc), loop
                )

            if not self._gate.allow(who, exempt=is_self):
                return
            sender_puuid = str(msg.get("puuid") or "")

            def no_key(name: str) -> None:
                loop.call_soon_threadsafe(
                    lambda: self._publish(key_needed_at=time.time(), last_event=f";{name} needs a HenrikDev key")
                )

            async def stats_job(_skip) -> None:
                # HenrikDev calls block, so run them off the event loop.
                await asyncio.to_thread(
                    try_chat_command,
                    body,
                    api=self._api,
                    send=send_line,
                    henrik=self._henrik,
                    sender_puuid=sender_puuid,
                    disabled=self.config.disabled_commands,
                    on_no_key=no_key,
                )

            print(f"[hub] command from {who}: {body}")
            self._enqueue(f"{body.split()[0]} from {who}", stats_job)
            return

        if self.smack.should_reply(msg, self._self_puuid):
            enemy = msg.get("game_name") or msg.get("name") or "enemy"
            line = self.smack.generate(body, str(enemy))
            await self._send_game(line)
            self.smack.mark_sent()


def print_roster_table(roster: list[dict[str, Any]]) -> None:
    if not roster:
        print("No active coregame match (sit in a live round, not menus).")
        return
    print(f"Match {roster[0].get('match_id')}  map={roster[0].get('map_id')}")
    print(f"{'Team':<6} {'Name':<22} {'Lvl':>4} {'Rank':<22}")
    print("-" * 60)
    for row in sorted(roster, key=lambda r: (str(r.get("team")), str(r.get("display")))):
        print(
            f"{str(row.get('team') or '?'):<6} "
            f"{str(row.get('display') or '?'):<22} "
            f"{str(row.get('account_level') or '?'):>4} "
            f"{str(row.get('rank') or '?'):<22}"
        )
