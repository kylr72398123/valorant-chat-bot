"""LED-sign style left→right scroll frames for multi-row banners."""

from __future__ import annotations

from dataclasses import dataclass

from .font import banner_width, pad_rows, render_banner


@dataclass(frozen=True)
class ScrollConfig:
    viewport_width: int = 28
    loops: int = 2
    pad_char: str = "░"
    # Extra blank columns inserted before/after the full banner so it can
    # fully enter and leave the viewport like a physical LED marquee.
    edge_pad: int = 0


def build_marquee_strip(rows: list[str], cfg: ScrollConfig) -> list[str]:
    """Pad each row so the banner can scroll fully across the viewport."""
    width = banner_width(rows)
    rows = pad_rows(rows, width, cfg.pad_char)
    edge = cfg.edge_pad if cfg.edge_pad > 0 else cfg.viewport_width
    left = cfg.pad_char * edge
    right = cfg.pad_char * edge
    return [left + row + right for row in rows]


def frame_at(strip_rows: list[str], offset: int, viewport_width: int) -> list[str]:
    """Slice a viewport-width window starting at `offset` from each strip row."""
    out: list[str] = []
    for row in strip_rows:
        if offset >= len(row):
            out.append(row[:0].ljust(viewport_width)[:viewport_width])
            continue
        chunk = row[offset : offset + viewport_width]
        if len(chunk) < viewport_width:
            chunk = chunk + (" " * (viewport_width - len(chunk)))
        out.append(chunk)
    return out


def iter_scroll_frames(rows: list[str], cfg: ScrollConfig | None = None):
    """Yield successive LED frames (list[str] each) scrolling left→right content.

    Convention: content moves left (classic marquee): offset increases.
    Visually that reads as the banner entering from the right and exiting left,
    which matches an LED sign.
    """
    cfg = cfg or ScrollConfig()
    strip = build_marquee_strip(rows, cfg)
    strip_w = banner_width(strip)
    max_offset = max(0, strip_w - cfg.viewport_width)
    total = (max_offset + 1) * max(1, cfg.loops)
    for i in range(total):
        offset = i % (max_offset + 1)
        yield frame_at(strip, offset, cfg.viewport_width)


def frames_for_text(
    text: str,
    *,
    fill: str = "█",
    empty: str = "░",
    viewport_width: int = 28,
    loops: int = 2,
) -> list[list[str]]:
    rows = render_banner(text, fill=fill, empty=empty)
    cfg = ScrollConfig(viewport_width=viewport_width, loops=loops, pad_char=empty)
    return list(iter_scroll_frames(rows, cfg))


def join_frame(frame: list[str], newline: str = "\n") -> str:
    return newline.join(frame)


def pack_rows(rows: list[str], max_chars: int = 100, newline: str = "\n") -> list[str]:
    """
    Pack banner rows into as few chat messages as possible without exceeding
    max_chars (Valorant's practical per-message limit).
    """
    max_chars = max(8, int(max_chars))
    chunks: list[str] = []
    buf: list[str] = []
    size = 0
    nl = len(newline)

    for row in rows:
        row = row.rstrip("\n")
        if len(row) > max_chars:
            if buf:
                chunks.append(newline.join(buf))
                buf = []
                size = 0
            # Hard-split oversized single rows (rare for LED glyphs).
            for i in range(0, len(row), max_chars):
                chunks.append(row[i : i + max_chars])
            continue
        extra = len(row) + (nl if buf else 0)
        if buf and size + extra > max_chars:
            chunks.append(newline.join(buf))
            buf = [row]
            size = len(row)
        else:
            buf.append(row)
            size += extra
    if buf:
        chunks.append(newline.join(buf))
    return chunks


def max_row_width(rows: list[str]) -> int:
    return max((len(r) for r in rows), default=0)