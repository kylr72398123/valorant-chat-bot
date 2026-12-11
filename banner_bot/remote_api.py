"""Remote pd/glz Valorant APIs using tokens minted by the local client."""

from __future__ import annotations

import base64
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import urllib3

from .ranks import format_rank, tier_name
from .riot_client import LocalRiotClient, LockfileAuth, read_lockfile

# Works as a generic PC client platform header.
CLIENT_PLATFORM = (
    "ew0KCSJwbGF0Zm9ybVR5cGUiOiAiUEMiLA0KCSJwbGF0Zm9ybU9TIjogIldpbmRvd3MiLA0KCSJw"
    "bGF0Zm9ybU9TVmVyc2lvbiI6ICIxMC4wLjE5MDQyLjEuMjU2LjY0Yml0IiwNCgkicGxhdGZvcm1D"
    "aGlwc2V0IjogIlVua25vd24iDQp9"
)

SHOOTER_LOG = Path(os.environ.get("LOCALAPPDATA", "")) / "VALORANT" / "Saved" / "Logs" / "ShooterGame.log"

REGION_TO_SHARD = {
    "na": "na",
    "latam": "na",
    "br": "na",
    "eu": "eu",
    "ap": "ap",
    "kr": "kr",
    "pbe": "pbe",
}


@dataclass
class AuthBundle:
    access_token: str
    entitlements_token: str
    puuid: str
    region: str
    shard: str
    client_version: str


STATS_TTL = 300
SOCKET_SKIN = "bcef87d6-209b-46c6-8b19-fbe40bd95abc"
SOCKET_CHROMA = "3ad1b2b2-acdb-4524-852f-954a76ddae0a"


class ValorantAPI:
    """Local lockfile + remote player-data / glz game APIs."""

    def __init__(self, auth: LockfileAuth | None = None):
        self.lock = auth or read_lockfile()
        self.local = LocalRiotClient(self.lock)
        self._http = urllib3.PoolManager()
        self.bundle: AuthBundle | None = None

    def _valorant_access_token(self) -> str | None:
        """Prefer valorant-client RSO (same cid the game uses for GLZ)."""

        def _extract(raw: object) -> str | None:
            if not isinstance(raw, dict):
                return None
            tok = (
                ((raw or {}).get("authorization") or {}).get("accessToken") or {}
            ).get("token")
            return str(tok) if tok else None

        try:
            raw = self.local.request(
                "GET", "/rso-auth/v2/authorizations/valorant-client"
            )
            tok = _extract(raw)
            if tok:
                return tok
        except Exception:
            pass
        # Authorization may not exist until requested (common after RC restart).
        try:
            raw = self.local.request(
                "POST",
                "/rso-auth/v2/authorizations",
                {"clientId": "valorant-client"},
            )
            tok = _extract(raw)
            if tok:
                return tok
            raw = self.local.request(
                "GET", "/rso-auth/v2/authorizations/valorant-client"
            )
            return _extract(raw)
        except Exception:
            return None

    def bootstrap(self) -> AuthBundle:
        entitlements = self.local.request("GET", "/entitlements/v1/token")
        # Game GLZ calls use valorant-client; riot-client token often 500s muc endpoints.
        access = self._valorant_access_token() or entitlements["accessToken"]
        ent = entitlements["token"]
        puuid = entitlements["subject"]

        region, shard = self._detect_region_shard()
        version = self._detect_client_version()
        self.bundle = AuthBundle(
            access_token=access,
            entitlements_token=ent,
            puuid=puuid,
            region=region,
            shard=shard,
            client_version=version,
        )
        return self.bundle

    def _ensure(self) -> AuthBundle:
        if self.bundle is None:
            return self.bootstrap()
        return self.bundle

    def _detect_region_shard(self) -> tuple[str, str]:
        # 1) sessions endpoint
        try:
            sessions = self.local.request("GET", "/product-session/v1/external-sessions") or {}
            for _sid, sess in sessions.items():
                if not isinstance(sess, dict):
                    continue
                launch = sess.get("launchConfiguration") or {}
                args = launch.get("arguments") or []
                joined = " ".join(str(a) for a in args)
                m = re.search(r"-ares-deployment=([a-z0-9]+)", joined, re.I)
                if m:
                    region = m.group(1).lower()
                    return region, REGION_TO_SHARD.get(region, region)
        except Exception:
            pass

        # 2) ShooterGame.log
        if SHOOTER_LOG.is_file():
            try:
                text = SHOOTER_LOG.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"https://glz-([a-z0-9]+)-1\.([a-z0-9]+)\.a\.pvp\.net", text)
                if m:
                    return m.group(1).lower(), m.group(2).lower()
            except Exception:
                pass

        # 3) client region endpoint
        try:
            info = self.local.request("GET", "/riotclient/region-locale") or {}
            region = str(info.get("region") or "na").lower()
            return region, REGION_TO_SHARD.get(region, "na")
        except Exception:
            return "na", "na"

    def _detect_client_version(self) -> str:
        """
        GLZ expects the shipping version string (e.g. release-13.11-shipping-8-6022148).
        product-session often returns a hex build id that causes HTTP 500 on muc tokens.
        """
        # 1) ShooterGame.log — same string the game itself sends
        if SHOOTER_LOG.is_file():
            try:
                text = SHOOTER_LOG.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r"CI server version:\s*(\S+)", text)
                if m:
                    return m.group(1).strip()
                m = re.search(r"(release-\d+\.\d+-shipping-\d+-\d+)", text)
                if m:
                    return m.group(1)
            except Exception:
                pass

        # 2) Sessions — only accept shipping-shaped versions, not hex build ids
        try:
            sessions = self.local.request("GET", "/product-session/v1/external-sessions") or {}
            for _sid, sess in sessions.items():
                if not isinstance(sess, dict):
                    continue
                ver = str(sess.get("version") or "").strip()
                if ver.startswith("release-") or "-shipping-" in ver:
                    return ver
        except Exception:
            pass

        # 3) Public versions endpoint as last resort
        try:
            resp = self._http.request(
                "GET",
                "https://valorant-api.com/v1/version",
                timeout=urllib3.Timeout(connect=2.0, read=5.0),
            )
            data = json.loads(resp.data.decode())
            return data["data"]["riotClientVersion"]
        except Exception:
            return "release-0.0.0-0-0"

    def _remote_headers(self) -> dict[str, str]:
        b = self._ensure()
        return {
            "Authorization": f"Bearer {b.access_token}",
            "X-Riot-Entitlements-JWT": b.entitlements_token,
            "X-Riot-ClientPlatform": CLIENT_PLATFORM,
            "X-Riot-ClientVersion": b.client_version,
            "Content-Type": "application/json",
        }

    def remote_request(
        self,
        method: str,
        url: str,
        body: Any | None = None,
    ) -> Any:
        encoded = None if body is None else json.dumps(body).encode()
        for attempt in range(2):
            resp = self._http.request(
                method,
                url,
                body=encoded,
                headers=self._remote_headers(),
                timeout=urllib3.Timeout(connect=3.0, read=10.0),
            )
            if resp.status != 429 or attempt:
                break
            try:
                wait = float(resp.headers.get("Retry-After") or 2)
            except ValueError:
                wait = 2.0
            time.sleep(min(max(wait, 0.5), 5.0))
        if resp.status >= 400:
            raise RuntimeError(
                f"Remote API {method} {url} → HTTP {resp.status}: {resp.data[:400]!r}"
            )
        if not resp.data:
            return None
        return json.loads(resp.data.decode("utf-8"))

    @property
    def pd(self) -> str:
        return f"https://pd.{self._ensure().shard}.a.pvp.net"

    @property
    def glz(self) -> str:
        b = self._ensure()
        return f"https://glz-{b.region}-1.{b.shard}.a.pvp.net"

    # ---- high level helpers ----

    def get_mmr(self, puuid: str | None = None) -> dict[str, Any]:
        b = self._ensure()
        puuid = puuid or b.puuid
        return self.remote_request("GET", f"{self.pd}/mmr/v1/players/{puuid}")

    def competitive_summary(self, puuid: str | None = None) -> dict[str, Any]:
        mmr = self.get_mmr(puuid)
        queue = (mmr.get("QueueSkills") or {}).get("competitive") or {}
        seasons = queue.get("SeasonalInfoBySeasonID") or {}
        latest = None
        latest_id = None
        for sid, info in seasons.items():
            if latest_id is None or sid > latest_id:
                latest_id = sid
                latest = info
        update = mmr.get("LatestCompetitiveUpdate") or {}
        tier = (latest or {}).get("Rank")
        rr = (latest or {}).get("RankedRating")
        if update:
            tier = update.get("TierAfterUpdate", tier)
            rr = update.get("RankedRatingAfterUpdate", rr)
        return {
            "puuid": puuid or self._ensure().puuid,
            "tier": tier,
            "rr": rr,
            "rank": format_rank(tier, rr),
            "tier_name": tier_name(tier),
            "latest_update": update,
            "raw_season": latest,
        }

    def player_stats(self, puuid: str) -> dict[str, Any]:
        mmr = self.get_mmr(puuid) or {}
        seasons = ((mmr.get("QueueSkills") or {}).get("competitive") or {}).get("SeasonalInfoBySeasonID") or {}
        update = mmr.get("LatestCompetitiveUpdate") or {}
        current = seasons.get(update.get("SeasonID") or "") or {}
        tier = update.get("TierAfterUpdate") if update else current.get("CompetitiveTier")
        rr = update.get("RankedRatingAfterUpdate") if update else current.get("RankedRating")
        peak = 0
        for info in seasons.values():
            for t in ((info or {}).get("WinsByTier") or {}):
                peak = max(peak, int(t))
        return {
            "tier": int(tier or 0),
            "rr": int(rr or 0),
            "peak": max(peak, int(tier or 0)),
            "wins": int(current.get("NumberOfWinsWithPlacements") or current.get("NumberOfWins") or 0),
            "games": int(current.get("NumberOfGames") or 0),
        }

    def name_service(self, puuids: list[str]) -> list[dict[str, Any]]:
        if not puuids:
            return []
        return self.remote_request("PUT", f"{self.pd}/name-service/v2/players", puuids) or []

    def current_match_id(self) -> str | None:
        b = self._ensure()
        try:
            data = self.remote_request(
                "GET", f"{self.glz}/core-game/v1/players/{b.puuid}"
            )
            return data.get("MatchID")
        except RuntimeError:
            return None

    def current_match(self) -> dict[str, Any] | None:
        mid = self.current_match_id()
        if not mid:
            return None
        return self.remote_request("GET", f"{self.glz}/core-game/v1/matches/{mid}")

    def pregame_match_id(self) -> str | None:
        b = self._ensure()
        try:
            data = self.remote_request(
                "GET", f"{self.glz}/pregame/v1/players/{b.puuid}"
            )
            return data.get("MatchID")
        except RuntimeError:
            return None

    def match_loadouts(self) -> dict[str, Any]:
        b = self._ensure()
        mid = self.current_match_id()
        if mid:
            match = self.remote_request("GET", f"{self.glz}/core-game/v1/matches/{mid}") or {}
            loadouts = (self.remote_request("GET", f"{self.glz}/core-game/v1/matches/{mid}/loadouts") or {}).get("Loadouts") or []
            players = match.get("Players") or []
            items_of = [((lo or {}).get("Loadout") or {}).get("Items") or {} for lo in loadouts]
            phase = "match"
        else:
            pid = self.pregame_match_id()
            if not pid:
                return {"phase": "none", "players": []}
            match = self.remote_request("GET", f"{self.glz}/pregame/v1/matches/{pid}") or {}
            loadouts = (self.remote_request("GET", f"{self.glz}/pregame/v1/matches/{pid}/loadouts") or {}).get("Loadouts") or []
            players = (match.get("AllyTeam") or {}).get("Players") or []
            items_of = [(lo or {}).get("Items") or {} for lo in loadouts]
            phase = "agent select"
        my_team = next((p.get("TeamID") for p in players if p.get("Subject") == b.puuid), None)
        puuids = [p["Subject"] for p in players if p.get("Subject")]
        names = {n.get("Subject"): n for n in self.name_service(puuids)}

        cache_path = Path("logs") / "stats-cache.json"
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
        now = time.time()

        def safe_stats(puuid: str) -> dict[str, Any] | None:
            hit = cache.get(puuid)
            if isinstance(hit, dict) and now - float(hit.get("at", 0)) < STATS_TTL:
                return hit.get("stats")
            try:
                return self.player_stats(puuid)
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            stats = dict(zip(puuids, pool.map(safe_stats, puuids)))
        fresh = {k: {"at": now, "stats": v} for k, v in stats.items() if v is not None}
        cache = {k: v for k, v in cache.items() if isinstance(v, dict) and now - float(v.get("at", 0)) < STATS_TTL}
        cache.update({k: v for k, v in fresh.items() if k not in cache})
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
        out = []
        for i, p in enumerate(players):
            weapons = {}
            for weapon_id, item in (items_of[i] if i < len(items_of) else {}).items():
                sockets = (item or {}).get("Sockets") or {}
                skin = ((sockets.get(SOCKET_SKIN) or {}).get("Item") or {}).get("ID")
                chroma = ((sockets.get(SOCKET_CHROMA) or {}).get("Item") or {}).get("ID")
                if skin:
                    weapons[weapon_id.lower()] = {"skin": skin, "chroma": chroma}
            identity = p.get("PlayerIdentity") or {}
            hidden = bool(identity.get("Incognito")) and p.get("Subject") != b.puuid and p.get("TeamID") != my_team
            name = names.get(p.get("Subject")) or {}
            out.append(
                {
                    "name": "" if hidden else f"{name.get('GameName', '')}#{name.get('TagLine', '')}".strip("#"),
                    "me": p.get("Subject") == b.puuid,
                    "ally": p.get("TeamID") == my_team,
                    "agent": p.get("CharacterID") or "",
                    "level": None if identity.get("HideAccountLevel") else identity.get("AccountLevel"),
                    "stats": stats.get(p.get("Subject")),
                    "weapons": weapons,
                }
            )
        return {"phase": phase, "players": out}

    def get_presences(self) -> list[dict[str, Any]]:
        data = self.local.request("GET", "/chat/v4/presences") or {}
        return list(data.get("presences") or [])

    def decode_presence_private(self, presence: dict[str, Any]) -> dict[str, Any] | None:
        raw = presence.get("private")
        if not raw or not isinstance(raw, str):
            return None
        try:
            return json.loads(base64.b64decode(raw).decode("utf-8"))
        except Exception:
            return None

    def match_roster(self) -> list[dict[str, Any]]:
        """Live coregame roster with names + competitive ranks."""
        match = self.current_match()
        if not match:
            return []
        players = match.get("Players") or []
        puuids = [p["Subject"] for p in players if p.get("Subject")]
        names = {n["Subject"]: n for n in self.name_service(puuids)}

        roster: list[dict[str, Any]] = []
        for p in players:
            puuid = p.get("Subject")
            identity = p.get("PlayerIdentity") or {}
            name_info = names.get(puuid) or {}
            try:
                summary = self.competitive_summary(puuid)
            except Exception as exc:
                summary = {"rank": "?", "error": str(exc)}
            roster.append(
                {
                    "puuid": puuid,
                    "team": p.get("TeamID"),
                    "character_id": p.get("CharacterID"),
                    "account_level": identity.get("AccountLevel"),
                    "incognito": identity.get("Incognito"),
                    "game_name": name_info.get("GameName"),
                    "tag_line": name_info.get("TagLine"),
                    "display": (
                        f"{name_info.get('GameName')}#{name_info.get('TagLine')}"
                        if name_info.get("GameName")
                        else puuid
                    ),
                    "rank": summary.get("rank"),
                    "tier": summary.get("tier"),
                    "rr": summary.get("rr"),
                    "match_id": match.get("MatchID"),
                    "map_id": match.get("MapID"),
                    "mode_id": match.get("ModeID"),
                }
            )
        return roster