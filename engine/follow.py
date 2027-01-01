"""Framing by itself, for films of another shape than their footage (spike/reframe.py does the thinking). This keeps what was seen in
each recording, a few pictures a second of what the film uses, in the project's `seen` folder, and hands out each clip's framing.

Nothing waits for it: a clip nobody has looked at yet shows the middle of its picture. An edit looks at new clips as it is made.
What a clip without people or animals is about, the AI says, when the film is cut.
"""

from __future__ import annotations

import functools
import json
import math
import threading
from pathlib import Path

from engine import framing
from spike import ff, logs, models, reframe
from spike.config import DownloadBlocked, default_models_dir
from spike.files import read_text, write_text
from spike.llm import ModelError, image_part

WIDE = 960  # pixels: enough for a face across a room
AROUND_S = 1.0  # also looked at around a clip: its edges may move to a beat
MIDDLE = {"fill": True}
SPOTS = {"type": "object", "required": ["about", "first", "last"], "properties": {
    "about": {"type": "string"},
    **{k: {"type": ["array", "null"], "items": {"type": "number"}, "minItems": 4, "maxItems": 4} for k in ("first", "last")}}}
ASK = """These are the first and the last picture of one short clip from someone's film. The film's frame is {shape}, so only a
part of each picture fits in it. {about}What is the clip about, and where is it? In `about`, name the one thing or place that has to stay in
sight. In `first` and `last`, give the box around it in each picture as [left, top, right, bottom], from 0 to 1000. Use null for both when
it's a view where no part matters more than another."""
_looking = threading.Lock()
_eyes: dict[Path, reframe.Eyes | None] = {}


def _file(project_dir: Path, take: str) -> Path:
    return project_dir / "seen" / f"{take}.json"


@functools.lru_cache(maxsize=256)
def _read(f: Path, changed: int) -> dict:
    return json.loads(read_text(f))


def _seen(project_dir: Path, take: str) -> dict:
    f = _file(project_dir, take)
    try:
        return _read(f, f.stat().st_mtime_ns)
    except (OSError, ValueError):
        return {}


def _grid(start: float, end: float) -> range:
    n = reframe.LOOKS_PER_S
    return range(max(0, math.floor(start * n)), math.floor(end * n) + 1)


def _ready(models_dir: Path, fetch: bool) -> reframe.Eyes | None:
    got = [models.ensure(m, models_dir) if fetch else models.folder(models_dir, models.by_id(m)) for m in ("things", "faces")]
    if None in got:
        return None
    if got[0] not in _eyes:
        import cv2
        try:
            _eyes[got[0]] = reframe.Eyes(got[0] / models.by_id("things").files[0].name, got[1] / models.by_id("faces").files[0].name)
        except (cv2.error, OSError) as e:  # an edit goes on without it
            logs.warn("framing: the model that finds people can't be read (%s)", type(e).__name__)
            _eyes[got[0]] = None
    return _eyes[got[0]]


def _look(eyes: reframe.Eyes, project_dir: Path, take: dict, start: float, end: float) -> None:
    """Add what there is to see in these seconds of a recording."""
    proxy, had = project_dir / take["proxy"], _seen(project_dir, take["id"])
    at = had.get("at", {})
    todo = [k for k in _grid(max(0, start), min(end, take["duration"] - 0.1)) if str(k) not in at]
    if not todo:
        return
    size = had.get("size") or next([s["width"], s["height"]] for s in ff.probe(proxy)["streams"] if s["codec_type"] == "video")
    w = min(WIDE, size[0]) if size[0] >= size[1] else round(min(WIDE, size[1]) * size[0] / size[1])
    w, h = w // 2 * 2, round(w * size[1] / size[0] / 2) * 2
    n, more = reframe.LOOKS_PER_S, {}
    for k, picture in zip(range(todo[0], todo[-1] + 1), ff.read_frames(proxy, width=w, height=h, fps=n, start=todo[0] / n, duration=(todo[-1] - todo[0] + 1) / n)):
        more[str(k)] = eyes.see(picture[..., ::-1])
    write_text(_file(project_dir, take["id"]), json.dumps({**had, "size": size, "at": {**at, **more}}))


def fill(project_dir: Path, plan: dict, aspect: str, *, models_dir: Path | None = None, fetch: bool = False, tick=lambda i, n: None) -> None:
    """Look at what the cut uses and nobody has looked at. Without the model for it, or a preview, clips show their middle."""
    if aspect == "wide":
        return
    with _looking:
        try:
            eyes = _ready(models_dir or default_models_dir(), fetch)
        except (models.DownloadFailed, DownloadBlocked) as e:
            logs.warn("framing: the model that finds people isn't here (%s)", type(e).__name__)
            eyes = None
        if eyes is None:
            return
        takes = {t["id"]: t for t in json.loads(read_text(project_dir / "takes.json"))}
        (project_dir / "seen").mkdir(exist_ok=True)
        slots = [s for ch in plan["chapters"] for s in ch["slots"] if s.get("take") in takes]
        for i, s in enumerate(slots):
            tick(i, len(slots))
            try:
                _look(eyes, project_dir, takes[s["take"]], s["take_in"] - AROUND_S, s["take_out"] + AROUND_S)
            except (ff.FFmpegError, OSError, StopIteration) as e:
                logs.warn("framing: a clip couldn't be looked at (%s)", type(e).__name__)


@functools.lru_cache(maxsize=2048)
def _framed(f: Path, changed: int, start: float, end: float, aspect: str) -> dict:
    seen, n = _read(f, changed), reframe.LOOKS_PER_S
    grid = [k for k in _grid(start, end) if str(k) in seen.get("at", {})]
    if not grid:
        return MIDDLE
    w, h = framing.ASPECTS[aspect]
    return reframe.frame([seen["at"][str(k)] for k in grid], [k / n for k in grid], seen["size"][0] / seen["size"][1], w / h,
                         _spots(seen, start, end))


def _spots(seen: dict, start: float, end: float) -> list | None:
    return next((s["boxes"] for s in seen.get("spots", []) if s["boxes"] and s["from"] - 0.5 <= (start + end) / 2 <= s["to"] + 0.5), None)


def view(project_dir: Path, slot: dict, aspect: str, start: float | None = None, end: float | None = None) -> dict | None:
    """How a clip is framed in a film of this shape: as someone set it, else by itself. None: the whole picture."""
    own = framing.own(slot, aspect)
    if own or aspect == "wide":
        return own or None
    f = _file(project_dir, slot["take"])
    try:
        changed = f.stat().st_mtime_ns
    except OSError:
        return MIDDLE
    got = _framed(f, changed, round(slot["take_in"] if start is None else start, 2), round(slot["take_out"] if end is None else end, 2), aspect)
    return got or None


def ask(project_dir: Path, plan: dict, aspect: str, model, by_id: dict[str, dict], tick=lambda i, n: None) -> int:
    """Have the AI say what clips are about in which nobody was found. Returns how many it was asked about."""
    if aspect == "wide":
        return 0
    todo, n = [], reframe.LOOKS_PER_S
    for s in (s for ch in plan["chapters"] for s in ch["slots"]):
        seen = _seen(project_dir, s["take"])
        known = any(x["from"] - 0.5 <= (s["take_in"] + s["take_out"]) / 2 <= x["to"] + 0.5 for x in seen.get("spots", []))
        boxes = [seen["at"][str(k)] for k in _grid(s["take_in"], s["take_out"]) if str(k) in seen.get("at", {})]
        if boxes and not known and not framing.own(s, aspect) and reframe.unsure(boxes):
            todo.append(s)
    takes = {t["id"]: t for t in json.loads(read_text(project_dir / "takes.json"))} if todo else {}
    a, b = framing.ASPECTS[aspect]
    for i, s in enumerate(todo):
        tick(i, len(todo))
        about = by_id.get(s["shot"], {}).get("desc", {}).get("summary", "")
        ends = [min(s["take_in"] + 0.2, s["take_out"]), max(s["take_in"], s["take_out"] - 0.3)]
        try:
            pictures = [image_part(ff.frame_jpeg(project_dir / takes[s["take"]]["proxy"], t, 768)) for t in ends]
            got = model.chat_json([{"role": "user", "content": [{"type": "text", "text": ASK.format(
                shape=f"{'tall and narrow' if a < b else 'a little narrower than the video'}, {a}:{b}", about=f"The clip: {about} " if about else "")}, *pictures]}],
                SPOTS, max_tokens=300, temperature=0, schema_name="spot").data
        except (ModelError, ff.FFmpegError, OSError) as e:
            logs.warn("framing: the AI didn't say what a clip is about (%s)", type(e).__name__)
            continue
        boxes = [_box(got[k]) for k in ("first", "last")]
        boxes = None if not any(boxes) else [x or boxes[1 - j] for j, x in enumerate(boxes)]
        had = _seen(project_dir, s["take"])
        write_text(_file(project_dir, s["take"]), json.dumps({**had, "spots": [*had.get("spots", []), {"from": s["take_in"], "to": s["take_out"], "boxes": boxes}]}))
    return len(todo)


def _box(v: list | None) -> list[float] | None:
    if not v or not all(math.isfinite(x) for x in v):
        return None
    x0, y0, x1, y1 = (min(1.0, max(0.0, x / 1000)) for x in v)
    return [x0, y0, x1, y1] if x1 - x0 > 0.01 and y1 - y0 > 0.01 else None
