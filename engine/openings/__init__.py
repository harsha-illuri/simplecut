"""Opening titles: a picture that fills the frame, in moving layers, with the person's words in it.

Each folder in `art` is one opening: `plate.webp` (the empty background), numbered pieces cut out of the picture (each a
see-through webp), `thumb.webp`, and `about.json`, which says where the pieces go, how they move, and where there is room
for words. Everything is drawn for a 3840x2160 frame and made smaller for the preview. A frame depends only on its time,
so frames can be drawn side by side, and the preview and the export show the same film.

`about.json`: name, group, style, box (x, y, width, height of the room for words, as parts of the frame), align, ink, font,
weight, track, lead, behind (the words stand behind what's on the ground), air, and parts: file, x, y, w, h (in 4K pixels),
moves, and `center` for fireworks.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import threading
import zlib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from engine.framing import size
from spike.files import read_text
from spike import ff
from spike.system import replace_file

HERE = Path(__file__).parent
ART = HERE / "art"
FONTS = HERE / "fonts"
OWN = HERE.parent / "Onest-Variable.ttf"
FPS = 30
SECONDS = (3, 20)
USUAL_S = 5
CARD_SECONDS, CARD_USUAL_S = (2, 10), 3  # a chapter's card, the simple version of an opening
CARD_BOX = (0.2, 0.3, 0.6, 0.4)
VERSION = 5
_making = threading.Lock()  # the player can ask for the same preview twice at once
KEEP = 120  # previews; an older one is made again in a second
OWN_GROUP = "Made for you"  # pictures painted for this person's films (engine/painter.py), kept in their library
GROUPS = ("Holidays", "Life events", "Trips", "Seasons")
ART_W, ART_H = 3840, 2160


_own: dict[str, dict] = {}
_own_folder: Path | None = None


def use(folder: Path) -> None:
    """The library's own pictures, from now on. Newest first."""
    global _own_folder
    _own_folder = folder
    _own.clear()
    found = []
    for f in folder.glob("own-*/about.json"):
        try:
            found.append((f.stat().st_mtime, f.parent.name, json.loads(read_text(f))))
        except (OSError, ValueError):
            continue  # half a picture: it was never offered
    _own.update({k: t for _, k, t in sorted(found, key=lambda x: -x[0])})


def add(key: str) -> None:
    """A picture that was just painted into the library's folder."""
    mine = {key: json.loads(read_text(_own_folder / key / "about.json")), **_own}
    _own.clear()
    _own.update(mine)


def forget(key: str) -> None:
    _own.pop(key, None)


def folder(key: str) -> Path:
    return _own_folder / key if key in _own else ART / key


def themes() -> dict[str, dict]:
    """Every opening there is, in the order they're offered: the person's own, then those that come with SimpleCut."""
    return {**_own, **built_in()} if _own else built_in()


@functools.cache
def built_in() -> dict[str, dict]:
    out = {}
    for f in sorted(ART.glob("*/about.json")):
        out[f.parent.name] = json.loads(read_text(f))
    return dict(sorted(out.items(), key=lambda x: (GROUPS.index(x[1]["group"]), x[1].get("order", 999), x[0])))


def offered() -> list[dict]:
    return [{"key": k, **{f: t[f] for f in ("name", "group", "style")}} for k, t in themes().items()]


@functools.lru_cache(maxsize=32)
def simpler(key: str) -> dict:
    """A theme as a chapter's card: the same background and lettering with the words in the middle, nothing in the air, and
    at most two of its pieces, peeking in from the edges. A piece that would reach the words is moved out until it doesn't."""
    import cv2
    t, small = themes()[key], 16
    if key in _own and not t["parts"]:  # a painting that stayed whole: its words go where it was left empty
        return {**t, "rest": 0.5, "air": None}
    W, H = ART_W // small, ART_H // small
    words = slice(int(H * 0.3), int(H * 0.72)), slice(int(W * 0.17), int(W * 0.83))
    found = []
    for n, p in enumerate(t["parts"]):
        if p["moves"] not in ("ground", "branch", "hang", "frame"):
            continue
        x, y, w, h = (round(p[k] / small) for k in "xywh")
        shape = np.asarray(Image.open(folder(key) / p["file"]).convert("RGBA").getchannel("A").resize((max(1, w), max(1, h))), np.float32) / 255
        near = 0.02 * W
        top, bottom, left, right = y < near, y + h > H - near, x < near, x + w > W - near
        # out through an edge it touches, unless that would pull it away from the opposite one, where it is cut off
        ways = [(dx, dy) for dx in (0, -1, 1) for dy in (0, -1, 1) if (dx or dy)
                and (dx == 0 or (left and not right if dx < 0 else right and not left))
                and (dy == 0 or (top and not bottom if dy < 0 else bottom and not top))]
        tries = [(1.0, dx * out * w, dy * out * h) for dx, dy in ways for out in np.arange(0, 0.75, 0.05)]
        if left and right or top and bottom:  # it surrounds the words: grow it away from them
            low = H if bottom and not top else 0 if top and not bottom else H / 2
            tries += [(z, (W / 2 - x) * (1 - z), (low - y) * (1 - z)) for z in np.arange(1, 1.75, 0.05)]
        best = None
        for z, sx, sy in tries:
            put = cv2.warpAffine(shape, np.float32([[z, 0, x + sx], [0, z, y + sy]]), (W, H))
            shows = float(put.sum())
            if put[words].sum() < 6 and shows > 0.012 * W * H and shows > shape.sum() * 0.3 and (best is None or shows > best[0]):
                best = shows, z, sx, sy, "left" if (put.sum(0) * np.arange(W)).sum() / shows < W / 2 else "right"
        if best:
            shows, z, sx, sy, side = best
            at = {"x": p["x"] + sx * small, "y": p["y"] + sy * small, "w": p["w"] * z, "h": p["h"] * z}
            found.append((shows, side, n, {k: v for k, v in p.items() if k != "center"} | at))
    found.sort(key=lambda f: -f[0])
    keep = found[:1] + [f for f in found[1:] if f[1] != found[0][1]][:1]
    return {**t, "box": CARD_BOX, "align": "center", "rest": 0.5, "air": None, "behind": False,
            "parts": [f[3] for f in sorted(keep, key=lambda f: f[2])]}


# --- letters -------------------------------------------------------------------------

@functools.lru_cache(maxsize=64)
def font(name: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(OWN if name == "Onest" else FONTS / f"{name}.ttf"), size)
    try:
        axes = f.get_variation_axes()
    except OSError:  # a typeface with one weight
        return f
    values = []
    for a in axes:
        kind = a["name"].decode().lower()
        if "weight" in kind:
            values.append(min(a["maximum"], max(a["minimum"], weight or 600)))
        elif "optical" in kind:
            values.append(a["maximum"])
        else:
            values.append(a["default"])
    f.set_variation_by_axes(values)
    return f


@functools.lru_cache(maxsize=4096)
def _has(name: str, letter: str) -> bool:
    f = font(name, 40)
    return letter.isspace() or bytes(f.getmask(letter)) != bytes(f.getmask("\U0010ffff"))


def typeface(name: str, text: str) -> str:
    """A display typeface that lacks one of these letters gives way to the app's own."""
    return name if all(_has(name, c) for c in set(text)) else "Onest"


def width(text: str, f: ImageFont.FreeTypeFont, track: float) -> float:
    return f.getlength(text) + track * f.size * max(0, len(text) - 1)


def breaks(words: list[str], n: int) -> Iterator[list[str]]:
    """Every way to put these words on n lines."""
    if n == 1:
        yield [" ".join(words)]
        return
    for i in range(1, len(words) - n + 2):
        for rest in breaks(words[i:], n - 1):
            yield [" ".join(words[:i]), *rest]


def fit(text: str, name: str, weight: int | None, w: float, h: float, lead: float, track: float, most: float) -> tuple[list[str], int]:
    """The lines and the type size that fill w x h best, on one to three lines."""
    words, best = text.split(), ([text], 1)
    probe = font(name, 100, weight)
    for n in range(1, min(3, len(words)) + 1):
        lines = min(breaks(words, n), key=lambda ls: max(width(x, probe, track) for x in ls)) if len(words) <= 24 else _even(words, n)
        wide = max(width(x, probe, track) for x in lines) / 100
        size = min(w / max(wide, 1e-6), h / (0.95 + lead * (n - 1)), most)
        if size > best[1] * 1.12:  # another line has to be worth it
            best = (lines, max(1, int(size)))
    lines, size = best
    while size > 8 and max(width(x, font(name, size, weight), track) for x in lines) > w:  # small type runs a little wider
        size -= 1
    return lines, size


def _even(words: list[str], n: int) -> list[str]:
    each = math.ceil(len(words) / n)
    return [" ".join(words[i:i + each]) for i in range(0, len(words), each)]


def letters(text: str, f: ImageFont.FreeTypeFont, track: float, ink: tuple[int, int, int]) -> tuple[np.ndarray, int, int]:
    """One line as a picture (its colors already times its alpha), with the padding around it and its height above the line."""
    pad, (up, down) = round(f.size * 0.3), f.getmetrics()
    m = Image.new("L", (math.ceil(width(text, f, track)) + 2 * pad, up + down + 2 * pad))
    pen = ImageDraw.Draw(m)
    if not track:
        pen.text((pad, pad), text, font=f, fill=255)
    else:
        for i, c in enumerate(text):
            pen.text((pad + f.getlength(text[:i + 1]) - f.getlength(c) + track * f.size * i, pad), c, font=f, fill=255)
    a = np.asarray(m, np.float32)[..., None] / 255
    return np.concatenate([a * np.array(ink[::-1], np.float32), a], 2), pad, up


# --- movement ------------------------------------------------------------------------

def ease(t: float) -> float:
    return 1 - (1 - min(1.0, max(0.0, t))) ** 4


def soft(t: float) -> float:
    u = min(1.0, max(0.0, t))
    return u * u * (3 - 2 * u)


def about(cx: float, cy: float, z: float = 1, rot: float = 0, dx: float = 0, dy: float = 0, zy: float | None = None) -> np.ndarray:
    """Grow and turn around a point, then shift."""
    c, s, zy = math.cos(rot), math.sin(rot), z if zy is None else zy
    return np.array([[c * z, -s * zy, cx + dx - c * z * cx + s * zy * cy], [s * z, c * zy, cy + dy - s * z * cx - c * zy * cy]])


def over(dst: np.ndarray, pic: np.ndarray, m: np.ndarray, alpha: float = 1) -> None:
    """Lay a picture (BGRA, colors times alpha) on the frame, moved by m."""
    import cv2
    if alpha <= 0:
        return
    H, W = dst.shape[:2]
    h, w = pic.shape[:2]
    corners = m[:, :2] @ np.array([[0, w, 0, w], [0, 0, h, h]]) + m[:, 2:]
    x0, y0 = np.maximum(0, np.floor(corners.min(1)).astype(int) - 1)
    x1, y1 = np.minimum((W, H), np.ceil(corners.max(1)).astype(int) + 2)
    if x1 <= x0 or y1 <= y0:
        return
    m = m.copy()
    m[:, 2] -= (x0, y0)
    small = abs(np.linalg.det(m[:, :2])) < 0.3
    got = cv2.warpAffine(pic, m, (int(x1 - x0), int(y1 - y0)), flags=cv2.INTER_AREA if small else cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    if alpha < 1:
        got *= alpha
    part = dst[y0:y1, x0:x1]
    part *= 1 - got[..., 3:]
    part += got[..., :3]


AIR = {  # how many, how large (in 720ths of the frame), how fast they fall (up when negative), and what they look like
    "snow": dict(n=110, size=5, speed=60, wind=10, shape="dot", alpha=0.95, colors=("#ffffff",)),
    "sparks": dict(n=34, size=4, speed=-24, wind=3, shape="glow", alpha=0.9, colors=("#ffd27a", "#ffb347", "#ffe9b8")),
    "confetti": dict(n=44, size=6, speed=62, wind=6, shape="flake", alpha=1, colors=("#ffc94a", "#ff6f61", "#3fb7b0", "#fff3dc", "#6b7bd6")),
    "petals": dict(n=26, size=7, speed=42, wind=16, shape="flake", alpha=0.95, colors=("#f6b9c0", "#f0a0a8", "#fff0ee")),
    "leaves": dict(n=14, size=10, speed=58, wind=18, shape="flake", alpha=1, colors=("#c8541f", "#dd8a2a", "#8a3514")),
    "bubbles": dict(n=22, size=6, speed=-46, wind=2, shape="dot", alpha=0.35, colors=("#dff6ff",)),
}


class Opening:
    """One opening with its words, ready to draw any of its frames."""

    def __init__(self, key: str, text: str, note: str, w: int, h: int, seconds: float, card: bool = False):
        import cv2
        t = self.about = simpler(key) if card else themes()[key]
        self.card = card
        self.w, self.h, self.u, self.seconds = w, h, min(w, h) / 720, seconds
        files, full = folder(key), h / ART_H  # the background fills the height; a narrower film shows the middle of it
        plate = np.asarray(Image.open(files / "plate.webp").convert("RGB"))[..., ::-1]
        wide = max(w, round(ART_W * full))
        plate = cv2.resize(plate, (wide, h), interpolation=cv2.INTER_AREA) if plate.shape[1] != wide else plate
        self.plate = plate[:, (wide - w) // 2:(wide - w) // 2 + w].copy()
        self.narrow = w < 0.98 * wide
        rng = np.random.default_rng(zlib.crc32(key.encode()))
        self.parts = []
        for i, p in enumerate(t["parts"]):
            pic = np.asarray(Image.open(files / p["file"]).convert("RGBA"), np.float32)[..., [2, 1, 0, 3]].copy()
            pic[..., 3] /= 255
            pic[..., :3] *= pic[..., 3:]
            s, x, y = self._place(p, pic[..., 3])
            size = max(1, round(p["w"] * s)), max(1, round(p["h"] * s))
            if size != (pic.shape[1], pic.shape[0]):
                pic = cv2.resize(pic, size, interpolation=cv2.INTER_AREA)
            cx, cy = (at + (c - p[k]) * s for at, k, c in zip((x, y), "xy", p.get("center", (p["x"] + p["w"] / 2, p["y"] + p["h"] / 2))))
            self.parts.append({"pic": pic, "x": x, "y": y, "w": size[0], "h": size[1], "cx": cx, "cy": cy, "moves": p["moves"], "n": i,
                               "side": -1 if cx < w / 2 else 1, "phase": rng.uniform(0, 6.28), "late": rng.uniform(0.05, 0.4)})
        bursts = sorted((p for p in self.parts if p["moves"] == "burst"), key=lambda p: p["cx"])
        for i, p in enumerate(bursts):  # one after another, left, right, then the middle
            p["turn"] = (0, 2, 1, 3, 4)[i] if len(bursts) == 3 else i
        self.behind = bool(t.get("behind"))
        self._words(text, note)
        self._air(rng)

    def _place(self, p: dict, alpha: np.ndarray) -> tuple[float, float, float]:
        """A piece's size and place. The pictures were made for a wide film: in a narrower one each piece keeps to the edges it
        came from, a little smaller, which leaves the room above the ground for the words."""
        full = self.h / ART_H
        if not self.narrow:
            return full, p["x"] * full, p["y"] * full
        near, right, bottom = 40, ART_W - p["x"] - p["w"], ART_H - p["y"] - p["h"]
        s = full * min(1, max(0.58, 1.15 * (self.w / self.h) * ART_H / ART_W))
        cut = (alpha[0] > 0.5).mean()  # how much of its top is cut off by the edge: a small one would show that cut
        if p["y"] < near and bottom < near and cut > (0.5 if p["moves"] == "ground" else 0.02):
            s = full
        if p["x"] < near and right < near:
            # a landscape shows its middle; where that's empty, the side with more in it
            seen, across = alpha.mean(0), np.arange(alpha.shape[1]) * p["w"] / alpha.shape[1] + p["x"]
            shows = self.w / s
            left = max(np.linspace(0, max(0, ART_W - shows), 13),
                       key=lambda at: seen[(across >= at) & (across < at + shows)].sum() / (seen.sum() + 1e-6) - 0.5 * abs(at + shows / 2 - ART_W / 2) / ART_W)
            x = (p["x"] - left) * s
        elif p["x"] < near:
            x = p["x"] * s
        elif right < near:
            x = self.w - (right + p["w"]) * s
        else:
            x = (p["x"] + p["w"] / 2) / ART_W * self.w - p["w"] * s / 2
        low = bottom < near or p["y"] >= near and p["y"] + p["h"] / 2 > ART_H / 2
        return s, x, self.h - (bottom + p["h"]) * s if low else p["y"] * s

    def _box(self) -> tuple[float, float, float, float]:
        """Where the words go, in parts of the frame. In a tall film: the emptiest stretch of it, near the middle. When even that
        is half full, the words come to the front."""
        if self.w >= self.h:
            return self.about["box"]
        small, taken = 24, np.zeros((self.h // 24 + 1, self.w // 24 + 1), np.float32)
        for p in self.parts:
            m = np.array([[1, 0, p["x"]], [0, 1, p["y"]]], float) / small
            over(into := np.zeros((*taken.shape, 3), np.float32), np.repeat(p["pic"][..., 3:], 4, 2), m)
            taken = np.maximum(taken, into[..., 0])
        rows, high = taken[:, round(taken.shape[1] * 0.08):round(taken.shape[1] * 0.92)].mean(1), 0.26 if self.card else 0.3
        n = round(high * len(rows))
        at = min(range(round(0.1 * len(rows)), round(0.86 * len(rows)) - n), key=lambda i: rows[i:i + n].mean() + 0.25 * abs((i + n / 2) / len(rows) - 0.4))
        self.behind = self.behind and rows[at:at + n].mean() < 0.15
        return 0.08, at / len(rows), 0.84, high

    # words

    def _words(self, text: str, note: str) -> None:
        t, u = self.about, self.u
        bx, by, bw, bh = (v * d for v, d in zip(self._box(), (self.w, self.h, self.w, self.h)))
        lead, track = t.get("lead", 0.98), t.get("track", 0)
        ink = tuple(int(t["ink"][i:i + 2], 16) for i in (1, 3, 5))
        self.rows, note_h = [], 0
        if note:
            small, face = round(26 * u), "Onest"
            while small > 9 * u and width(note.upper(), font(face, small, 550), 0.14) > bw:
                small -= 1
            note_h = small * 2.6
        name = typeface(t["font"], text)
        room = lambda: fit(text, name, t.get("weight"), bw, bh - note_h, lead, track, (108 if self.card else 210) * u)  # noqa: E731
        lines, size = room()
        f = font(name, size, t.get("weight"))
        if note and (deep := f.getbbox(lines[-1], anchor="ls")[3] + small * 1.4) > note_h:  # the tail of a large y would reach into the note
            note_h = deep
            lines, size = room()
            f = font(name, size, t.get("weight"))
        tall = size * (0.85 + lead * (len(lines) - 1)) + note_h
        y, align = by + (bh - tall) * t.get("rest", 0.5), t.get("align", "center")
        self.middle = (bx + (bw / 2 if align == "center" else 0), y + tall / 2)
        start = lambda wide: bx + (bw - wide) / 2 if align == "center" else bx
        for i, line in enumerate(lines):
            pic, pad, up = letters(line, f, track, ink)
            self.rows.append({"pic": pic, "x": start(width(line, f, track)) - pad, "y": y + i * size * lead - pad - (up - size * 0.85),
                              "size": size, "shows": int(up + size * 0.32 + pad)})
        self.note = None
        if note:
            f = font(face, small, 550)
            pic, pad, up = letters(note.upper(), f, 0.14, ink)
            self.note = {"pic": pic, "x": start(width(note.upper(), f, 0.14)) - pad, "y": y + tall - pad - up}
        self.shade = None
        if t["style"] == "paper":  # cut paper throws a shadow, so its letters do too
            self.shade = [self._shadow(r["pic"]) for r in self.rows]

    def _shadow(self, pic: np.ndarray) -> np.ndarray:
        import cv2
        out = np.zeros_like(pic)
        near, far = (cv2.GaussianBlur(pic[..., 3], (0, 0), r * self.u) for r in (2, 7))
        out[..., 3] = np.maximum(near * 0.28, far * 0.34)
        return out

    def _draw_words(self, frame: np.ndarray, t: float) -> None:
        z, u = 1 + 0.02 * t / self.seconds, self.u
        m = lambda x, y: about(*self.middle, z) @ np.array([[1, 0, x], [0, 1, y], [0, 0, 1]])
        for i, r in enumerate(self.rows):
            e = ease((t - (0.15 if self.card else 0.5) - i * 0.17) / (0.9 if self.card else 1.15))
            if e <= 0:
                continue
            down = (1 - e) * r["size"] * 1.08  # it rises out of its own line
            shows = max(1, min(r["pic"].shape[0], round(r["shows"] - down)))
            if self.shade:
                over(frame, self.shade[i][:shows], m(r["x"] + 3 * u, r["y"] + down + 6 * u), e ** 3)
            over(frame, r["pic"][:shows], m(r["x"], r["y"] + down))
        if self.note:
            e = ease((t - 1.3) / 0.9)
            over(frame, self.note["pic"], m(self.note["x"], self.note["y"] + (1 - e) * 10 * u), e)

    # what hangs in the air

    def _air(self, rng: np.random.Generator) -> None:
        self.air = AIR.get(self.about.get("air") or "")
        self.bits = []
        for _ in range(self.air["n"] if self.air else 0):
            c = self.air["colors"][rng.integers(len(self.air["colors"]))]
            self.bits.append((rng.uniform(0.35, 1), rng.uniform(-0.03, 1.03) * self.w, rng.uniform(0, 1.15) * self.h, rng.uniform(0, 6.28),
                              np.array([int(c[i:i + 2], 16) for i in (5, 3, 1)], np.float32)))

    def _draw_air(self, frame: np.ndarray, t: float, near: bool) -> None:
        import cv2
        a, u, w, h = self.air, self.u, self.w, self.h
        for depth, x, y, phase, color in self.bits:
            if (depth > 0.72) != near:
                continue
            yy = (y + a["speed"] * u * depth * t) % (h * 1.15) - h * 0.08
            xx = x + (math.sin(t * 1.1 + phase) * 14 + a["wind"] * t) * depth * u
            r = max(0.6, a["size"] * u * depth)
            x0, y0, x1, y1 = int(xx - 2 * r - 2), int(yy - 2 * r - 2), int(xx + 2 * r + 3), int(yy + 2 * r + 3)
            if x0 < 0 or y0 < 0 or x1 >= w or y1 >= h:
                continue
            m, at = np.zeros((y1 - y0, x1 - x0), np.float32), (int((xx - x0) * 16), int((yy - y0) * 16))
            alpha = min(1, t / 0.8) * a["alpha"]
            if a["shape"] == "flake":  # it turns over as it falls
                flat = max(8, int(r * 16 * abs(math.sin(t * 2.2 + phase)) * 0.8))
                cv2.ellipse(m, at, (int(r * 16), flat), math.degrees(phase + t), 0, 360, 1.0, -1, cv2.LINE_AA, 4)
            else:
                cv2.circle(m, at, int(r * 16), 1.0, -1, cv2.LINE_AA, 4)
            if a["shape"] == "glow":
                m = cv2.GaussianBlur(m, (0, 0), max(0.6, r * 0.45))
                alpha *= 0.55 + 0.45 * math.sin(t * 3 + phase)
            m = (m * alpha)[..., None]
            part = frame[y0:y1, x0:x1]
            part *= 1 - m
            part += color * m

    # the pieces

    def _move(self, p: dict, t: float) -> tuple[np.ndarray, float]:
        u, W, H, cx, cy, ph = self.u, self.w, self.h, p["cx"], p["cy"], p["phase"]
        whole, e, wave = t / self.seconds, ease((t - 0.1 - p["late"]) / 1.5), lambda speed: math.sin(t * speed + ph)
        moves = p["moves"]
        if moves == "ground":
            return about(W / 2, H * 0.62, 1.03 + 0.05 * whole, dy=(1 - ease(t / 1.3)) * 38 * u), 1
        if moves == "frame":  # opens towards you
            return about(W / 2, H / 2, 1.0 + 0.10 * soft(whole) + 0.03 * ease(t / 1.6)), 1
        if moves == "burst":
            s = t - 0.15 - p["turn"] * 0.45
            grown = ease(s / 1.3)
            shine = 1 if s < 1.5 else 0.88 + 0.12 * math.sin(t * 8 + ph)
            return about(cx, cy, 0.1 + 0.9 * grown + 0.02 * max(0, s), dy=4 * u * max(0, s - 1.2)), min(1, max(0, s / 0.2)) * shine
        if moves == "rise":
            return about(cx, p["y"] + p["h"], 1, wave(0.9) * 0.03, wave(0.7) * 6 * u, (1 - e) * (H - p["y"] + 60 * u) * 0.8 + (wave(1.1) * 7 - 7 * t) * u), 1
        if moves == "fall":
            return about(cx, cy, 1, (1 - e) * 2.2 * p["side"] + wave(1.3) * 0.09, (wave(1.1) * 9 + (1 - e) * 90 * p["side"]) * u,
                         -(1 - e) * (p["y"] + p["h"] + 80 * u) + (wave(0.8) * 6 + 4 * t) * u), 1
        if moves == "fly":
            flap = 0.86 + 0.18 * math.sin(t * 10 + ph)
            return about(cx, cy, 1, wave(2) * 0.06, ((1 - e) * 320 * p["side"] + wave(1.6) * 14) * u, ((e - 1) * 60 + math.cos(t * 1.9 + ph) * 10) * u, flap), 1
        if moves == "glide":
            return about(cx, cy, 1, wave(1.2) * 0.02, ((1 - e) * 260 + 5 * t) * p["side"] * u, wave(1.1) * 6 * u), 1
        if moves == "branch":  # it sways from where it enters the frame
            left = p["side"] < 0
            return about(0 if left else W, 0 if cy < H / 2 else H, 1.02, wave(1.1) * 0.015 + (1 - ease(t / 1.6)) * 0.14 * p["side"]), 1
        if moves == "toss":
            return about(cx, cy, 1, (1 - e) * 2.4 * p["side"] + wave(1.2) * 0.07, 0, (1 - e) * (H - p["y"] + 80 * u) + (wave(1.1) * 8 - 5 * t) * u), 1
        if moves == "hang":
            sway = 0.03 * min(1, 0.35 * W / p["w"])  # a wide string of lights hardly turns
            return about(cx, min(0, p["y"]), 1.01, wave(1.4) * sway * (1 + 2 * (1 - e)), 0, -(1 - e) * (p["y"] + p["h"] + 30 * u)), 1
        if moves == "float":
            edge = min(p["x"], W - p["x"] - p["w"]) < W * 0.12
            return about(cx, cy, 1 + 0.03 * whole, wave(1) * 0.02, ((1 - e) * (p["w"] * 0.7 + 60 * u) if edge else 0) * p["side"], wave(1.2) * 5 * u), min(1, e * 1.6)
        return about(W / 2, H / 2, 1 + 0.03 * soft(whole)), 1  # still

    def _keep_out(self, p: dict, m: np.ndarray) -> np.ndarray:
        """A piece the frame cuts off keeps its cut edge outside the frame, however it turns."""
        x, y, r, b, near = p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"], 3 * self.w / ART_W + 1
        at = lambda px, py: m[:, :2] @ (px, py) + m[:, 2]
        m = m.copy()
        if x < near:
            m[0, 2] -= max(0, at(x, y)[0], at(x, b)[0])
        elif r > self.w - near:
            m[0, 2] += max(0, self.w - min(at(r, y)[0], at(r, b)[0]))
        if p["moves"] in ("branch", "float", "glide", "fly", "still"):
            if y < near:
                m[1, 2] -= max(0, at(x, y)[1], at(r, y)[1])
            elif b > self.h - near:
                m[1, 2] += max(0, self.h - min(at(x, b)[1], at(r, b)[1]))
        return m

    def _draw_part(self, frame: np.ndarray, p: dict, t: float) -> None:
        m, alpha = self._move(p, t)
        m = self._keep_out(p, m)
        over(frame, p["pic"], m @ np.array([[1, 0, p["x"]], [0, 1, p["y"]], [0, 0, 1]]), alpha)

    def frame(self, t: float) -> np.ndarray:
        """The picture at a time, as BGR bytes."""
        import cv2
        closer = about(self.w / 2, self.h / 2, 1.0 + 0.03 * t / self.seconds)
        out = cv2.warpAffine(self.plate, closer, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT).astype(np.float32)
        ground = [p for p in self.parts if p["moves"] in ("ground", "frame")]
        for p in self.parts:
            if p["moves"] not in ("ground", "frame"):
                self._draw_part(out, p, t)
        self._draw_air(out, t, near=False)
        if self.behind:
            self._draw_words(out, t)
        for p in ground:
            self._draw_part(out, p, t)
        if not self.behind:
            self._draw_words(out, t)
        self._draw_air(out, t, near=True)
        return np.clip(out, 0, 255).astype(np.uint8)


def frames(key: str, text: str, note: str, card: bool, w: int, h: int, count: int) -> Iterator[bytes]:
    """Every frame in order, drawn a few at a time."""
    o = Opening(key, text, note, w, h, count / FPS, card)
    most = max(2, min(8, (os.cpu_count() or 4) - 2))
    with ThreadPoolExecutor(most) as pool:
        ahead = [pool.submit(o.frame, i / FPS) for i in range(min(count, most * 2))]
        for i in range(count):
            yield ahead.pop(0).result().tobytes()
            if (n := i + most * 2) < count:
                ahead.append(pool.submit(o.frame, n / FPS))


def still(key: str, text: str, note: str, card: bool, out: Path, aspect: str = "wide") -> Path:
    """The picture with these words in it, small, for choosing between titles."""
    import cv2
    name = hashlib.sha1(json.dumps([VERSION, key, text, note, card, themes()[key], *([aspect] if aspect != "wide" else [])], sort_keys=True).encode()).hexdigest()[:16]
    f = out / f"title-{name}.jpg"
    if not f.exists():
        out.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{threading.get_ident()}.tmp.jpg")
        w, h = size(aspect)
        picture = Opening(key, text, note, w, h, USUAL_S, card).frame(3.2)
        Image.fromarray(cv2.resize(picture, (w // 2, h // 2), interpolation=cv2.INTER_AREA)[..., ::-1]).save(tmp, quality=88)
        replace_file(tmp, f)
        for old in sorted(out.glob("title-*.jpg"), key=lambda f: f.stat().st_mtime)[:-KEEP]:
            old.unlink(missing_ok=True)
    return f


def preview(title: dict, count: int, folder: Path, aspect: str = "wide") -> Path:
    """The opening as a small silent video for the player, made once."""
    card = title.get("place") == "card"
    key = json.dumps([VERSION, title["theme"], title["text"], title["note"], count, themes()[title["theme"]], card, *([aspect] if aspect != "wide" else [])], sort_keys=True)
    out = folder / f"opening-{hashlib.sha1(key.encode()).hexdigest()[:16]}.mp4"
    with _making:
        if not out.exists():
            folder.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(".tmp.mp4")
            w, h = size(aspect)
            ff.feed(frames(title["theme"], title["text"], title["note"], card, w, h, count), w, h, FPS,
                    "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-g", "15", "-movflags", "+faststart", tmp)
            replace_file(tmp, out)
            for old in sorted(folder.glob("opening-*.mp4"), key=lambda f: f.stat().st_mtime)[:-KEEP]:
                old.unlink(missing_ok=True)
    return out
