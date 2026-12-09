"""Catalog of useful local + remote Valorant API toys for this project."""

from __future__ import annotations

IDEAS = """
## What you can do with Valorant's local + client APIs

### Local (127.0.0.1 lockfile) — no remote tokens needed
- Chat history / send / live websocket events
- Party / pregame / coregame conversation ids
- Friends list + friend requests
- Presences (who's online, party state, scoreboard-ish private blob)
- Entitlements token (unlocks remote APIs)
- Sessions (region, patch, launch args)
- Riot client region/locale
- Local swagger dump: GET /swagger/v3/openapi.json (when exposed)

### Remote (pd / glz) — entitlements from local unlock these
- Current match roster (agents, teams, account levels)
- Pregame agent select state (instalock tools live here — ToS gray)
- Player MMR / RR / competitive history
- Name service (puuid → Riot ID)
- Match history + match details
- Storefront / wallet / owned skins
- Penalties / restrictions
- Party info (invite, ready, queue)

### Fun features that fit THIS repo
| Feature | Status | Risk |
| --- | --- | --- |
| ;banner LED ASCII | built | low–med if auto-sending |
| Chat log txt/jsonl | built | low (read-only) |
| Live roster + ranks | built | low (read-only) |
| Friends/presence dump | built | low |
| AI smack-talk | built (opt-in) | high (auto chat + reports) |
| ;stats / ;roster in chat | built | med if posting |
| HenrikDev Name#TAG stats | built | low (3rd-party) |
| Teammate-triggered ;banner | built | med if sending |
| Post-round RR ticker banner | easy next | med |
| Ace/clutch detector → banner | needs event parsing | med |
| Party auto-ready | possible | ToS gray |
| Instalock | possible | ToS gray — skipped on purpose |
| Skin/wallet flex command | easy next | med |
| Voice-to-chat / TTS jokes | external | med |

### Explicitly out of scope
- ESP / aim / trigger / memory read / Vanguard bypass
- Packet injection into the game client
- Paid distribution of chat automation
""".strip()


def print_ideas() -> None:
    print(IDEAS)