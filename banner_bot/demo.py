"""Terminal LED marquee preview — no Riot Client required."""

from __future__ import annotations

import argparse
import os
import sys
import time

from .animator import ScrollConfig, iter_scroll_frames, join_frame
from .font import render_banner


def _clear() -> None:
    # ANSI clear + home; works in modern Windows Terminal / PowerShell.
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def run_demo(
    text: str,
    *,
    viewport: int = 28,
    fps: float = 12.0,
    loops: int = 3,
    fill: str = "█",
    empty: str = "░",
    once: bool = False,
) -> None:
    rows = render_banner(text, fill=fill, empty=empty)
    print("Static banner:")
    print("-" * viewport)
    print(join_frame(rows))
    print("-" * viewport)
    if once:
        return

    print("\nLED scroll preview (Ctrl+C to stop)…\n")
    time.sleep(0.6)
    cfg = ScrollConfig(viewport_width=viewport, loops=loops, pad_char=empty)
    delay = 1.0 / max(fps, 0.1)
    try:
        for frame in iter_scroll_frames(rows, cfg):
            _clear()
            print(";banner " + text)
            print("┌" + "─" * viewport + "┐")
            for line in frame:
                # Ensure exact viewport width for the box.
                chunk = line[:viewport].ljust(viewport, empty[:1] or " ")
                print("│" + chunk + "│")
            print("└" + "─" * viewport + "┘")
            time.sleep(delay)
    except KeyboardInterrupt:
        print("\n[demo] stopped")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Preview Valorant-style LED ASCII banners")
    p.add_argument("text", nargs="?", default="GLHF <3", help="Banner text")
    p.add_argument("--viewport", type=int, default=28)
    p.add_argument("--fps", type=float, default=12.0)
    p.add_argument("--loops", type=int, default=3)
    p.add_argument("--fill", default="█")
    p.add_argument("--empty", default="░")
    p.add_argument("--once", action="store_true", help="Print static banner only")
    args = p.parse_args(argv)

    # Enable VT processing on older Windows consoles when possible.
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)
            mode = ctypes.c_uint32()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            pass

    run_demo(
        args.text,
        viewport=args.viewport,
        fps=args.fps,
        loops=args.loops,
        fill=args.fill,
        empty=args.empty,
        once=args.once,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())