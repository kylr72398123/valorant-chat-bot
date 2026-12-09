"""Append-only chat logger → .jsonl + human-readable .txt."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@dataclass
class ChatLogger:
    directory: Path
    session_name: str | None = None
    _jsonl: TextIO | None = None
    _txt: TextIO | None = None
    _seen: set[str] = field(default_factory=set)
    count: int = 0

    def __post_init__(self) -> None:
        self.directory = Path(self.directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        base = self.session_name or f"chat_{stamp}"
        self.jsonl_path = self.directory / f"{base}.jsonl"
        self.txt_path = self.directory / f"{base}.txt"
        self._jsonl = self.jsonl_path.open("a", encoding="utf-8")
        self._txt = self.txt_path.open("a", encoding="utf-8")
        self._seen = set()
        header = f"# chat log started {_utc_iso()}\n"
        self._txt.write(header)
        self._txt.flush()

    def close(self) -> None:
        if self._jsonl:
            self._jsonl.close()
            self._jsonl = None
        if self._txt:
            self._txt.close()
            self._txt = None

    def __enter__(self) -> "ChatLogger":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def log(self, msg: dict[str, Any]) -> bool:
        """Return True if a new message was written."""
        mid = str(msg.get("id") or msg.get("mid") or "")
        if mid and mid in self._seen:
            return False
        if mid:
            self._seen.add(mid)
            if len(self._seen) > 8000:
                self._seen = set(list(self._seen)[-3000:])

        record = {
            "ts": _utc_iso(),
            "id": msg.get("id"),
            "mid": msg.get("mid"),
            "cid": msg.get("cid"),
            "puuid": msg.get("puuid"),
            "name": msg.get("name") or msg.get("game_name"),
            "game_name": msg.get("game_name"),
            "game_tag": msg.get("game_tag"),
            "type": msg.get("type"),
            "body": msg.get("body"),
            "time": msg.get("time"),
        }
        assert self._jsonl and self._txt
        self._jsonl.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._jsonl.flush()

        who = record["game_name"] or record["name"] or "?"
        tag = record["game_tag"]
        identity = f"{who}#{tag}" if tag else str(who)
        channel = _channel_hint(str(record.get("cid") or ""))
        body = str(record.get("body") or "").replace("\n", "\\n")
        line = f"[{record['ts']}] ({channel}) {identity}: {body}\n"
        self._txt.write(line)
        self._txt.flush()
        self.count += 1
        return True


def _channel_hint(cid: str) -> str:
    low = cid.lower()
    if "all" in low:
        return "ALL"
    if "ares-coregame" in low or "team" in low:
        return "TEAM"
    if "party" in low:
        return "PARTY"
    if "@" in cid:
        return "DM"
    return "CHAT"