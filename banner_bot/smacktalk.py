"""Opt-in playful smack-talk generator (templates + optional LLM).

Defaults to dry-run / local templates. Automating chat insults can violate
Riot ToS and get you reported — keep this off unless you accept that risk.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any


# Soft playground lines only — no slurs / threats / personal attacks.
TEMPLATES = [
    "bro that peek was sponsored by blind faith",
    "gps says your crosshair is still loading",
    "we felt that whiff from spawn, respect the commitment",
    "save some bullets for the next round champ",
    "that util usage belongs in a museum — of what not to do",
    "you're not throwing, you're speedrunning free eco rounds",
    "aimlab called, they want their refund",
    "hold W less, hold angles more — radical concept",
    "nice spray pattern, very abstract art",
    "gl next round, maybe unlock the mouse this time",
]

TRIGGER_RE = re.compile(
    r"\b(ez|easy|diff|bot|trash|noob|gg\s*ez|get\s*good|L)\b",
    re.IGNORECASE,
)


@dataclass
class SmackConfig:
    enabled: bool = False
    dry_run: bool = True
    use_llm: bool = False
    api_key_env: str = "OPENAI_API_KEY"
    api_base: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    min_interval_sec: float = 20.0
    max_chars: int = 100
    only_all_chat: bool = True
    only_on_trigger: bool = True


@dataclass
class SmackTalker:
    config: SmackConfig = field(default_factory=SmackConfig)
    _last_sent: float = 0.0

    def should_reply(self, msg: dict[str, Any], self_puuid: str | None = None) -> bool:
        if not self.config.enabled:
            return False
        if self_puuid and msg.get("puuid") == self_puuid:
            return False
        cid = str(msg.get("cid") or "").lower()
        if self.config.only_all_chat and "all" not in cid:
            return False
        body = str(msg.get("body") or "")
        if self.config.only_on_trigger and not TRIGGER_RE.search(body):
            return False
        now = time.monotonic()
        if now - self._last_sent < self.config.min_interval_sec:
            return False
        return True

    def generate(self, enemy_line: str, enemy_name: str = "enemy") -> str:
        if self.config.use_llm:
            key = os.environ.get(self.config.api_key_env, "")
            if key:
                try:
                    return self._llm_generate(enemy_line, enemy_name, key)
                except Exception as exc:
                    print(f"[smack] llm failed ({exc}); falling back to template")
        line = random.choice(TEMPLATES)
        return line[: self.config.max_chars]

    def _llm_generate(self, enemy_line: str, enemy_name: str, api_key: str) -> str:
        url = self.config.api_base.rstrip("/") + "/chat/completions"
        system = (
            "You write one short playful Valorant all-chat clapback. "
            "Max 18 words. PG-13 only: no slurs, no hate, no threats, no doxxing, "
            "no sexual content. Roast the play, not identity. Return plain text only."
        )
        user = f"Enemy ({enemy_name}) said: {enemy_line!r}"
        payload = {
            "model": self.config.model,
            "temperature": 0.9,
            "max_tokens": 60,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
        text = data["choices"][0]["message"]["content"].strip().strip('"')
        return text[: self.config.max_chars]

    def mark_sent(self) -> None:
        self._last_sent = time.monotonic()