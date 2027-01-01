"""Words over a clip's first seconds, drawn as a see-through picture of the whole film frame. The preview and the export
lay the same picture over the clip and fade it in and out. A slot carries {"title": {"text", "note", "place", "seconds",
"theme"}}. `place` is "middle", "corner", or one of ALONE: "opening" or "card". Then the words are in a picture of their own
that plays before the clip and makes the film that much longer (engine/openings); a card is the simple, shorter one, for a
chapter. `theme` names that picture; over a clip it gives the words
its typeface, and they rise into place line by line.
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import re
import threading
from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from spike.system import replace_file

from engine import openings

FONT = Path(__file__).with_name("Onest-Variable.ttf")
ALONE = {"opening": (openings.USUAL_S, openings.SECONDS), "card": (openings.CARD_USUAL_S, openings.CARD_SECONDS)}
PLACES = ("middle", "corner", *ALONE)
FADE_S = 0.5
SECONDS = 4
VERSION = 2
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
        raise ValueError("a title goes in the middle, in the corner or before the clip")
    theme = title.get("theme") or None
    if theme and theme not in openings.themes():  # a film from a newer SimpleCut, or a picture that's gone
        raise ValueError("there is no title picture with that name")
    if place in ALONE and not theme:
        raise ValueError("choose a picture for a title before the clip")
    seconds = title.get("seconds") or (ALONE[place][0] if place in ALONE else SECONDS)
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not 1 <= seconds <= 20:
        raise ValueError("a title shows for 1 to 20 seconds")
    if place in ALONE:
        seconds = max(ALONE[place][1][0], seconds)  # its words need that long to arrive and be read
    return {"text": text or note, "note": note if text else "", "place": place, "seconds": seconds, **({"theme": theme} if theme else {})}


def before(slot: dict) -> float:
    """How many seconds an opening adds to the film ahead of this clip."""
    t = slot.get("title") or {}
    return float(t.get("seconds") or ALONE[t["place"]][0]) if t.get("place") in ALONE and t.get("theme") in openings.themes() else 0.0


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


def _rows(title: dict, w: int, h: int) -> tuple[list[tuple], float, float, bool]:
    """Each line (words, typeface, height, spacing), where the first one starts, and whether they're centered."""
    t = clean(title)
    middle = t["place"] == "middle"
    look = openings.themes()[t["theme"]] if t.get("theme") else {}
    name = openings.typeface(look["font"], t["text"]) if look else None
    track = look.get("track", 0) if name and name != "Onest" else 0
    face = (lambda size: openings.font(name, size, look.get("weight"))) if name else (lambda size: _font(size, 600))
    unit = min(h, w * 1.1)  # a tall film is narrow: its height says little about the room for words
    size, small = round(unit * (0.1 if middle else 0.062)), round(unit * (0.042 if middle else 0.036))
    if look:
        size = round(size * 1.35)
    most = w * (0.8 if middle else 0.6)
    while True:  # a long title gets smaller rather than taller than two lines
        big = face(size)
        lines = _lines(t["text"], big, most)
        if (len(lines) <= 2 and max(map(big.getlength, lines)) <= most) or size < unit * 0.03:
            break
        size = round(size * 0.92)
    rows = [(x, big, size * (1.04 if look else 1.15), track) for x in lines]
    if t["note"]:
        rows += [(x, _font(small, 450), small * (1.7 if look else 1.35), 0) for x in _lines(t["note"], _font(small, 450), most)[:2]]
    tall = sum(r[2] for r in rows)
    x, y = (w / 2, (h - tall) / 2) if middle else (w * 0.05, h * (0.92 if w > h else 0.8) - tall)  # phones show buttons at the bottom of a tall film
    return rows, x, y, middle


def cuts(title: dict, w: int, h: int) -> list[int]:
    """Where a themed title comes apart into lines, which rise into place one after another: even heights in pixels, from
    the top of the frame to the bottom. Nothing for a plain title, which fades in whole."""
    if not clean(title).get("theme"):
        return []
    rows, _, y, _ = _rows(title, w, h)
    out = [0]
    for _, _, step, _ in rows[:-1]:
        y += step
        out.append(round(y / 2) * 2)
    return [*out, h]


def draw(title: dict, w: int, h: int) -> bytes:
    """The picture, as a PNG."""
    rows, x, y, middle = _rows(title, w, h)
    words = Image.new("L", (w, h), 0)
    pen = ImageDraw.Draw(words)
    for text, font, step, track in rows:
        if track:
            at = x - (openings.width(text, font, track) / 2 if middle else 0)
            for i, c in enumerate(text):
                pen.text((at + font.getlength(text[:i + 1]) - font.getlength(c) + track * font.size * i, y + step / 2), c, font=font, fill=255, anchor="lm")
        else:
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
        tmp = out.with_suffix(f".{threading.get_ident()}.tmp")  # two may ask at once
        tmp.write_bytes(draw(title, w, h))
        replace_file(tmp, out)
    return out
