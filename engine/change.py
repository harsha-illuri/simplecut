"""The change box: "end the birthday on the candles" becomes edits to the cut.

The local model reads the cut (chapters and clips, with what each shows), the unused footage worth having, what the
film was asked to be, and the request, and replies with a list of engine.edit operations. Code applies them as
one undo step and skips any that don't check out; the model then gets one more try at what's left. What the person
is told comes from comparing the cut before and after, never from the model, which likes to claim more than it did.
The request and what happened are kept in the project's change.json for the app; nothing descriptive is logged.
"""

from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path

from spike.files import read_text, write_text
from engine import edit
from engine.color import LOOKS, SLIDERS
from engine.edit import Cut
from engine.openings import built_in as themes
from spike import logs
from spike.config import Config
from spike.llm import LocalModel
from spike.llm import ModelError
from spike.plan import Spec, film_seconds, lively, must_name, strong

POOL_MAX = 80  # unused shots offered to the model

OP_SCHEMA = {
    "type": "object",
    "properties": {
        "op": {"type": "string", "enum": sorted(edit.OPS - {"color", "copy_color", "recording", "put_back", "skip_must_have"})},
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
        "message": {"type": "string", "description": "only when you change nothing: why not, in one sentence"},
        "ops": {"type": "array", "items": OP_SCHEMA, "maxItems": 20},
    },
    "required": ["message", "ops"],
}

SYSTEM_PROMPT = """You edit a film's cut for the person who made it, who asks for a change in plain words.
You get the cut (chapters in order, each clip numbered from 0 with its shot, length and what it shows),
the good unused shots, the must-haves, and what the film was asked to be. Reply with the fewest edit operations that make
the whole change: a request with two parts needs operations for both. What the description leaves out stays out.

Operations (chapter and index count from 0 and always mean the cut exactly as listed, even after
earlier operations in your reply remove or move clips):
- swap {chapter, index, alternate}: use the clip's alternate number `alternate`
- replace {chapter, index, shot}: show another unused shot instead
- trim {chapter, index, in, out}: new in and out, seconds from the start of the clip's shot;
  code moves them to the nearest pause so nobody is cut off, and clips stay 3 s or longer
- remove {chapter, index}
- add {chapter, shot, index?}: put an unused shot into a chapter; without index it goes where it belongs in time.
  Use it for "more of the dog": add the unused shots that show the dog
- move {chapter, index, to_index, to_chapter?}: reorder, or move to another chapter; to_index -1 is the end
- length {chapter, seconds}: make a chapter about this many seconds longer (+) or shorter (-); code picks
  the weakest clips to drop or the best unused ones to add, whatever they show. Prefer it for a chapter that should be
  "shorter" or "longer". For more or less of something that isn't a whole chapter, use add and remove.
  Shorter isn't gone: when one clip shows the thing that should be shorter, trim it, and never remove the last clip of it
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


def _stems(text: str) -> set[str]:
    return {w[:4] for w in re.findall(r"\w+", text.lower()) if len(w) > 3}


def asks_back(instruction: str, cut: Cut) -> bool:
    """Whether the request names what the description left out ("put the surfers back"): then it may return."""
    what = edit.wishes_of(cut.dir).get("leave_out", {}).get("what", [])
    return bool(_stems(instruction) & _stems(" ".join(what)))


LESS = re.compile(r"\b(short(er|en)?|less|briefer|quicker|trim|cut down)\b", re.I)
GONE = re.compile(r"\b(remove|delete|drop|lose|without|no|cut out|take out|leave out|get rid|don't)\b", re.I)


def still_there(ops: list[dict], instruction: str, cut: Cut) -> list[dict]:
    """Shorter isn't gone, which small models forget: taking out the last clip of what should be shorter becomes
    keeping half of it."""
    parts = [p for p in re.split(r"[,.;]|\band\b|\bbut\b", instruction) if LESS.search(p) and not GONE.search(p)]
    words = lambda text: {w.removesuffix("s") for w in re.findall(r"\w+", text.lower()) if len(w) > 2}
    what = words(" ".join(LESS.sub(" ", p) for p in parts)) - words("the and make this that clip part bit scene chapter shot video film little much with from about")
    # "surf" is in "surfing", but a campfire isn't in a campervan
    shows = lambda s: {w for w in what for x in words(cut.by_id.get(s["shot"], {}).get("desc", {}).get("summary", "")) if x.startswith(w) or len(x) > 3 and w.startswith(x)}
    where = {(ci, si): s for ci, ch in enumerate(cut.plan["chapters"]) for si, s in enumerate(ch["slots"])}
    gone = {(o.get("chapter"), o.get("index")) for o in ops if o.get("op") == "remove"}
    left = set().union(*(shows(s) for at, s in where.items() if at not in gone))
    out, kept = [], set()
    for o in ops:
        if o.get("op") in ("replace", "swap") and (o.get("chapter"), o.get("index")) in kept:
            continue  # it meant to put something in the place of the clip that stays
        s = where.get((o.get("chapter"), o.get("index"))) if o.get("op") == "remove" else None
        if s and (last := shows(s) - left):
            left |= last
            kept.add((o["chapter"], o["index"]))
            o = {"op": "trim", "chapter": o["chapter"], "index": o["index"], "in": s["in"],
                 "out": min(s["out"], s["in"] + max(3.0, (s["out"] - s["in"]) / 2))}
        out.append(o)
    return out


def describe_pool(cut: Cut, all_of_it: bool = False) -> str:
    pool = [r for r in cut.by_id.values() if strong(r) and not cut.shown(r) and (all_of_it or r["id"] not in cut.unwanted)]
    pool.sort(key=lambda r: (-(r["desc"]["brief_fit"] + lively(r)), r["id"]))
    pool = sorted(pool[:POOL_MAX], key=lambda r: (r.get("time") or "", r["id"]))
    return "\n".join(f"{r['id']} {(r.get('time') or '')[:10]} {r['duration']:.0f}s [{r['desc']['focus']}] "
                     f"{r['desc'].get('summary', '')[:120]}" for r in pool)


def _name(ch: dict) -> str:
    return f"“{ch['name']}”"


def _spoken(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _same(a: dict, b: dict) -> bool:
    if a["shot"] == b["shot"]:
        return True
    return "take" in a and a["take"] == b.get("take") and min(a["take_out"], b["take_out"]) - max(a["take_in"], b["take_in"]) > 0.5


def _shows(clips: list[dict], by_id: dict[str, dict]) -> str:
    """What a clip or two show, to name them: nobody wants to look for what's gone."""
    words = [by_id.get(s["shot"], {}).get("desc", {}).get("summary", "").strip().rstrip(".") for s in clips]
    if not words or len(words) > 2 or not all(words):
        return ""
    return ": " + _spoken([f"“{w if len(w) <= 70 else w[:70].rsplit(' ', 1)[0] + '…'}”" for w in words])


def what_changed(before: dict, after: dict, by_id: dict[str, dict] | None = None) -> list[str]:
    """What is different about the cut, in short sentences for the person. Empty when nothing is."""
    out, olds, news = [], before["chapters"], after["chapters"]
    clips = lambda chs: [(i, s) for i, ch in enumerate(chs) for s in ch["slots"]]
    was, now, pairs, free = clips(olds), clips(news), [], list(range(len(clips(olds))))
    for n, (_, y) in enumerate(now):  # the same clip, even when a trim moved its edges
        o = next((k for k in free if _same(was[k][1], y)), None)
        if o is not None:
            free.remove(o)
            pairs.append((o, n))
    for a, b in zip(olds, news):
        diff = sum(map(film_seconds, b["slots"])) - sum(map(film_seconds, a["slots"]))
        if abs(diff) >= 1:
            out.append(f"{_name(b)} is {abs(diff):.0f} s {'longer' if diff > 0 else 'shorter'}.")
    new = [s for n, (_, s) in enumerate(now) if n not in {n for _, n in pairs}]
    for clips_, verb in ((new, "added"), ([was[o][1] for o in free], "taken out")):
        if clips_:
            out.append(f"{len(clips_)} clip{'s were' if len(clips_) > 1 else ' was'} {verb}{_shows(clips_, by_id or {})}.")
    if [o for o, _ in pairs] != sorted(o for o, _ in pairs) or any(was[o][0] != now[n][0] for o, n in pairs):
        out.append("Clips changed places.")
    both = [(was[o][1], now[n][1]) for o, n in pairs]
    if not any("longer" in x or "shorter" in x for x in out) and (n := sum((x["in"], x["out"]) != (y["in"], y["out"]) for x, y in both)):
        out.append(f"{n} clip{' starts or ends' if n == 1 else 's start or end'} somewhere else.")
    differ = lambda k: sum(x.get(k) != y.get(k) for x, y in both)
    for k, words in (("color", "Color"), ("frame", "Framing"), ("speed", "Speed"), ("steady", "Steadying")):
        if n := differ(k):
            out.append(f"{words} changed on {n} clip{'s' * (n > 1)}.")
    if before.get("auto_color") != after.get("auto_color"):
        out.append(f"Automatic color is {'on' if after.get('auto_color') else 'off'}.")
    titles = lambda p: [s.get("title") for ch in p["chapters"] for s in ch["slots"] if s.get("title")]
    if titles(before) != titles(after):
        out.append("Titles changed." if titles(after) else "Titles were taken away.")
    if n := sum(bool(y.get("locked")) != bool(x.get("locked")) for x, y in both):
        out.append(f"{n} clip{'s are' if n > 1 else ' is'} now locked or unlocked.")
    return out


def run_change(cfg: Config, project_dir: Path, spec: Spec, instruction: str, *, model: LocalModel | None = None,
               brief: str = "") -> dict:
    model = model or LocalModel(cfg.endpoint(None))
    t0 = time.monotonic()
    cut = Cut.load(project_dir, spec)
    first, back = copy.deepcopy(cut.plan), asks_back(instruction, cut)

    def ask(extra: str = "") -> dict:
        covered, left_out = cut.covered_items(), cut.must_skips()
        must = "\n".join(f"{i}. {m}" + (" (in the cut)" if i in covered else " (left out on purpose)" if must_name(m) in left_out else " (MISSING)")
                         for i, m in enumerate(spec.must_include, 1))
        asked = f"What the film was asked to be:\n{brief.strip()}\n\n" if brief.strip() else ""
        if back:
            extra = "\nThey changed their mind: what the description leaves out and this request names may be in the film now." + extra
        return model.chat_json([
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"The cut:\n{describe_cut(cut)}\n\nUnused good shots:\n{describe_pool(cut, back)}\n\n"
                                        f"Must-haves:\n{must or 'none'}\n\n{asked}The request: {instruction.strip()}{extra}"},
        ], CHANGE_SCHEMA, max_tokens=3000, temperature=0.2, schema_name="change").data

    def make(ops: list[dict], history: bool) -> tuple[int, list[str]]:
        allowed, no = [], []
        for op in still_there(ops, instruction, cut):
            if op.get("op") in ("add", "replace") and op.get("shot") in cut.unwanted and not back:
                no.append(f"{op['op']}: the description leaves that out")
            else:
                allowed.append(op)
        if not allowed:
            return 0, no
        _, skipped = edit.apply_many(project_dir, spec, allowed, history=history)
        return len(allowed) - len(skipped), no + skipped

    reply = ask()
    ops = reply.get("ops", [])
    applied, skipped = make(ops, True) if ops else (0, [])
    if skipped:  # one more try at what didn't work, seeing the cut as it is now
        cut = Cut.load(project_dir, spec)
        so_far = " ".join(what_changed(first, cut.plan, cut.by_id)) or "Nothing."
        try:
            again = ask("\n\nYou already tried once. Changed so far: " + so_far + "\nThese didn't work:\n- " + "\n- ".join(skipped)
                        + "\nReply with operations for the part of the request that is still not done, done another way, or with none if "
                        "the rest is impossible.").get("ops", [])
        except ModelError as e:
            logs.warn("  the second try at a change failed (%s)", type(e).__name__)
            again = []
        if again:
            n, skipped = make(again, applied == 0)
            ops, applied = ops + again, applied + n
    changed = what_changed(first, json.loads(read_text(project_dir / "plan.json")), cut.by_id)
    message = " ".join(changed) or ("Nothing changed. " + (reply.get("message", "") if not ops else "")).strip()
    record = {"instruction": instruction, "message": message, "ops": ops, "applied": applied, "changed": bool(changed),
              "skipped": skipped, "at": time.time(), "seconds": round(time.monotonic() - t0, 1)}
    write_text(project_dir / "change.json", json.dumps(record, indent=1))
    logs.info("change: %d operations, %d applied, %.0fs", len(ops), record["applied"], record["seconds"])
    return {"ops": len(ops), "applied": record["applied"], "skipped": len(skipped)}
