"""The change box: "end the birthday on the candles" becomes edits to the cut.

The local model reads the cut (chapters and clips, with what each shows), the unused footage worth having,
and the request, and replies with a short message and a list of engine.edit operations. Code applies them as
one undo step and skips any that don't check out. The request, the reply and what happened are kept in the
project's change.json for the app; nothing descriptive is logged.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from spike.files import write_text
from engine import edit
from engine.color import LOOKS, SLIDERS
from engine.edit import Cut
from engine.openings import built_in as themes
from spike import logs
from spike.config import Config
from spike.llm import LocalModel
from spike.plan import Spec, film_seconds, lively, strong

POOL_MAX = 80  # unused shots offered to the model

OP_SCHEMA = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": sorted(edit.OPS - {"color", "copy_color", "recording", "put_back"})},
        "chapter": {"type": "integer"}, "index": {"type": "integer"},
        "alternate": {"type": "integer"}, "shot": {"type": "string"},
        "in": {"type": "number"}, "out": {"type": "number"},
        "to_chapter": {"type": "integer"}, "to_index": {"type": "integer"},
        "seconds": {"type": "number"}, "item": {"type": "integer"}, "locked": {"type": "boolean"},
        **{k: {"type": "integer", "minimum": -100, "maximum": 100} for k in SLIDERS},
        "look": {"type": "string", "enum": [*LOOKS, "none"]}, "on": {"type": "boolean"},
        "speed": {"type": "number"}, "zoom": {"type": "number"}, "x": {"type": "number"}, "y": {"type": "number"},
        "turn": {"type": "number"}, "text": {"type": "string"}, "note": {"type": "string"},
        "place": {"type": "string", "enum": ["middle", "corner", "card", "opening"]}, "theme": {"type": "string", "enum": [*themes(), "none"]},
    },
    "required": ["op"],
}
CHANGE_SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string", "description": "one or two sentences to the user: what you changed"},
        "ops": {"type": "array", "items": OP_SCHEMA, "maxItems": 20},
    },
    "required": ["message", "ops"],
}

SYSTEM_PROMPT = """You edit a film's cut for the person who made it, who asks for a change in plain words.
You get the cut (chapters in order, each clip numbered from 0 with its shot, length and what it shows),
the good unused shots, and the must-haves. Reply with the fewest edit operations that make the change,
and a short friendly message saying what you did (or why you could not).

Operations (chapter and index count from 0 and always mean the cut exactly as listed, even after
earlier operations in your reply remove or move clips):
- swap {chapter, index, alternate}: use the clip's alternate number `alternate`
- replace {chapter, index, shot}: show another unused shot instead
- trim {chapter, index, in, out}: new in and out, seconds from the start of the clip's shot;
  code moves them to the nearest pause so nobody is cut off, and clips stay 3 s or longer
- remove {chapter, index}
- move {chapter, index, to_index, to_chapter?}: reorder, or move to another chapter; to_index -1 is the end
- length {chapter, seconds}: make a chapter about this many seconds longer (+) or shorter (-); code picks
  the weakest clips to drop or the best unused ones to add. Prefer it for "shorter", "longer", "less of".
- add_must_have {item}: put a missing must-have back
- lock {chapter, index, locked}: keep a clip through later changes
- adjust {chapter?, index?, exposure?, contrast?, highlights?, shadows?, whites?, blacks?, temperature?, tint?,
  vibrance?, saturation?, hue?, look?}: change the color of one clip, of a whole chapter (leave out index) or of the
  whole film (leave out both). Numbers from -100 to 100 are added to what is there: 15 is a little, 30 is clear, 60 is
  strong. temperature + is warmer, exposure + is brighter, vibrance is the gentle way to more color. look is one of
  warm, cool, vivid, soft, film, bw (black and white) or none, only when a whole style is asked for.
  "Warmer and brighter" is one adjust with temperature and exposure. Use this for anything about light or color.
- auto_color {chapter?, index?, on}: even out brightness and color by itself, as for "fix the colors"
- speed {chapter, index, speed}: 0.5 is slow motion at half speed, 2 is twice as fast, 1 is normal
- frame {chapter, index, zoom?, x?, y?, turn?}: zoom 100 is the whole picture and 150 is clearly closer; x and y from
  -100 (left, top) to 100 choose what stays in view; turn straightens, in degrees clockwise
- steady {chapter, index, on}: take the shake out of a clip
- title {chapter, index, text, note?, place?, theme?}: words over the start of a clip, place middle or corner; empty text
  removes them. Use the person's own words, or the chapter's name. Place opening shows them in a moving picture of their
  own before the clip, as for "an opening title"; the film's is chapter 0, index 0. It needs a theme, the picture that
  fits best: """ + ", ".join(themes()) + """
- titles {on, place?, theme?}: every chapter's name, place corner (over its first clip) or card (on a simple title card of its
  own ahead of the chapter, as for "chapter title cards"). Cards take the opening title's theme when there is one; without an
  opening, give the theme that fits best
Give each operation only the fields it lists. Locked clips keep
their place and length; everything else about them may change. Use only shots listed. If nothing fits the request, reply with no operations
and say why in the message."""


def describe_cut(cut: Cut) -> str:
    lines = []
    for ci, ch in enumerate(cut.plan["chapters"]):
        secs = sum(map(film_seconds, ch["slots"]))
        lines.append(f"Chapter {ci}: {ch['name']} ({secs:.0f}s)")
        for si, sl in enumerate(ch["slots"]):
            r = cut.by_id.get(sl["shot"], {})
            d = r.get("desc", {})
            alts = "; ".join(f"alt {ai}: {a['shot']} {cut.by_id.get(a['shot'], {}).get('desc', {}).get('summary', '')[:60]}"
                             for ai, a in enumerate(sl.get("alternates", [])))
            lines.append(f"  {si}. {sl['shot']} {sl['in']:.1f}-{sl['out']:.1f}s of {r.get('duration', 0):.0f}s"
                         f"{' LOCKED' if sl.get('locked') else ''} [{d.get('focus', '')}] {d.get('summary', '')[:140]}"
                         + (f" | {alts}" if alts else ""))
    return "\n".join(lines)


def describe_pool(cut: Cut) -> str:
    pool = [r for r in cut.by_id.values() if strong(r) and not cut.shown(r)]
    pool.sort(key=lambda r: (-(r["desc"]["brief_fit"] + lively(r)), r["id"]))
    pool = sorted(pool[:POOL_MAX], key=lambda r: (r.get("time") or "", r["id"]))
    return "\n".join(f"{r['id']} {(r.get('time') or '')[:10]} {r['duration']:.0f}s [{r['desc']['focus']}] "
                     f"{r['desc'].get('summary', '')[:120]}" for r in pool)


def run_change(cfg: Config, project_dir: Path, spec: Spec, instruction: str, *, model: LocalModel | None = None
               ) -> dict:
    cut = Cut.load(project_dir, spec)
    must = "\n".join(f"{i}. {m}" + (" (in the cut)" if any(c["item"] == i for c in cut.plan.get("must_include_coverage", []))
                                   else " (MISSING)")
                     for i, m in enumerate(spec.must_include, 1))
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"The cut:\n{describe_cut(cut)}\n\nUnused good shots:\n{describe_pool(cut)}\n\n"
                                    f"Must-haves:\n{must or 'none'}\n\nThe request: {instruction.strip()}"},
    ]
    model = model or LocalModel(cfg.endpoint(None))
    t0 = time.monotonic()
    reply = model.chat_json(messages, CHANGE_SCHEMA, max_tokens=3000, temperature=0.2, schema_name="change")
    ops = reply.data.get("ops", [])
    plan, skipped = edit.apply_many(project_dir, spec, ops) if ops else (cut.plan, [])
    record = {"instruction": instruction, "message": reply.data.get("message", ""), "ops": ops,
              "applied": len(ops) - len(skipped), "skipped": skipped, "at": time.time(),
              "seconds": round(time.monotonic() - t0, 1)}
    write_text(project_dir / "change.json", json.dumps(record, indent=1))
    logs.info("change: %d operations, %d applied, %.0fs", len(ops), record["applied"], record["seconds"])
    return {"ops": len(ops), "applied": record["applied"], "skipped": len(skipped)}
