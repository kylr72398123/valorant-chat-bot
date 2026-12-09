"""Pixel-art sprites and animations for Valorant chat.

Valorant's chat font is proportional, so ASCII art built from spaces, slashes and
letters drifts out of alignment. Block characters (█ ▓ ▒ ░) are the only glyphs
with matching widths, so everything here is drawn on a grid of them.

Grid palette:  '#' → █   '=' → ▓   '+' → ▒   '.' → ░ (background)

Limits measured in a live match (team chat, Dec 2026):
  * one chat line fits ~27 blocks; we cap art at MAX_W = 26
  * one message must stay under ~500 characters after packing (see effects.pack_single_bubble)
"""

from __future__ import annotations

import math
import random

from .font import glyph_rows, _normalize_tokens

MAX_W = 26
MAX_H = 13  # the chat box shows ~13-15 lines; taller art gets its top cut off
PALETTE = {"#": "█", "=": "▓", "+": "▒", ".": "░"}

Grid = list[str]


# ── grid helpers ─────────────────────────────────────────────────────────


def to_blocks(grid: Grid) -> list[str]:
    return ["".join(PALETTE.get(c, "░") for c in row) for row in grid]


def width(grid: Grid) -> int:
    return max((len(r) for r in grid), default=0)


def pad(grid: Grid, w: int | None = None, *, top: int = 0, bottom: int = 0) -> Grid:
    """Center every row horizontally in `w` cells and add blank rows."""
    w = w or width(grid)
    out = []
    for r in grid:
        left = (w - len(r)) // 2
        out.append(("." * left + r).ljust(w, "."))
    blank = "." * w
    return [blank] * top + out + [blank] * bottom


def stack(*grids: Grid, gap: int = 1) -> Grid:
    w = max(width(g) for g in grids)
    out: Grid = []
    for i, g in enumerate(grids):
        if i and gap:
            out += ["." * w] * gap
        out += pad(g, w)
    return out


def hcat(a: Grid, b: Grid, gap: int = 1) -> Grid:
    h = max(len(a), len(b))
    a = pad(a) + ["." * width(a)] * (h - len(a))
    b = pad(b) + ["." * width(b)] * (h - len(b))
    return [ra + "." * gap + rb for ra, rb in zip(a, b)]


def scale2(grid: Grid) -> Grid:
    out: Grid = []
    for r in grid:
        wide = "".join(c * 2 for c in r)
        out += [wide, wide]
    return out


def invert(grid: Grid) -> Grid:
    swap = {"#": ".", ".": "#", "+": "=", "=": "+"}
    return ["".join(swap.get(c, c) for c in r) for r in grid]


def mirror(grid: Grid) -> Grid:
    return [r[::-1] for r in grid]


def shift(grid: Grid, dx: int, w: int) -> Grid:
    """Place `grid` at column dx inside a lane `w` wide (clips at both edges)."""
    out = []
    for r in grid:
        lane = ["."] * w
        for i, c in enumerate(r):
            x = dx + i
            if 0 <= x < w:
                lane[x] = c
        out.append("".join(lane))
    return out


def text_grid(text: str) -> Grid:
    """5-row block-letter text as a grid ('#'/'.')."""
    tokens = _normalize_tokens(text)
    if not tokens:
        return []
    rows = ["" for _ in range(5)]
    for i, t in enumerate(tokens):
        g = glyph_rows(t)
        for y in range(5):
            rows[y] += ("." if i else "") + g[y]
    return rows


def fit_text(text: str, *, allow_big: bool = True) -> Grid | None:
    """Largest rendering of `text` that fits MAX_W, or None if it can't fit."""
    g = text_grid(text)
    if not g:
        return None
    if allow_big and width(g) * 2 <= MAX_W:
        return scale2(g)
    if width(g) <= MAX_W:
        return g
    return None


def caption_grid(text: str) -> Grid | None:
    """Caption under a sprite: one or two lines of small block text, or None."""
    text = (text or "").strip()
    if not text:
        return None
    g = text_grid(text)
    if width(g) <= MAX_W:
        return g
    words = text.split()
    for cut in range(len(words) - 1, 0, -1):
        a, b = text_grid(" ".join(words[:cut])), text_grid(" ".join(words[cut:]))
        if width(a) <= MAX_W and width(b) <= MAX_W:
            return stack(a, b)
    return None


def with_caption(sprite: Grid, caption: str) -> Grid:
    cap = caption_grid(caption)
    return stack(sprite, cap) if cap else pad(sprite, top=0)


def captioned(frames: list[Grid], caption: str) -> list[Grid]:
    """Put the caption under every frame if it fits in MAX_H rows; otherwise
    play the animation clean and end on a big caption frame."""
    cap = caption_grid(caption)
    if not cap:
        return frames
    for gap in (1, 0):
        if max(len(f) for f in frames) + gap + len(cap) <= MAX_H:
            return [stack(f, cap, gap=gap) for f in frames]
    return frames + [pad(fit_text(caption) or cap, top=1, bottom=1)]


# ── sprites ──────────────────────────────────────────────────────────────

SKULL = [
    "...#######...",
    ".###########.",
    "#############",
    "#############",
    "##...###...##",
    "##...###...##",
    "#############",
    ".#####.#####.",
    "..#########..",
    "..#.#.#.#.#..",
    "...#######...",
]

HEART_BIG = [
    ".##...##.",
    "####.####",
    "#########",
    "#########",
    ".#######.",
    "..#####..",
    "...###...",
    "....#....",
]

HEART_SMALL = [
    ".........",
    "..#...#..",
    ".###.###.",
    ".#######.",
    "..#####..",
    "...###...",
    "....#....",
    ".........",
]

CROWN = [
    "#.....#.....#",
    "##...###...##",
    "###.#####.###",
    "#############",
    "#++#++#++#++#",
    "#############",
]

FIRE = [
    "....#......",
    "....##.....",
    "...###..#..",
    "..####.##..",
    "..#######..",
    ".####+####.",
    ".###+++###.",
    ".##+++++##.",
    "..#++=++#..",
]

CAT = [
    "#...........#",
    "##.........##",
    "###.......###",
    "#############",
    "#############",
    "###..###..###",
    "###..###..###",
    "######.######",
    ".###########.",
    "..#########..",
]

CAT_BLINK = CAT[:5] + ["#############", "###++###++###"] + CAT[7:]

BUNNY = [
    ".##.....##.",
    ".##.....##.",
    ".##.....##.",
    ".###...###.",
    "..#######..",
    ".#########.",
    ".##.###.##.",
    ".####.####.",
    ".#########.",
    "..#######..",
]

BUNNY_FLOP = [
    "...........",
    "##.......##",
    ".##.....##.",
    ".###...###.",
] + BUNNY[4:]

GHOST = [
    "...#####...",
    ".#########.",
    "###########",
    "##..###..##",
    "##..###..##",
    "###########",
    "###########",
    "###########",
    "#.##.#.##.#",
]

FROG = [
    ".###.....###.",
    "#.#.#...#.#.#",
    ".###########.",
    "#############",
    "#############",
    "##.........##",
    ".###########.",
    "..##.....##..",
]

FROG_TONGUE = FROG[:5] + ["##...+++...##", ".####+++####.", "..##.+++.##.."]

KUNAI = [
    "...#....",
    "#++#####",
    "...#....",
]

STAR = [
    "....#....",
    "....#....",
    "...###...",
    "#########",
    ".#######.",
    "..#####..",
    "..##.##..",
    ".##...##.",
    "#.......#",
]

SPIKE = [
    "......#......",
    ".....###.....",
    "....##+##....",
    "...##+++##...",
    "..##+++++##..",
    "..#########..",
    "..##+#+#+##..",
    "..#########..",
]

DICE_PIPS = {
    1: [(4, 4)],
    2: [(2, 2), (6, 6)],
    3: [(2, 2), (4, 4), (6, 6)],
    4: [(2, 2), (2, 6), (6, 2), (6, 6)],
    5: [(2, 2), (2, 6), (4, 4), (6, 2), (6, 6)],
    6: [(2, 2), (4, 2), (6, 2), (2, 6), (4, 6), (6, 6)],
}


def dice_face(n: int) -> Grid:
    rows = [list(".#######.")] + [list("#########") for _ in range(7)] + [list(".#######.")]
    for y, x in DICE_PIPS[n]:
        rows[y][x] = "."
    return ["".join(r) for r in rows]


def coin_face(letter: str) -> Grid:
    body = [
        "...#####...",
        ".#########.",
        "###########",
        "###########",
        "###########",
        "###########",
        "###########",
        "###########",
        "###########",
        ".#########.",
        "...#####...",
    ]
    g = [list(r) for r in body]
    for y, row in enumerate(glyph_rows(letter)):
        for x, c in enumerate(row):
            if c == "#":
                g[3 + y][3 + x] = "+"
    return ["".join(r) for r in g]


def coin_edge(w: int) -> Grid:
    """Coin seen at an angle: same height, squeezed to `w` columns."""
    rows = []
    for y in range(11):
        cap = 1 if y in (0, 10) else 0
        inner = max(1, w - 2 * cap)
        rows.append(("." * cap + "#" * inner + "." * cap).center(11, "."))
    return rows


def crosshair(gap: int) -> Grid:
    size = 13
    c = size // 2
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            on_line = (x == c and abs(y - c) > gap) or (y == c and abs(x - c) > gap)
            dot = x == c and y == c
            row.append("#" if on_line else ("+" if dot else "."))
        rows.append("".join(row))
    return rows


# ── animations: each returns a list of grids (one per frame) ─────────────


def frames_skull(caption: str) -> list[Grid]:
    glow = [r.replace("...", "+++", 1) if i in (4, 5) else r for i, r in enumerate(SKULL)]
    eyes = [r.replace("...", "===") if i in (4, 5) else r for i, r in enumerate(SKULL)]
    seq = [SKULL, glow, eyes, glow, eyes]
    return captioned(seq, caption)


def frames_heart(caption: str) -> list[Grid]:
    seq = [HEART_SMALL, HEART_BIG, HEART_SMALL, HEART_BIG]
    return captioned(seq, caption)


def frames_crown(caption: str) -> list[Grid]:
    label = caption or "MVP"
    seq = []
    for gem in ("+", "=", ".", "="):
        seq.append([r.replace("+", gem) for r in CROWN])
    return captioned(seq, label)


def frames_fire(caption: str) -> list[Grid]:
    a = FIRE
    b = mirror(FIRE)
    c = ["." * 11] + FIRE[:-1]
    c[-1] = FIRE[-1]
    seq = [a, b, c, b, a]
    pair = [hcat(f, mirror(f)) for f in seq]
    return captioned(pair, caption)


def frames_cat(caption: str) -> list[Grid]:
    seq = [CAT, CAT, CAT_BLINK, CAT, CAT_BLINK]
    return captioned(seq, caption)


def frames_bunny(caption: str) -> list[Grid]:
    seq = [BUNNY, BUNNY_FLOP, BUNNY, BUNNY_FLOP]
    return captioned(seq, caption)


def frames_ghost(caption: str) -> list[Grid]:
    look_l = [r.replace("##..###..##", "#..###..###") for r in GHOST]
    look_r = [r.replace("##..###..##", "###..###..#") for r in GHOST]
    up = GHOST + ["." * 11]
    down = ["." * 11] + GHOST
    seq = [up, pad(look_l, bottom=1), down, pad(look_r, top=1), up]
    return captioned(seq, caption)


def frames_frog(caption: str) -> list[Grid]:
    seq = [FROG, FROG_TONGUE, FROG, FROG_TONGUE]
    return captioned(seq, caption)


def frames_jett(caption: str) -> list[Grid]:
    lane = MAX_W
    frames = []
    for x in (0, 6, 12, 18):
        knives = []
        for i, lag in enumerate((0, 3, 0)):
            k = shift(KUNAI, x - lag, lane)
            tail = x - lag - 1  # wind trail just behind the ring
            if tail >= 3:
                k[1] = k[1][: tail - 3] + "+.+" + k[1][tail:]
            knives.append(k)
        frames.append(stack(*knives, gap=1))
    return captioned(frames, caption)


BIG_STAR = [
    "......#......",
    "......#......",
    ".....###.....",
    ".....###.....",
    "#############",
    ".###########.",
    "...#######...",
    "...#######...",
    "..####.####..",
    "..###...###..",
    ".##.......##.",
]

SMALL_STAR = [
    "..#..",
    ".###.",
    "#####",
    ".###.",
    ".#.#.",
]


def frames_star(caption: str) -> list[Grid]:
    """A shooting star streaks in with a fading tail, lands big and twinkles."""
    w, h = MAX_W, len(BIG_STAR)
    bx = (w - width(BIG_STAR)) // 2
    frames: list[Grid] = []
    # the small star flies in from the top left, tail trailing up-left
    for sx, sy, tail in ((0, 0, 0), (5, 2, 6), (10, 4, 10)):
        canvas = [list("." * w) for _ in range(h)]
        for t in range(1, tail + 1):
            tx, ty = sx - t, sy + 2 - (t + 1) // 2
            _plot(canvas, tx, ty, "=" if t <= tail // 3 else "+")
        _paste(canvas, SMALL_STAR, sx, sy)
        frames.append(["".join(r) for r in canvas])
    # lands big with a burst
    left, right = bx - 3, bx + width(BIG_STAR) + 2
    burst = [list(r) for r in shift(BIG_STAR, bx, w)]
    for x, y in ((left, 1), (right, 1), (left - 1, 5), (right + 1, 5), (left + 1, 9), (right - 1, 9)):
        _plot(burst, x, y, "+")
    frames.append(["".join(r) for r in burst])
    # loop from here: two sparkles trade places
    for spots in (((left, 2), (right, 7)), ((right, 2), (left, 7))):
        tw = [list(r) for r in shift(BIG_STAR, bx, w)]
        for x, y in spots:
            _plot(tw, x, y, "#")
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                _plot(tw, nx, ny, "+")
        frames.append(["".join(r) for r in tw])
    return captioned(frames, caption)


def frames_spike(caption: str) -> list[Grid]:
    frames = []
    bar_w = 13
    for i, left in enumerate((13, 10, 7, 4, 1)):
        body = SPIKE if i % 2 == 0 else [r.replace("+", "=") for r in SPIKE]
        bar = "#" * left + "." * (bar_w - left)
        frames.append(stack(body, [bar], gap=1))
    boom = text_grid(caption or "BOOM")
    burst = ["+" * width(boom)]
    frames.append(stack(burst, boom, burst, gap=1))
    return frames


def frames_dice(_caption: str, rng: random.Random | None = None) -> tuple[list[Grid], int]:
    rng = rng or random.Random()
    result = rng.randint(1, 6)
    rolls = [rng.randint(1, 6) for _ in range(3)]
    frames = [dice_face(n) for n in rolls]
    frames.append(dice_face(result))
    return frames, result


def frames_coin(_caption: str, rng: random.Random | None = None) -> tuple[list[Grid], str]:
    rng = rng or random.Random()
    side = rng.choice("HT")
    other = "T" if side == "H" else "H"
    spin = [coin_face(other), coin_edge(7), coin_edge(3), coin_edge(7)]
    label = "HEADS" if side == "H" else "TAILS"
    return spin + [coin_face(side)], label


def frames_xhair(caption: str) -> list[Grid]:
    seq = [crosshair(g) for g in (1, 2, 4, 2, 1)]
    return captioned(seq, caption)


def frames_countdown(arg: str) -> list[Grid]:
    try:
        n = max(1, min(5, int(arg.strip() or "3")))
    except ValueError:
        n = 3
    frames = [scale2(text_grid(str(i))) for i in range(n, 0, -1)]
    frames.append(scale2(text_grid("GO")))
    return frames


def _plot(canvas: list[list[str]], x: int, y: int, c: str) -> None:
    if 0 <= y < len(canvas) and 0 <= x < len(canvas[0]) and canvas[y][x] == ".":
        canvas[y][x] = c


def _paste(canvas: list[list[str]], sprite: Grid, x: int, y: int) -> None:
    for dy, r in enumerate(sprite):
        for dx, c in enumerate(r):
            if c != "." and 0 <= y + dy < len(canvas) and 0 <= x + dx < len(canvas[0]):
                canvas[y + dy][x + dx] = c


def frames_big(text: str) -> list[Grid]:
    """Big callouts (GG, EZ, NT…): letters drop in one by one, then hop."""
    tokens = _normalize_tokens(text)[:4]
    big = fit_text(text) is not None and width(text_grid(text)) * 2 <= MAX_W
    letters = [scale2(glyph_rows(t)) if big else glyph_rows(t) for t in tokens]
    if not letters:
        return []
    gap = 2 if big else 1
    lh = len(letters[0])
    h = lh + 2  # spare rows: one above for the hop, one below for the bounce
    xs, x = [], 0
    for g in letters:
        xs.append(x)
        x += width(g) + gap
    w = x - gap

    def scene(ys: list[int | None]) -> Grid:
        canvas = [list("." * w) for _ in range(h)]
        for g, gx, gy in zip(letters, xs, ys):
            if gy is not None:
                _paste(canvas, g, gx, gy)
        return ["".join(r) for r in canvas]

    rest, hop = 1, 0
    # each letter falls (offscreen, low, bounce up, settle), staggered by one frame
    fall = [-lh + 2, rest + 1, rest]
    n = len(letters)
    frames = []
    for f in range(len(fall) + n - 1):
        ys = []
        for i in range(n):
            k = f - i
            ys.append(None if k < 0 else fall[min(k, len(fall) - 1)])
        frames.append(scene(ys))
    # loop from here: everyone hops and lands
    frames.append(scene([hop] * n))
    frames.append(scene([rest] * n))
    return frames


def frames_ace(caption: str) -> list[Grid]:
    word = text_grid(caption or "ACE")
    w = min(MAX_W, width(word) + 4)
    star_a = "".join("+" if i % 2 else "." for i in range(w))
    star_b = "".join("." if i % 2 else "+" for i in range(w))
    boxed = lambda border: [border] + pad(word, w, top=1, bottom=1) + [border]  # noqa: E731
    a, b = boxed(star_a), boxed(star_b)
    return [a, invert(a), b, invert(b), a]


def frames_wave(text: str) -> list[Grid]:
    g = fit_text(text, allow_big=False)
    if g is None:
        return []
    w, h = width(g), len(g) + 2
    frames = []
    for phase in range(5):
        canvas = [["." for _ in range(w)] for _ in range(h)]
        for x in range(w):
            dy = round(1 + math.sin(phase * 1.2 + x * 0.55))
            for y in range(len(g)):
                canvas[y + dy][x] = g[y][x]
        frames.append(["".join(r) for r in canvas])
    frames.append(pad(g, top=1, bottom=1))
    return frames


def frames_matrix(caption: str, rng: random.Random | None = None) -> list[Grid]:
    rng = rng or random.Random()
    w, h = MAX_W - 2, 8
    drops = [(rng.randrange(w), rng.randrange(-h, h)) for _ in range(14)]
    frames = []
    for t in range(5):
        canvas = [["." for _ in range(w)] for _ in range(h)]
        for x, y0 in drops:
            head = y0 + t * 2
            for k, c in enumerate("#=+"):
                y = head - k
                if 0 <= y < h:
                    canvas[y][x] = c
        frames.append(["".join(r) for r in canvas])
    cap = caption_grid(caption)
    if cap:
        frames.append(stack(frames[-1][:2], cap, frames[-1][-2:], gap=0))
    return frames


def frames_flip(text: str) -> list[Grid]:
    g = fit_text(text, allow_big=False) or text_grid("?")
    framed = pad(g, top=1, bottom=1)
    framed = ["." + r + "." for r in framed]
    return [framed, invert(framed), framed, invert(framed)]


def frames_banner(text: str) -> list[Grid] | None:
    """Static banner that fits in one bubble: one line, or two stacked lines."""
    g = fit_text(text, allow_big=False)
    if g is not None:
        return [pad(g, top=1, bottom=1)]
    cap = caption_grid(text)
    if cap is not None:
        return [pad(cap, top=1, bottom=1)]
    return None


# ── more sprites ─────────────────────────────────────────────────────────


def vshift(grid: Grid, dy: int, h: int) -> Grid:
    """Place `grid` dy rows down inside a canvas `h` rows tall (clips top/bottom)."""
    w = width(grid)
    out = ["." * w for _ in range(h)]
    for i, r in enumerate(grid):
        y = dy + i
        if 0 <= y < h:
            out[y] = r
    return out


ROCKET = [
    "....#....",
    "...###...",
    "...#+#...",
    "...###...",
    "..#####..",
    "..#####..",
    "..#####..",
    ".#######.",
    "##.###.##",
    "#..#.#..#",
]
FLAME_SMALL = ["...+=+...", "....+...."]
FLAME_BIG = ["..+===+..", "...+=+..."]

TROPHY = [
    "#############",
    "#.#########.#",
    "#.#########.#",
    ".#.#######.#.",
    "...#######...",
    "....#####....",
    ".....###.....",
    ".....###.....",
    "...#######...",
    "...#######...",
]

THUMBS = [
    "....##.....",
    "...###.....",
    "...###.....",
    "..########.",
    "##.#######.",
    "##.########",
    "##.#######.",
    "##.########",
    "##.#######.",
]

SMILE = [
    "...#####...",
    ".#########.",
    "###########",
    "###.###.###",
    "###.###.###",
    "###########",
    "##.#####.##",
    "###.....###",
    ".#########.",
    "...#####...",
]
SMILE_WINK = SMILE[:3] + ["#######.###", "##...##.###"] + SMILE[5:]

BOLT = [
    ".....##..",
    "....##...",
    "...##....",
    "..######.",
    ".....##..",
    "....##...",
    "...##....",
    "..##.....",
    ".##......",
    "#........",
]

TOMB = [
    "....#####....",
    "..#########..",
    ".###########.",
    ".#####.#####.",
    ".###.....###.",
    ".#####.#####.",
    ".#####.#####.",
    ".###########.",
    ".###########.",
    "#############",
]


def eye_pair(px: int, blink: bool = False) -> Grid:
    if blink:
        one = [".........", ".........", ".........", "#########", ".........", "........."]
    else:
        one = [".#######.", "#########"]
        mid = list("#########")
        mid[px] = mid[px + 1] = "."
        one += ["".join(mid)] * 2 + ["#########", ".#######."]
    return hcat(one, one, gap=3)


def radar(angle_deg: float, blip: bool) -> Grid:
    size, c = 13, 6
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            dx, dy = x - c, y - c
            r = math.hypot(dx, dy)
            ch = "."
            if 5.5 <= r <= 6.5:
                ch = "#"
            elif r < 5.5:
                a = math.degrees(math.atan2(dy, dx)) % 360
                diff = (angle_deg - a) % 360
                if diff < 12:
                    ch = "#"
                elif diff < 45:
                    ch = "+"
            if (x, y) == (c, c):
                ch = "#"
            if blip and (x, y) in ((9, 3), (10, 3), (9, 4), (10, 4)):
                ch = "="
            row.append(ch)
        rows.append("".join(row))
    return rows


def frames_rocket(caption: str) -> list[Grid]:
    h = MAX_H if not caption else 12
    ship_s, ship_b = ROCKET + FLAME_SMALL, ROCKET + FLAME_BIG
    seq = [vshift(ship_s, 1, h), vshift(ship_b, 1, h), vshift(ship_b, -2, h),
           vshift(ship_b, -6, h), vshift(ship_b, -11, h)]
    return captioned(seq, caption or "GO")


def frames_trophy(caption: str) -> list[Grid]:
    seq = []
    for x in (-2, 2, 6, 10, 14):
        g = [list(r) for r in TROPHY]
        for y in range(1, 5):  # diagonal shine across the cup
            for k in (0, 1):
                xx = x + k + y
                if 0 <= xx < len(g[y]) and g[y][xx] == "#":
                    g[y][xx] = "+"
        seq.append(["".join(r) for r in g])
    return captioned(seq, caption or "GG")


def frames_thumbs(caption: str) -> list[Grid]:
    h = len(THUMBS) + 1
    seq = [vshift(THUMBS, 1, h), vshift(THUMBS, 0, h), vshift(THUMBS, 1, h), vshift(THUMBS, 0, h)]
    return captioned(seq, caption)


def frames_smile(caption: str) -> list[Grid]:
    return captioned([SMILE, SMILE_WINK, SMILE, SMILE_WINK, SMILE], caption)


def frames_eyes(caption: str) -> list[Grid]:
    return captioned([eye_pair(3), eye_pair(1), eye_pair(5), eye_pair(3, blink=True), eye_pair(3)], caption)


def frames_bolt(caption: str) -> list[Grid]:
    sky = pad(BOLT, 15, top=1, bottom=1)
    dark = ["." * 15 for _ in sky]
    return captioned([dark, sky, invert(sky), sky, invert(sky), sky], caption)


def frames_rip(caption: str) -> list[Grid]:
    h = len(TOMB)
    rise = [vshift(TOMB, d, h) for d in (8, 5, 2, 0)]
    return captioned(rise, caption or "RIP")


def frames_radar(caption: str) -> list[Grid]:
    seq = [radar(a, blip=a >= 300 or a < 60) for a in (90, 180, 270, 330, 20)]
    return captioned(seq, caption)


def frames_hp(caption: str) -> list[Grid]:
    frames = []
    bar_w = 22
    for hp in (100, 75, 40, 15, 1):
        fill = max(1, round(bar_w * hp / 100))
        inner = ("#" if hp > 30 else "=") * fill + "." * (bar_w - fill)
        bar = ["#" * (bar_w + 2), "#" + inner + "#", "#" + inner + "#", "#" * (bar_w + 2)]
        frames.append(stack(text_grid(str(hp)), bar))
    return captioned(frames, caption)


def frames_clutch(arg: str) -> list[Grid]:
    try:
        n = max(1, min(5, int(arg.strip() or "5")))
    except ValueError:
        n = 5
    g = pad(text_grid(f"1V{n}"), top=1, bottom=1)
    return [g, invert(g), g, invert(g), g]


def frames_marquee(text: str, *, step: int = 3, loops: int = 2) -> list[Grid]:
    """Right-to-left LED scroll in a 26-wide window.

    Each loop but the last scrolls the text fully across. The last loop
    settles: short text stops centred, long text stops on its tail and then
    shows the two-line stacked version so the whole message is readable.
    """
    g = text_grid(text)
    if not g:
        return []
    tw, w = width(g), MAX_W
    finale = frames_banner(text) if tw > w else None
    # long text stops on its tail, starting at a letter edge (glyphs are 5 + 1 gap)
    end = (w - tw) // 2 if tw <= w else -(-(tw - w) // 6) * -6
    xs: list[int] = []
    for _ in range(max(1, loops) - 1):
        xs += list(range(w - step, -tw, -step))
    xs += list(range(w - step, end, -step)) + [end]
    frames = [pad(shift(g, x, w), top=1, bottom=1) for x in xs]
    if finale:
        # Valorant won't redraw an open chat bubble whose height changes on
        # edit, so every frame gets the finale's height.
        h = len(finale[0])
        top = (h - len(frames[0])) // 2
        frames = [["." * w] * top + f + ["." * w] * (h - len(f) - top) for f in frames]
        frames += [pad(finale[0], w) if width(finale[0]) < w else finale[0]]
    return frames
