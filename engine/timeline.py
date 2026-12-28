"""The cut as it will export: every clip on the film's timeline after beat snapping, with how far its edges can be
dragged, and the music's beats. The Cut page's timeline and preview use this, so what you see is what exports.

Render snaps each cut to a beat (spike.render.fit_to_beats); clips trimmed by hand keep their edges. This runs
the same fit on the plan without rendering anything.
"""

from __future__ import annotations

import numpy as np

from engine import openings, steady, titles
from engine.edit import Cut
from engine.library import Library
from spike.render import FPS, clips_from_plan, extend_beats, fit_to_beats


def timeline(lib: Library, project_id: str) -> dict | None:
    d = lib.project_dir(project_id)
    lib.project(project_id)
    if not (d / "plan.json").exists():
        return None
    cut = Cut.load(d, lib.project_spec(project_id))
    plan = cut.plan
    clips = clips_from_plan(plan, d, titles.before)
    planned = sum(c.before + c.length for c in clips)
    try:
        beats, bed_len = lib.music.bed_beats(project_id)
        beats = extend_beats(np.asarray(beats, float), bed_len, planned + 30)
    except ValueError:  # no music chosen or none in the library: nothing to snap to
        beats = np.zeros(0)
    snap = lib.music.project_music(project_id)["settings"]["snap"] if len(beats) else False
    fit_to_beats(clips, beats if snap else np.zeros(0))  # the beats still show on the music lane

    out, t, i = [], 0.0, 0
    for ci, ch in enumerate(plan["chapters"]):
        for si, sl in enumerate(ch["slots"]):
            c = clips[i]
            i += 1
            opening = {"start": round(t, 3), "length": round(c.before, 3),
                       "path": str(openings.preview(sl["title"], round(c.before * FPS), lib.color_tables))} if c.before else None
            t += c.before
            shift = round(c.take_in - sl["take_in"], 3)  # snapping may slide a clip back within its shot
            lo, hi = cut.limits(sl)
            out.append({"chapter": ci, "index": si, "shot": sl["shot"], "take": c.take,
                        "in": round(sl["in"] + shift, 3), "out": round(sl["in"] + shift + c.length * c.speed, 3),
                        "take_in": c.take_in, "take_out": c.take_out, "start": round(t, 3),
                        "length": round(c.length, 3), "snapped": c.snapped, "trimmed": bool(sl.get("trimmed")),
                        "min_in": lo, "max_out": hi, "speed": c.speed, "opening": opening})
            t += c.length
    for x, copy in zip(out, steady.previews(d, [sl for ch in plan["chapters"] for sl in ch["slots"]])):
        x["steady"] = copy
    return {"clips": out, "beats": [round(float(b), 3) for b in beats if b <= t + 1], "runtime_s": round(t, 3)}
