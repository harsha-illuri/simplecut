"""Look at the picture around each clip's edges, and let an action that is still going on finish.

Talk is handled by its sound (spike/moments.py). An action without words (a child climbing the last step, a cake
being carried in) shows only in the picture, so the model sees frames from a little before each clip to a little
after it and says when what is happening starts and ends. Clips only ever grow, by a few seconds, never into
footage another clip uses, and the new edges are moved out of any talk they land in.

Replies are cached in cache/edges. Nothing descriptive is logged except with --local-debug.
"""

from __future__ import annotations

import hashlib
import json
import time

from spike import ff, logs, moments as mo
from spike.config import Config
from spike.files import read_text, write_text
from spike.ingest import load_takes
from spike.llm import LocalModel, ModelError, image_part

EDGES_VERSION = 1
BEFORE_S, AFTER_S = 3.0, 5.0  # how much further a clip may reach
STEP_S = 1.0
MAX_FRAMES = 14
GIVE_UP = 3  # failures in a row before the rest are left as they are

SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "start", "end"],
    "properties": {
        "action": {"type": "string", "maxLength": 160},
        "start": {"type": "number", "minimum": 0},
        "end": {"type": "number", "minimum": 0},
    },
}

SYSTEM_PROMPT = """You check the cuts of a film made from someone's own videos. You get frames from one
continuous recording, in order, each with its time in seconds, and the part
of it a clip uses. Decide whether the clip cuts into something happening.

- action: what the clip shows being done, in a few words.
- start: when that action starts. If it is already under way at the clip's
  start, give the earlier time it begins; otherwise the clip's own start.
- end: when that action is finished: the step is climbed, the slide is
  over, the present is open, the person has turned away. If it is still
  under way at the clip's end, give the later time it finishes, or the last
  frame's time if it never does; otherwise the clip's own end.
- Scenery, or an activity that just carries on the same with no finish
  (walking, waves, riding along), is not cut into: keep the clip's times.

Reply with one JSON object only."""


def frame_times(lo: float, a: float, b: float, hi: float) -> list[float]:
    """Frames every second in the margins, where the answer is; sparser inside the clip."""
    n = max(1, int((a - lo) / STEP_S)), max(1, int((hi - b) / STEP_S))
    times = [lo + i * (a - lo) / n[0] for i in range(n[0])] if a - lo > 0.3 else []
    after = [b + (i + 1) * (hi - b) / n[1] for i in range(n[1])] if hi - b > 0.3 else []
    k = max(2, min(MAX_FRAMES - len(times) - len(after), int((b - a) / STEP_S) + 1))
    return times + [a + i * (b - a) / (k - 1) for i in range(k)] + after


def ask(model: LocalModel, proxy, lo: float, a: float, b: float, hi: float) -> dict:
    content: list[dict] = [{"type": "text", "text": f"The clip runs from {a - lo:.1f} s to {b - lo:.1f} s."}]
    for t in frame_times(lo, a, b, hi):
        mark = "before the clip" if t < a - 0.01 else "after the clip" if t > b + 0.01 else "in the clip"
        content.append({"type": "text", "text": f"Frame at {t - lo:.1f} s ({mark}):"})
        # the very last frame of a recording can't always be read
        content.append(image_part(ff.frame_jpeg(proxy, max(0.0, min(t, hi - 0.1)), max_side=384)))
    content.append({"type": "text", "text": "Reply as JSON with action, start and end."})

    def check(d: dict) -> list[str]:
        return [] if d["start"] < d["end"] else ["start must be before end"]

    return model.chat_json([{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}],
                           SCHEMA, check=check, max_tokens=300, max_attempts=2, schema_name="edges").data


def finish_actions(cfg: Config, plan: dict, by_id: dict[str, dict], model: LocalModel) -> dict:
    from spike.plan import overlaps, reach, span_of

    takes = {t.id: t for t in load_takes(cfg.run_dir)}
    cache = cfg.run_dir / "cache" / "edges"
    cache.mkdir(parents=True, exist_ok=True)
    units = mo.talk(list(by_id.values()))
    earlier = {r["next"]: r["id"] for r in by_id.values() if r.get("next") in by_id}
    slots = [sl for ch in plan["chapters"] for sl in ch["slots"]]
    stats = {"looked": 0, "cached": 0, "widened": 0, "seconds": 0.0, "failed": 0}
    misses, t0 = 0, time.monotonic()
    for n, sl in enumerate(slots):
        logs.progress("edges", n, len(slots))
        take_id, a, b = span_of(sl, by_id)
        rec = by_id[sl["shot"]]
        first = rec
        while first["id"] in earlier and first["start"] > b - mo.MAX_CLIP_S:
            first = by_id[earlier[first["id"]]]
        others = [span_of(x, by_id) for x in slots if x is not sl]
        others = [o for o in others if o[0] == take_id and not overlaps(o, (take_id, a, b))]
        free = (min(a, max([first["start"]] + [o[2] for o in others if o[2] <= a + 0.06])),
                max(b, min([rec["start"] + reach(rec["id"], by_id)] + [o[1] for o in others if o[1] >= b - 0.06])))
        lo, hi = max(free[0], a - BEFORE_S), min(free[1], b + AFTER_S)  # what the model looks at
        if misses >= GIVE_UP:
            stats["failed"] += 1
            continue
        if (a - lo < 0.5 and hi - b < 0.5) or b - a > mo.MAX_CLIP_S - 1:
            continue
        take = takes[take_id]
        key = hashlib.sha1(f"{EDGES_VERSION}|{model.endpoint.model}|{take.key}|{lo:.2f}|{a:.2f}|{b:.2f}|{hi:.2f}"
                           .encode()).hexdigest()[:20]
        kept = cache / f"{key}.json"
        if kept.exists():
            data = json.loads(read_text(kept))
            stats["cached"] += 1
        else:
            try:
                data = ask(model, cfg.run_dir / take.proxy, lo, a, b, hi)
            except (ModelError, ff.FFmpegError):
                stats["failed"] += 1
                misses += 1
                continue
            misses = 0
            write_text(kept, json.dumps(data))
        stats["looked"] += 1
        logs.content("edges %s %.1f-%.1f: %s", sl["shot"], a, b, json.dumps(data))
        x, y = max(lo, min(a, lo + data["start"])), min(hi, max(b, lo + data["end"]))
        if a - x < 0.3 and y - b < 0.3:
            continue
        if y - x > mo.MAX_CLIP_S:  # the finish matters more than the run-up
            x = min(a, max(x, y - mo.MAX_CLIP_S))
            y = min(y, x + mo.MAX_CLIP_S)
        x, y = mo.settle(x, y, *free, units.get(take_id, []), hold=(a, b))
        home = rec
        while x < home["start"] - 1e-6 and home["id"] in earlier:
            home = by_id[earlier[home["id"]]]
        for c in plan.get("must_include_coverage", []):
            if c["shot"] == sl["shot"]:
                c["shot"] = home["id"]
        sl.update(shot=home["id"], **{"in": round(x - home["start"], 2), "out": round(y - home["start"], 2)})
        stats["widened"] += 1
        stats["seconds"] += (y - x) - (b - a)
    logs.info("  edges took %.0fs", time.monotonic() - t0)
    return stats
