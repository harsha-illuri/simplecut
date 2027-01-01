"""The film's shape, and a clip's framing in it: zoomed in, moved, and straightened. A slot carries {"frame": {"zoom": 100-400,
"x", "y": -100 to 100 of the room there is, "turn": degrees clockwise}}. The player does the same sum
(desktop/src/player/picture.ts).

In a film that isn't wide, a frame set by hand says which shape it's "for", and counts only there; clips without one are framed by
themselves (engine/follow.py). Those have a `path` instead of x and y: [seconds into the recording, x, y], in a straight line from
one to the next; or only {"fill": true}, the middle of the picture.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

LIMITS = {"zoom": (100, 400), "x": (-100, 100), "y": (-100, 100), "turn": (-20, 20)}
STILL = {"zoom": 100, "x": 0, "y": 0, "turn": 0}
ASPECTS = {"wide": (16, 9), "tall": (9, 16), "classic": (4, 3)}  # as the app calls them: 16:9, 9:16 and 4:3
SHORT = {"720p": 720, "1080p": 1080, "1440p": 1440, "4k": 2160}


def size(aspect: str = "wide", resolution: str = "720p") -> tuple[int, int]:
    """The film's frame in pixels: a resolution is its short side."""
    (a, b), short = ASPECTS[aspect], SHORT[resolution]
    return short * a // min(a, b), short * b // min(a, b)


def own(its: dict, aspect: str = "wide") -> dict:
    """The framing someone gave a clip or a recording, when it was for a film of this shape."""
    f = its.get("frame") or {}
    return {k: v for k, v in f.items() if k != "for"} if f.get("for", "wide") == aspect else {}


def clean(values: dict, aspect: str = "wide") -> dict:
    out = {}
    for k, v in values.items():
        if k == "for":
            continue
        if k not in LIMITS:
            raise ValueError(f"unknown framing {k!r}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k} must be a number")
        lo, hi = LIMITS[k]
        v = round(max(lo, min(hi, v)), 1)
        if v != STILL[k] or k == "zoom" and aspect != "wide":  # there, the whole picture is a choice too
            out[k] = v
    if aspect != "wide":
        return {"zoom": 100, **out, "for": aspect} if out else {}
    return out if "zoom" in out or "turn" in out else {}  # at its full size there's no room to move


@dataclass
class Window:
    """What shows: its size on the film's frame, and the part of the picture it comes from."""
    width: float
    height: float
    w: float
    h: float
    x: float
    y: float
    turn: float


def window(frame: dict, pw: float, ph: float, W: float, H: float) -> Window:
    zoom = max(W / pw, H / ph) if frame.get("fill") else max(1.0, frame.get("zoom", 100) / 100)
    turn = math.radians(frame.get("turn", 0))
    width, height = min(W, pw * zoom), min(H, ph * zoom)
    w, h = width / zoom, height / zoom
    c, s = math.cos(turn), abs(math.sin(turn))
    k = max(1.0, (w * c + h * s) / pw, (w * s + h * c) / ph)  # a turned picture needs a little zoom, or its corners show
    w, h = w / k, h / k
    room_x, room_y = max(0.0, pw - (w * c + h * s)) / 2, max(0.0, ph - (w * s + h * c)) / 2
    return Window(width, height, w, h, frame.get("x", 0) / 100 * room_x, frame.get("y", 0) / 100 * room_y, turn)


def _line(points: list[tuple[float, float]]) -> str:
    """ffmpeg's sum for a value that goes in straight lines through these (time, value)."""
    (_, first), out = points[0], ""
    for (t0, a), (t1, b) in zip(points, points[1:]):
        if abs(b - a) > 1e-3 and t1 > t0:
            out += f"{b - a:+.3f}*clip((t-{t0:.3f})/{t1 - t0:.3f},0,1)"
    return f"{first:.3f}{out}"


def filters(frame: dict, dw: int, dh: int, start: float = 0, speed: float = 1, *, W: int, H: int) -> tuple[str, float]:
    """ffmpeg's crop and rotate for a video of dw x dh on a W x H film, and the shape of what's left. `start` and `speed`: which
    second of the recording the clip starts at and how fast it plays, for a framing that moves."""
    even = lambda v, most: max(2, min(most, 2 * round(v / 2)))  # noqa: E731
    path = frame.get("path") or []
    moves = len(path) > 1
    if path and not moves:
        frame = {**frame, "x": path[0][1], "y": path[0][2]}
    if moves:  # the picture moves by whole pixels: make them small ones, so it glides
        fit = min(W / dw, H / dh)
        win = window(frame, dw * fit, dh * fit, W, H)
        less = [min(1, win.width / (win.w / fit)), min(1, win.height / (win.h / fit))]  # a 4K video comes down to the film's size first
        finer = [(3 if min(W, H) <= 1080 else 2) if any(abs(p[i] - path[0][i]) > 0.05 for p in path) else 1 for i in (1, 2)]
        dw, dh = (even(v * k * m, 1 << 15) for v, k, m in zip((dw, dh), less, finer))
        w, h = (even(v / fit * k * m, most) for v, k, m, most in zip((win.w, win.h), less, finer, (dw, dh)))
        x, y = (_line([((p[0] - start) / speed, room / 2 * (1 + p[i] / 100)) for p in path]) for i, room in ((1, dw - w), (2, dh - h)))
        return (f"scale={dw}:{dh}:flags=bicubic,crop={w}:{h}:'{x}':'{y}':exact=1,"
                f"scale={even(w / finer[0], w)}:{even(h / finer[1], h)}:flags=area,setsar=1", win.width / win.height)
    fit = min(W / dw, H / dh)
    win = window(frame, dw * fit, dh * fit, W, H)
    w, h, x, y = (v / fit for v in (win.w, win.h, win.x, win.y))
    c, s = math.cos(win.turn), abs(math.sin(win.turn))
    bw, bh = even(w * c + h * s, dw), even(w * s + h * c, dh)
    left = max(0, min(dw - bw, round(dw / 2 + x - bw / 2)))
    top = max(0, min(dh - bh, round(dh / 2 + y - bh / 2)))
    out = f"crop={bw}:{bh}:{left}:{top}:exact=1"
    if win.turn:
        out += f",rotate={win.turn:.6f}:ow={even(w, bw)}:oh={even(h, bh)}"
    return out, win.width / win.height
