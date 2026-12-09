"""Preview every pixel-art command in the terminal and check it fits Valorant chat.

usage:  py -3 scripts/preview_art.py            # all commands, last frame each
        py -3 scripts/preview_art.py skull -a   # one command, every frame
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8")

from banner_bot import art  # noqa: E402
from banner_bot.effects import COMMANDS, pack_rows  # noqa: E402

MAX_PACKED = 480  # live test: 492 chars sent, 593 refused


def check(name: str, frames: list[list[str]]) -> list[str]:
    problems = []
    for i, f in enumerate(frames):
        widths = {len(r) for r in f}
        if len(widths) != 1:
            problems.append(f"frame {i}: ragged rows {sorted(widths)}")
        if len(f) > art.MAX_H:
            problems.append(f"frame {i}: {len(f)} rows > {art.MAX_H}")
        if max(widths) > art.MAX_W:
            problems.append(f"frame {i}: {max(widths)} wide > {art.MAX_W}")
        packed = len(pack_rows(art.to_blocks(f)))
        if packed > MAX_PACKED:
            problems.append(f"frame {i}: packed {packed} chars > {MAX_PACKED}")
    return problems


def main() -> int:
    only = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None
    every = "-a" in sys.argv
    bad = 0
    for cmd in COMMANDS:
        if only and cmd.name != only and only not in cmd.aliases:
            continue
        if cmd.build is None:
            continue
        frames = cmd.build(cmd.sample_arg, random.Random(7))
        if not frames:
            continue
        issues = check(cmd.name, frames)
        bad += bool(issues)
        packed = max(len(pack_rows(art.to_blocks(f))) for f in frames)
        print(f"\n;{cmd.name}  ({len(frames)} frames, max {packed} chars)  {'❌ ' + '; '.join(issues) if issues else '✓'}")
        for i, f in enumerate(frames if every else frames[-1:]):
            if every:
                print(f"  frame {i}")
            for row in art.to_blocks(f):
                print("  " + row)
    print(f"\n{'all commands fit' if not bad else f'{bad} command(s) over limits'}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
