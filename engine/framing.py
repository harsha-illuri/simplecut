"""A clip's framing: zoomed in, moved, and straightened. A slot carries {"frame": {"zoom": 100-400, "x", "y": -100 to
100 of the room there is, "turn": degrees clockwise}}. The player does the same sum (desktop/src/player/picture.ts).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

LIMITS = {"zoom": (100, 400), "x": (-100, 100), "y": (-100, 100), "turn": (-20, 20)}
STILL = {"zoom": 100, "x": 0, "y": 0, "turn": 0}


def clean(values: dict) -> dict:
    out = {}
    for k, v in values.items():
        if k not in LIMITS:
            raise ValueError(f"unknown framing {k!r}")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k} must be a number")
        lo, hi = LIMITS[k]
        v = round(max(lo, min(hi, v)), 1)
        if v != STILL[k]:
            out[k] = v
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
    zoom, turn = max(1.0, frame.get("zoom", 100) / 100), math.radians(frame.get("turn", 0))
    width, height = min(W, pw * zoom), min(H, ph * zoom)
    w, h = width / zoom, height / zoom
    c, s = math.cos(turn), abs(math.sin(turn))
    k = max(1.0, (w * c + h * s) / pw, (w * s + h * c) / ph)  # a turned picture needs a little zoom, or its corners show
    w, h = w / k, h / k
    room_x, room_y = max(0.0, pw - (w * c + h * s)) / 2, max(0.0, ph - (w * s + h * c)) / 2
    return Window(width, height, w, h, frame.get("x", 0) / 100 * room_x, frame.get("y", 0) / 100 * room_y, turn)


def filters(frame: dict, dw: int, dh: int, W: int, H: int) -> tuple[str, float]:
    """ffmpeg's crop and rotate for a video of dw x dh on a W x H film, and the shape of what's left."""
    fit = min(W / dw, H / dh)
    win = window(frame, dw * fit, dh * fit, W, H)
    w, h, x, y = (v / fit for v in (win.w, win.h, win.x, win.y))
    c, s = math.cos(win.turn), abs(math.sin(win.turn))
    even = lambda v, most: max(2, min(most, 2 * round(v / 2)))  # noqa: E731
    bw, bh = even(w * c + h * s, dw), even(w * s + h * c, dh)
    left = max(0, min(dw - bw, round(dw / 2 + x - bw / 2)))
    top = max(0, min(dh - bh, round(dh / 2 + y - bh / 2)))
    out = f"crop={bw}:{bh}:{left}:{top}:exact=1"
    if win.turn:
        out += f",rotate={win.turn:.6f}:ow={even(w, bw)}:oh={even(h, bh)}"
    return out, win.width / win.height
