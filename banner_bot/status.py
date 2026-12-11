"""Hub runtime heartbeat for the desktop UI."""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def default_status_path(root: Path | None = None) -> Path:
    base = root or Path.cwd()
    return base / "logs" / "hub-status.json"


def default_pid_path(root: Path | None = None) -> Path:
    base = root or Path.cwd()
    return base / "logs" / "hub.pid"


@dataclass
class HubStatus:
    running: bool = False
    pid: int | None = None
    updated_at: float = 0.0
    riot_lockfile: bool = False
    riot_session: bool = False
    game_name: str = ""
    game_tag: str = ""
    valorant_phase: str = ""
    match_id: str = ""
    chat_ready: bool = False
    chat_cid: str = ""
    chat_target: str = "all"
    dry_run: bool = True
    last_error: str = ""
    last_event: str = ""
    hint: str = ""
    key_needed_at: float = 0.0

    def write(self, path: Path | None = None) -> None:
        path = path or default_status_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.updated_at = time.time()
        self.pid = os.getpid()
        self.running = True
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def read(cls, path: Path | None = None) -> "HubStatus":
        path = path or default_status_path()
        if not path.is_file():
            return cls(running=False, hint="hub not started")
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
        except Exception:
            return cls(running=False, last_error="status file unreadable")


def clear_status(root: Path | None = None) -> None:
    for p in (default_status_path(root), default_pid_path(root)):
        try:
            p.unlink(missing_ok=True)  # type: ignore[arg-type]
        except TypeError:
            if p.is_file():
                p.unlink()
        except Exception:
            pass


def write_pid(root: Path | None = None) -> None:
    path = default_pid_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="utf-8")