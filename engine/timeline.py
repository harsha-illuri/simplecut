"""The cut as it will export: every clip on the film's timeline after beat snapping, with how far its edges can be
dragged, and the music's beats. The Cut page's timeline and preview use this, so what you see is what exports.

Cuts snap to beats (spike.render.fit_to_beats); clips trimmed by hand keep their edges. Library.music.lay does that
for this and for the export.
"""

from __future__ import annotations

from engine import follow, openings, steady
from engine.edit import Cut
from engine.library import Library
from spike.render import FPS


def timeline(lib: Library, project_id: str) -> dict | None:
    d = lib.project_dir(project_id)
    lib.project(project_id)
    if not (d / "plan.json").exists():
        return None
    spec = lib.project_spec(project_id)
    cut = Cut.load(d, spec)
    plan = cut.plan
    laid = lib.music.lay(project_id)
    clips, beats = laid["clips"], laid["beats"]  # the beats show on the music lane even when cuts don't snap to them

    out, t, i = [], 0.0, 0
    for ci, ch in enumerate(plan["chapters"]):
        for si, sl in enumerate(ch["slots"]):
            c = clips[i]
            i += 1
            opening = {"start": round(t, 3), "length": round(c.before, 3),
                       "path": str(openings.preview(sl["title"], round(c.before * FPS), lib.color_tables, spec.aspect))} if c.before else None
            t += c.before
            shift = round(c.take_in - sl["take_in"], 3)  # snapping may slide a clip back within its shot
            lo, hi = cut.limits(sl)
            out.append({"chapter": ci, "index": si, "shot": sl["shot"], "take": c.take,
                        "in": round(sl["in"] + shift, 3), "out": round(sl["in"] + shift + c.length * c.speed, 3),
                        "take_in": c.take_in, "take_out": c.take_out, "start": round(t, 3),
                        "length": round(c.length, 3), "snapped": c.snapped, "trimmed": bool(sl.get("trimmed")),
                        "min_in": lo, "max_out": hi, "speed": c.speed, "opening": opening,
                        "view": follow.view(d, sl, spec.aspect, c.take_in, c.take_out)})
            t += c.length
    for x, copy in zip(out, steady.previews(d, [sl for ch in plan["chapters"] for sl in ch["slots"]])):
        x["steady"] = copy
    return {"clips": out, "beats": [round(float(b), 3) for b in beats if b <= t + 1], "runtime_s": round(t, 3)}
