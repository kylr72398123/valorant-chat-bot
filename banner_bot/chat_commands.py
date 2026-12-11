"""Stats commands: ;rank ;last ;form ;agents ;roster (HenrikDev + local Riot API).

With no argument a command answers for whoever typed it (looked up by their
PUUID), so a teammate typing ;rank sees their own rank. `;rank Name#TAG`
looks anyone up.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Callable

from .henrik import HenrikClient, parse_riot_id
from .remote_api import ValorantAPI

STATS_COMMANDS: list[tuple[str, str]] = [
    ("rank", "rank, RR, last change, peak"),
    ("last", "last match: agent, map, score, K/D/A, HS%"),
    ("form", "last 5 games: W/L, K/D, HS%, ACS"),
    ("agents", "most played agents (last 10)"),
    ("roster", "ranks of everyone in your match"),
]

_CMD_RE = re.compile(r"^\s*;(rank|stats|last|form|kd|agents|roster)\b\s*(.*?)\s*$", re.I)
_ALIASES = {"stats": "rank", "kd": "form"}

NO_KEY = "stats need a HenrikDev key: paste yours in the app (api.henrikdev.xyz/dashboard)"


class StatsCommands:
    def __init__(self, henrik: HenrikClient | None, api: ValorantAPI | None):
        self.henrik = henrik
        self.api = api

    # ── who are we looking up? ──
    def _target(self, arg: str, sender_puuid: str) -> tuple[str, str]:
        """Return (puuid, region)."""
        assert self.henrik is not None
        rid = parse_riot_id(arg) if arg else None
        if rid:
            acct = self.henrik.account(*rid).get("data") or {}
            if not acct.get("puuid"):
                raise RuntimeError(f"no account {rid[0]}#{rid[1]}")
            return acct["puuid"], (acct.get("region") or self.henrik.region).lower()
        if not sender_puuid:
            raise RuntimeError("usage: ;rank Name#TAG")
        acct = self.henrik.account_by_puuid(sender_puuid).get("data") or {}
        return sender_puuid, (acct.get("region") or self.henrik.region).lower()

    def _player(self, match: dict, puuid: str) -> dict | None:
        return next((p for p in match.get("players", []) if p.get("puuid") == puuid), None)

    @staticmethod
    def _rounds(match: dict, team_id: str) -> tuple[int, int, bool | None]:
        for t in match.get("teams", []):
            if t.get("team_id") == team_id:
                r = t.get("rounds") or {}
                won, lost = int(r.get("won") or 0), int(r.get("lost") or 0)
                return won, lost, (None if won == lost else bool(t.get("won")))
        return 0, 0, None

    def _real_matches(self, puuid: str, region: str, size: int) -> list[dict]:
        assert self.henrik is not None
        data = self.henrik.matches_by_puuid(puuid, region, size=size).get("data") or []
        # Customs and deathmatch carry no useful stats.
        return [
            m for m in data
            if ((m.get("metadata") or {}).get("queue") or {}).get("name") not in ("Custom Game", "Deathmatch")
        ]

    # ── commands ──
    def rank(self, arg: str, sender: str) -> str:
        puuid, region = self._target(arg, sender)
        d = self.henrik.mmr_v3(puuid, region).get("data") or {}  # type: ignore[union-attr]
        acct, cur, peak = d.get("account") or {}, d.get("current") or {}, d.get("peak") or {}
        tier = (cur.get("tier") or {}).get("name") or "Unrated"
        rr = int(cur.get("rr") or 0)
        change = cur.get("last_change")
        line = f"{acct.get('name', '?')}#{acct.get('tag', '?')} · {tier} · {rr}/100 RR"
        if change is not None:
            line += f" ({int(change):+d})"
        ptier = (peak.get("tier") or {}).get("name")
        if ptier and int((peak.get("tier") or {}).get("id") or 0) > int((cur.get("tier") or {}).get("id") or 0):
            line += f" · peak {ptier}"
        return line

    def last(self, arg: str, sender: str) -> str:
        puuid, region = self._target(arg, sender)
        games = self._real_matches(puuid, region, size=5)
        if not games:
            return "no recent competitive / unrated games"
        m = games[0]
        p = self._player(m, puuid) or {}
        st = p.get("stats") or {}
        won, lost, result = self._rounds(m, p.get("team_id", ""))
        rounds = max(1, won + lost)
        shots = sum(int(st.get(k) or 0) for k in ("headshots", "bodyshots", "legshots")) or 1
        meta = m.get("metadata") or {}
        res = {True: "W", False: "L", None: "D"}[result]
        return (
            f"{(p.get('agent') or {}).get('name', '?')} on {(meta.get('map') or {}).get('name', '?')}"
            f" · {res} {won}-{lost} · {st.get('kills', 0)}/{st.get('deaths', 0)}/{st.get('assists', 0)}"
            f" · {round(100 * int(st.get('headshots') or 0) / shots)}% HS"
            f" · ACS {round(int(st.get('score') or 0) / rounds)}"
        )

    def form(self, arg: str, sender: str) -> str:
        puuid, region = self._target(arg, sender)
        games = self._real_matches(puuid, region, size=10)[:5]
        if not games:
            return "no recent competitive / unrated games"
        k = d = hs = shots = score = rounds = 0
        marks = []
        for m in games:
            p = self._player(m, puuid) or {}
            st = p.get("stats") or {}
            won, lost, result = self._rounds(m, p.get("team_id", ""))
            marks.append({True: "W", False: "L", None: "D"}[result])
            k += int(st.get("kills") or 0)
            d += int(st.get("deaths") or 0)
            hs += int(st.get("headshots") or 0)
            shots += sum(int(st.get(x) or 0) for x in ("headshots", "bodyshots", "legshots"))
            score += int(st.get("score") or 0)
            rounds += won + lost
        return (
            f"last {len(games)}: {' '.join(marks)}"
            f" · K/D {k / max(1, d):.2f} · {round(100 * hs / max(1, shots))}% HS"
            f" · ACS {round(score / max(1, rounds))}"
        )

    def agents(self, arg: str, sender: str) -> str:
        puuid, region = self._target(arg, sender)
        games = self._real_matches(puuid, region, size=10)
        picks = Counter(
            ((self._player(m, puuid) or {}).get("agent") or {}).get("name", "?") for m in games
        )
        if not picks:
            return "no recent competitive / unrated games"
        return "mains: " + " · ".join(f"{a} {n}" for a, n in picks.most_common(3))

    def roster(self) -> list[str]:
        if self.api is None:
            return ["roster needs the Riot Client running"]
        rows = self.api.match_roster()
        if not rows:
            return ["roster: not in a match"]
        by_team: dict[str, list[str]] = {}
        for r in rows:
            by_team.setdefault(str(r.get("team") or "?"), []).append(f"{r.get('game_name')} {r.get('rank')}")
        return [f"{team}: " + " | ".join(people)[:180] for team, people in by_team.items()]


def is_stats_command(body: str, disabled: frozenset[str] = frozenset()) -> bool:
    m = _CMD_RE.match(body or "")
    return bool(m) and _ALIASES.get(m.group(1).lower(), m.group(1).lower()) not in disabled


def try_chat_command(
    body: str,
    *,
    api: ValorantAPI | None,
    send: Callable[[str], Any],
    henrik: HenrikClient | None = None,
    sender_puuid: str = "",
    disabled: frozenset[str] = frozenset(),
    on_no_key: Callable[[str], Any] | None = None,
    **_legacy: Any,
) -> bool:
    """Handle a stats command. Returns True if `body` was one (even on error)."""
    m = _CMD_RE.match(body or "")
    if not m:
        return False
    name = _ALIASES.get(m.group(1).lower(), m.group(1).lower())
    if name in disabled:
        return False
    arg = m.group(2)
    cmds = StatsCommands(henrik, api)
    try:
        if name == "roster":
            for line in cmds.roster():
                send(line)
            return True
        if henrik is None:
            if on_no_key is not None:
                on_no_key(name)
            else:
                send(NO_KEY)
            return True
        send(getattr(cmds, name)(arg, sender_puuid))
    except Exception as exc:  # network / API errors go to chat, briefly
        send(f";{name} failed: {str(exc)[:120]}")
    return True
