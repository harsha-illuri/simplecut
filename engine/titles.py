"""Words over a clip's first seconds, drawn as a see-through picture of the whole film frame. The preview and the export
lay the same picture over the clip and fade it in and out. A slot carries {"title": {"text", "note", "place": "middle"
or "corner", "seconds"}}.
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = Path(__file__).with_name("Onest-Variable.ttf")
PLACES = ("middle", "corner")
FADE_S = 0.5
SECONDS = 4
VERSION = 1
MOST = 80


def clean(title: dict | None) -> dict:
    if not title:
        return {}
    text, note = (" ".join(str(title.get(k) or "").split()) for k in ("text", "note"))
    if not text and not note:
        return {}
    if len(text) > MOST or len(note) > MOST:
        raise ValueError(f"a title can have up to {MOST} characters a line")
    place = title.get("place") or "middle"
    if place not in PLACES:
        raise ValueError("a title goes in the middle or in the corner")
    seconds = title.get("seconds") or SECONDS
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 20:
        raise ValueError("a title shows for 1 to 20 seconds")
    return {"text": text or note, "note": note if text else "", "place": place, "seconds": seconds}


def chapter(name: str) -> str:
    """A chapter's name as the app shows it (chapterTitle in desktop/src/renderer/app/words.ts)."""
    def day(m: re.Match) -> str:
        try:
            d = date.fromisoformat(m[0])
        except ValueError:
            return m[0]
        return f"{d:%B} {d.day}"
    out = re.sub(r"\d{4}-\d{2}-\d{2}", day, name)
    out = re.sub(r"^Day (?=[A-Za-z])", "", out)
    twice = re.fullmatch(r"(.+) \((.+)\)", out)
    return twice[1] if twice and twice[1] == twice[2] else out


@functools.lru_cache(maxsize=64)
def _font(size: int, weight: int) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT), size)
    f.set_variation_by_axes([weight])
    return f


def _lines(text: str, font: ImageFont.FreeTypeFont, width: float) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and font.getlength(longer) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def draw(title: dict, w: int, h: int) -> bytes:
    """The picture, as a PNG."""
    t = clean(title)
    middle = t["place"] == "middle"
    size, small = round(h * (0.1 if middle else 0.062)), round(h * (0.042 if middle else 0.036))
    most = w * (0.8 if middle else 0.6)
    while True:  # a long title gets smaller rather than taller than two lines
        big = _font(size, 600)
        lines = _lines(t["text"], big, most)
        if (len(lines) <= 2 and max(map(big.getlength, lines)) <= most) or size < h * 0.03:
            break
        size = round(size * 0.92)
    rows = [(x, big, size * 1.15) for x in lines]
    if t["note"]:
        rows += [(x, _font(small, 450), small * 1.35) for x in _lines(t["note"], _font(small, 450), most)[:2]]
    tall = sum(r[2] for r in rows)
    x, y = (w / 2, (h - tall) / 2) if middle else (w * 0.05, h * 0.92 - tall)
    words = Image.new("L", (w, h), 0)
    pen = ImageDraw.Draw(words)
    for text, font, step in rows:
        pen.text((x, y + step / 2), text, font=font, fill=255, anchor="mm" if middle else "lm")
        y += step
    # a soft shadow, so white words read on a white sky too
    glow = words.filter(ImageFilter.GaussianBlur(h * 0.02)).point(lambda v: min(150, round(v * 1.1)))
    out = Image.merge("RGBA", (*[Image.new("L", (w, h), 0)] * 3, glow))
    white = Image.new("RGBA", (w, h), (255, 255, 255, 0))
    white.putalpha(words)
    out.alpha_composite(white)
    buf = io.BytesIO()
    out.save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def picture(title: dict, w: int, h: int, folder: Path) -> Path:
    key = json.dumps([VERSION, clean(title), w, h], sort_keys=True)
    out = folder / f"title-{hashlib.sha1(key.encode()).hexdigest()[:16]}.png"
    if not out.exists():
        folder.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(draw(title, w, h))
        tmp.replace(out)
    return out
