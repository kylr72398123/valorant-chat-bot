"""Who is allowed to fire ;banner / ;stats / etc."""

from __future__ import annotations

from typing import Any, Literal

TriggerFrom = Literal["anyone", "team", "self"]


def sender_label(msg: dict[str, Any]) -> str:
    name = msg.get("game_name") or msg.get("name") or "?"
    tag = msg.get("game_tag")
    return f"{name}#{tag}" if tag else str(name)


def allow_trigger(
    msg: dict[str, Any],
    *,
    mode: TriggerFrom,
    self_puuid: str | None,
    teammate_puuids: set[str] | None = None,
) -> bool:
    """
    anyone — any player in a chat we can see (team/all/party)
    team   — only our puuid + known teammate puuids
    self   — only the account running the script
    """
    puuid = str(msg.get("puuid") or "")
    if mode == "anyone":
        return True
    if mode == "self":
        return bool(self_puuid) and puuid == self_puuid
    # team
    if self_puuid and puuid == self_puuid:
        return True
    if teammate_puuids and puuid in teammate_puuids:
        return True
    # If we don't know the roster yet, be permissive for team chat cids.
    cid = str(msg.get("cid") or "").lower()
    if "all" not in cid and ("coregame" in cid or "party" in cid or "pregame" in cid):
        return True
    return False