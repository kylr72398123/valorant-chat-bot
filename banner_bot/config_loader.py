"""Load config.toml into hub/bot/smack/henrik settings."""

from __future__ import annotations

from pathlib import Path

from .bot import BotConfig
from .hub import HubConfig
from .smacktalk import SmackConfig
from .triggers import TriggerFrom


def _tomllib():
    try:
        import tomllib
        return tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore
        return tomllib


def load_hub_config(path: str | Path) -> HubConfig:
    path = Path(path)
    project_root = path.resolve().parent if path.is_file() else Path.cwd()
    if not path.is_file():
        return HubConfig(project_root=project_root)

    raw = _tomllib().loads(path.read_text(encoding="utf-8"))
    bot_raw = raw.get("bot", {})
    live = raw.get("live", {})
    font = raw.get("font", {})
    log = raw.get("log", {})
    smack_raw = raw.get("smack", {})
    henrik_raw = raw.get("henrik", {})

    trigger = str(bot_raw.get("allow_triggers_from", "anyone")).lower().strip()
    if trigger not in {"anyone", "team", "self"}:
        trigger = "anyone"

    bot = BotConfig(
        command_prefix=bot_raw.get("command_prefix", ";banner"),
        target_chat=bot_raw.get("target_chat", "all"),
        animation_mode=bot_raw.get("animation_mode", "static"),
        viewport_width=int(bot_raw.get("viewport_width", 28)),
        fps=float(bot_raw.get("fps", 8)),
        loops=int(bot_raw.get("loops", 2)),
        line_delay_ms=int(bot_raw.get("line_delay_ms", 40)),
        fill=font.get("fill", "█"),
        empty=font.get("empty", "░"),
        live_enabled=bool(live.get("enabled", False)),
        dry_run=bool(live.get("dry_run", False)),
        allow_message_edit=bool(live.get("allow_message_edit", False)),
        max_message_chars=int(bot_raw.get("max_message_chars", 100)),
    )
    smack = SmackConfig(
        enabled=bool(smack_raw.get("enabled", False)),
        dry_run=bool(smack_raw.get("dry_run", True)),
        use_llm=bool(smack_raw.get("use_llm", False)),
        api_key_env=str(smack_raw.get("api_key_env", "OPENAI_API_KEY")),
        api_base=str(smack_raw.get("api_base", "https://api.openai.com/v1")),
        model=str(smack_raw.get("model", "gpt-4o-mini")),
        min_interval_sec=float(smack_raw.get("min_interval_sec", 20)),
        max_chars=int(smack_raw.get("max_chars", 100)),
        only_all_chat=bool(smack_raw.get("only_all_chat", True)),
        only_on_trigger=bool(smack_raw.get("only_on_trigger", True)),
    )
    cmd_raw = raw.get("commands", {})
    speed = str(cmd_raw.get("banner_speed", "normal")).lower()
    ui_raw = raw.get("ui", {})
    stats_enabled = bool(ui_raw.get("stats_enabled", True))
    roster_enabled = bool(ui_raw.get("roster_enabled", True))
    if not stats_enabled:
        cmd_raw = {**cmd_raw, "disabled": [*cmd_raw.get("disabled", []), "rank", "last", "form", "agents"]}
    if not roster_enabled:
        cmd_raw = {**cmd_raw, "disabled": [*cmd_raw.get("disabled", []), "roster"]}
    log_dir = Path(str(log.get("dir", "logs")))
    if not log_dir.is_absolute():
        log_dir = project_root / log_dir
    return HubConfig(
        bot=bot,
        smack=smack,
        log_dir=log_dir,
        log_enabled=bool(log.get("enabled", True)),
        banner_enabled=bool(bot_raw.get("enabled", True)),
        commands_enabled=True,
        stats_enabled=stats_enabled,
        roster_enabled=roster_enabled,
        allow_triggers_from=trigger,  # type: ignore[arg-type]
        henrik_api_key=str(henrik_raw.get("api_key", "") or ""),
        henrik_region=str(henrik_raw.get("region", "na")),
        henrik_env=str(henrik_raw.get("api_key_env", "HENRIKDEV_API_KEY")),
        disabled_commands=frozenset(
            str(n).lower().lstrip(";") for n in cmd_raw.get("disabled", [])
        ),
        cooldown_user=float(cmd_raw.get("cooldown_user", 8)),
        cooldown_global=float(cmd_raw.get("cooldown_global", 2.5)),
        banner_speed=speed if speed in {"slow", "normal", "fast"} else "normal",
        loops=max(1, min(5, int(cmd_raw.get("loops", 2)))),
        project_root=project_root,
    )