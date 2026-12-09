"""Client for the HenrikDev Valorant API.

Docs: https://docs.henrikdev.xyz
Keys:  https://api.henrikdev.xyz/dashboard/
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
import time
from dataclasses import dataclass, field
from typing import Any


DEFAULT_BASE = "https://api.henrikdev.xyz"


@dataclass
class HenrikClient:
    api_key: str
    region: str = "na"
    base_url: str = DEFAULT_BASE
    cache_ttl: float = 90.0  # keeps teammates' repeat lookups inside the rate limit
    _cache: dict[str, tuple[float, dict[str, Any]]] = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(
        cls,
        *,
        env_var: str = "HENRIKDEV_API_KEY",
        region: str = "na",
        key: str | None = None,
    ) -> "HenrikClient":
        api_key = (key or os.environ.get(env_var) or "").strip()
        if not api_key:
            raise RuntimeError(
                f"HenrikDev API key missing. Set {env_var} or [henrik].api_key in config. "
                "Create one at https://api.henrikdev.xyz/dashboard/"
            )
        return cls(api_key=api_key, region=region)

    def _get(self, path: str) -> dict[str, Any]:
        hit = self._cache.get(path)
        if hit and time.monotonic() - hit[0] < self.cache_ttl:
            return hit[1]
        data = self._fetch(path)
        self._cache[path] = (time.monotonic(), data)
        return data

    def _fetch(self, path: str) -> dict[str, Any]:
        url = self.base_url.rstrip("/") + path
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": self.api_key,
                "Accept": "application/json",
                # Cloudflare blocks empty/python-urllib signatures (Error 1010).
                "User-Agent": (
                    "valorant-chat-bot/0.1 "
                    "(+https://github.com/henrik-3/unofficial-valorant-api; "
                    "compatible; HenrikDev client)"
                ),
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HenrikDev HTTP {exc.code}: {body[:300]}") from exc
        if isinstance(data, dict) and data.get("status") not in (None, 200):
            raise RuntimeError(f"HenrikDev error: {data}")
        return data

    def account(self, name: str, tag: str) -> dict[str, Any]:
        n = urllib.parse.quote(name)
        t = urllib.parse.quote(tag)
        return self._get(f"/valorant/v1/account/{n}/{t}")

    def mmr(self, name: str, tag: str, region: str | None = None) -> dict[str, Any]:
        aff = (region or self.region).lower()
        n = urllib.parse.quote(name)
        t = urllib.parse.quote(tag)
        return self._get(f"/valorant/v2/mmr/{aff}/{n}/{t}")

    def mmr_by_puuid(self, puuid: str, region: str | None = None) -> dict[str, Any]:
        aff = (region or self.region).lower()
        return self._get(f"/valorant/v2/by-puuid/mmr/{aff}/{puuid}")

    def matches(self, name: str, tag: str, region: str | None = None, size: int = 5) -> dict[str, Any]:
        aff = (region or self.region).lower()
        n = urllib.parse.quote(name)
        t = urllib.parse.quote(tag)
        return self._get(f"/valorant/v3/matches/{aff}/{n}/{t}?size={int(size)}")

    def account_by_puuid(self, puuid: str) -> dict[str, Any]:
        return self._get(f"/valorant/v1/by-puuid/account/{puuid}")

    def mmr_v3(self, puuid: str, region: str | None = None, platform: str = "pc") -> dict[str, Any]:
        aff = (region or self.region).lower()
        return self._get(f"/valorant/v3/by-puuid/mmr/{aff}/{platform}/{puuid}")

    def matches_by_puuid(
        self, puuid: str, region: str | None = None, *, size: int = 5, platform: str = "pc"
    ) -> dict[str, Any]:
        aff = (region or self.region).lower()
        return self._get(f"/valorant/v4/by-puuid/matches/{aff}/{platform}/{puuid}?size={int(size)}")

    def resolve_region(self, name: str, tag: str, region: str | None = None) -> str:
        if region:
            return region.lower()
        try:
            acct = self.account(name, tag)
            found = ((acct.get("data") or {}).get("region") or "").lower()
            if found:
                return found
        except Exception:
            pass
        return self.region.lower()

    def summarize_mmr(self, name: str, tag: str, region: str | None = None) -> dict[str, Any]:
        aff = self.resolve_region(name, tag, region)
        raw = self.mmr(name, tag, aff)
        data = raw.get("data") or {}
        cur = data.get("current_data") or {}
        high = data.get("highest_rank") or {}
        rr = cur.get("ranking_in_tier")
        rr_change = cur.get("mmr_change_to_last_game")
        rank = cur.get("currenttierpatched") or "?"
        display = f"{data.get('name') or name}#{data.get('tag') or tag} → {rank}"
        if rr is not None:
            display += f" ({rr} RR)"
        if rr_change is not None:
            display += f" | last {rr_change:+d}"
        display += f" [{aff}]"
        return {
            "name": data.get("name") or name,
            "tag": data.get("tag") or tag,
            "puuid": data.get("puuid"),
            "region": aff,
            "rank": rank,
            "rr": rr,
            "elo": cur.get("elo"),
            "rr_change": rr_change,
            "peak": high.get("patched_tier"),
            "peak_season": high.get("season"),
            "account_level": None,
            "display": display,
            "raw": data,
        }


def parse_riot_id(text: str) -> tuple[str, str] | None:
    """Parse 'Name#TAG' or 'Name TAG' into (name, tag)."""
    text = (text or "").strip().lstrip("@")
    if "#" in text:
        name, tag = text.split("#", 1)
        name, tag = name.strip(), tag.strip()
        if name and tag:
            return name, tag
    parts = text.split()
    if len(parts) == 2:
        return parts[0], parts[1]
    return None