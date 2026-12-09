"""Command listener: ;banner <text> → ASCII LED banner into chat."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from .animator import (
    ScrollConfig,
    frames_for_text,
    iter_scroll_frames,
    join_frame,
    max_row_width,
    pack_rows,
)
from .font import render_banner
from .riot_client import LocalRiotClient, read_lockfile, watch_chat_messages

AnimationMode = Literal["static", "scroll-spam", "scroll-edit"]

# Valorant chat rejects very long bodies; 100 is the widely observed safe cap.
DEFAULT_MAX_MESSAGE_CHARS = 100


@dataclass
class BotConfig:
    command_prefix: str = ";banner"
    target_chat: str = "all"
    animation_mode: AnimationMode = "static"
    viewport_width: int = 28
    fps: float = 8.0
    loops: int = 2
    line_delay_ms: int = 40
    fill: str = "█"
    empty: str = "░"
    live_enabled: bool = False
    dry_run: bool = False
    allow_message_edit: bool = False
    max_message_chars: int = DEFAULT_MAX_MESSAGE_CHARS


COMMAND_RE = re.compile(r"^\s*;banner\s+(.+?)\s*$", re.IGNORECASE | re.DOTALL)


@dataclass
class BannerBot:
    config: BotConfig = field(default_factory=BotConfig)
    _busy: bool = False
    _self_puuid: str | None = None
    _seen_ids: set[str] = field(default_factory=set)

    def parse_command(self, body: str) -> str | None:
        m = COMMAND_RE.match(body or "")
        if not m:
            return None
        text = m.group(1).strip()
        return text or None

    def render_static(self, text: str) -> list[str]:
        return render_banner(text, fill=self.config.fill, empty=self.config.empty)

    def render_frames(self, text: str) -> list[list[str]]:
        return frames_for_text(
            text,
            fill=self.config.fill,
            empty=self.config.empty,
            viewport_width=self.config.viewport_width,
            loops=self.config.loops,
        )

    async def handle_text(
        self,
        text: str,
        client: LocalRiotClient | None = None,
        cid: str | None = None,
        *,
        send_fn=None,
    ) -> None:
        if self._busy:
            print("[bot] busy — ignoring overlapping ;banner")
            return
        self._busy = True
        try:
            mode = self.config.animation_mode
            print(f"[bot] ;banner {text!r}  mode={mode}")

            if mode == "static":
                rows = self.render_static(text)
                await self._emit_rows(rows, client, cid, send_fn=send_fn)
            elif mode == "scroll-spam":
                frames = self.render_frames(text)
                delay = 1.0 / max(self.config.fps, 0.1)
                for frame in frames:
                    await self._emit_rows(
                        frame, client, cid, as_single=True, send_fn=send_fn
                    )
                    await asyncio.sleep(delay)
            elif mode == "scroll-edit":
                await self._scroll_edit(text, client, cid, send_fn=send_fn)
            else:
                raise ValueError(f"Unknown animation_mode: {mode}")
        finally:
            self._busy = False

    async def _emit_rows(
        self,
        rows: list[str],
        client: LocalRiotClient | None,
        cid: str | None,
        *,
        as_single: bool = False,
        mids: list[str] | None = None,
        send_fn=None,
    ) -> list[str]:
        """Send rows to chat (or dry-run print). Returns message mids when available."""
        width = max_row_width(rows)
        limit = max(self.config.max_message_chars, width)  # at least one full glyph row
        if as_single:
            payloads = pack_rows(rows, max_chars=limit)
        else:
            # Still pack consecutive rows when they fit — never 1-msg-per-line by default.
            payloads = pack_rows(rows, max_chars=limit)

        if len(payloads) == 1 and len(rows) > 1:
            print(
                f"[bot] packed {len(rows)} lines (width={width}) → 1 message "
                f"({len(payloads[0])} chars, cap={limit})"
            )
        elif len(payloads) < len(rows):
            print(
                f"[bot] packed {len(rows)} lines (width={width}) → {len(payloads)} messages "
                f"(cap={limit})"
            )

        out_mids: list[str] = []
        for i, payload in enumerate(payloads):
            mid = mids[i] if mids and i < len(mids) else None
            got = await self._send_one(payload, client, cid, mid=mid, send_fn=send_fn)
            out_mids.extend(got)
            if i + 1 < len(payloads):
                await asyncio.sleep(self.config.line_delay_ms / 1000.0)
        return out_mids

    async def _send_one(
        self,
        message: str,
        client: LocalRiotClient | None,
        cid: str | None,
        *,
        mid: str | None = None,
        send_fn=None,
    ) -> list[str]:
        if self.config.dry_run or not self.config.live_enabled:
            tag = "DRY"
            if mid:
                tag += f" edit:{mid[:8]}"
            for line in message.split("\n"):
                print(f"  [{tag}] {line}")
            return [mid] if mid else []

        if send_fn is not None:
            try:
                result = send_fn(message, mid)
            except TypeError:
                result = send_fn(message)
            if asyncio.iscoroutine(result):
                result = await result
            if isinstance(result, str) and result:
                return [result]
            return [mid] if mid else []

        if client is None:
            raise RuntimeError("No chat client for send")
        assert cid is not None
        resp = client.send_chat(cid, message, mid=mid)
        messages = (resp or {}).get("messages") or []
        return [m.get("mid") for m in messages if m.get("mid")]

    async def _scroll_edit(
        self,
        text: str,
        client: LocalRiotClient | None,
        cid: str | None,
        *,
        send_fn=None,
    ) -> None:
        rows = self.render_static(text)
        cfg = ScrollConfig(
            viewport_width=self.config.viewport_width,
            loops=self.config.loops,
            pad_char=self.config.empty,
        )
        frames = list(iter_scroll_frames(rows, cfg))
        if not frames:
            return
        # Seed: send first frame and capture message IDs for in-place editing.
        mids = await self._emit_rows(
            frames[0], client, cid, as_single=False, send_fn=send_fn
        )
        delay = 1.0 / max(self.config.fps, 0.1)
        if not mids and not self.config.dry_run:
            print("[bot] warning: no mids returned; falling back to spam frames")
            for frame in frames[1:]:
                await self._emit_rows(
                    frame, client, cid, as_single=False, send_fn=send_fn
                )
                await asyncio.sleep(delay)
            return

        for frame in frames[1:]:
            await asyncio.sleep(delay)
            await self._emit_rows(
                frame,
                client,
                cid,
                as_single=False,
                mids=mids or None,
                send_fn=send_fn,
            )

    async def on_chat_message(
        self,
        msg: dict[str, Any],
        client: LocalRiotClient,
        cid: str,
    ) -> None:
        mid = str(msg.get("id") or msg.get("mid") or "")
        if mid and mid in self._seen_ids:
            return
        if mid:
            self._seen_ids.add(mid)
            if len(self._seen_ids) > 5000:
                self._seen_ids = set(list(self._seen_ids)[-2000:])

        body = str(msg.get("body") or "")
        text = self.parse_command(body)
        if text is None:
            return

        # Avoid reacting to our own command echo loops if we ever type it.
        puuid = msg.get("puuid")
        if self._self_puuid and puuid == self._self_puuid and body.lower().startswith(
            self.config.command_prefix.lower()
        ):
            # Still allow self-trigger — teammates trigger it; self is fine for testing.
            pass

        await self.handle_text(text, client, cid)

    async def run_live(self) -> None:
        if not self.config.live_enabled:
            raise RuntimeError("live.enabled is false — use demo mode or set live.enabled=true")

        auth = read_lockfile()
        client = LocalRiotClient(auth)
        session = client.get_session()
        self._self_puuid = session.get("puuid") or session.get("subject")
        cid = client.resolve_cid(self.config.target_chat)
        print(f"[live] connected  port={auth.port}  cid={cid}  dry_run={self.config.dry_run}")
        print(f"[live] listening for `{self.config.command_prefix} <text>` …")

        async def _handler(msg: dict[str, Any]) -> None:
            await self.on_chat_message(msg, client, cid)

        await watch_chat_messages(auth, _handler)


def load_config_toml(path: str) -> BotConfig:
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore

    with open(path, "rb") as f:
        raw = tomllib.load(f)

    bot = raw.get("bot", {})
    live = raw.get("live", {})
    font = raw.get("font", {})
    return BotConfig(
        command_prefix=bot.get("command_prefix", ";banner"),
        target_chat=bot.get("target_chat", "all"),
        animation_mode=bot.get("animation_mode", "static"),
        viewport_width=int(bot.get("viewport_width", 28)),
        fps=float(bot.get("fps", 8)),
        loops=int(bot.get("loops", 2)),
        line_delay_ms=int(bot.get("line_delay_ms", 40)),
        fill=font.get("fill", "█"),
        empty=font.get("empty", "░"),
        live_enabled=bool(live.get("enabled", False)),
        dry_run=bool(live.get("dry_run", False)),
        allow_message_edit=bool(live.get("allow_message_edit", False)),
    )