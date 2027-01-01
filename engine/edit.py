"""Editing a cut: code-only changes to a project's plan.json, each one undoable.

Every change goes through apply(), which checks it against the catalogue the same way the planner's
validator does (spans inside their shot, no footage used twice, 1-20 s clips), re-resolves take and source
times for render, refreshes the plan's meta, and keeps the previous plan in history/ for undo.

Operations, as {"op": name, ...}; chapter and index count from 0:
  swap        chapter, index, alternate   use one of the slot's alternates (the old clip becomes one)
  replace     chapter, index, shot[, in, out]   use another shot (by default the whole moment around its best part)
  trim        chapter, index, in, out     new in and out, in seconds from the start of the slot's shot; an in
                                          below 0 reaches into the footage just before it (same shot), and the
                                          clip keeps exactly these edges at export (no beat snapping)
  remove      chapter, index
  lock        chapter, index, locked      locked clips survive shorter/longer and the change box
  move        chapter, index, to_index[, to_chapter]   to_index -1 is the end
  length      chapter, seconds            make a chapter about this many seconds longer (+) or shorter (-)
  add_must_have  item                     put a missing must-have (1-based) into the chapter of its day
  skip_must_have item                     leave a must-have out of this film on purpose
  add            chapter, shot, index?    put an unused shot into a chapter, in shooting order unless index says where
  add_marker  marker                      put a marked moment in (engine/markers.py): always in the film
  skip_marker marker                      leave a marked moment out of this film (kept in plan["marker_skips"])
  unskip_marker  marker                   bring a skipped marked moment back
  forget_marker  marker                   a deleted marker: its clips stay, unlocked
  unmark      marker                      deleted from this film: clips made only for it go, others stay unlocked
  place_markers                           every marked moment not yet in and not skipped (after a new cut)
  color       chapter, index, values[, reset]   color sliders and look (engine/color.py), -100 to 100; reset clears all
  adjust      [chapter][, index], sliders, look   the same, but added to what's there; for a chapter or the whole film too
  auto_color  [chapter, index,] on        let SimpleCut even out a clip's color, or every clip's
  copy_color  chapter, index, to          give this clip's color to its "recording", "chapter" or "film"
  recording   takes[, color][, frame][, auto]   color and framing for whole recordings: every clip cut from them, now
                                          and later (kept in plan["recordings"]); {} is as filmed
  put_back    recordings, clips           undo `recording` when other changes came after it
  frame       chapter, index, values      zoom (100-400), x, y (-100 to 100), turn (degrees): engine/framing.py; {} is as filmed
  speed       chapter, index, speed       0.5 is half as fast; its own sound is off at any speed but 1
  steady      chapter, index, on          take the shake out (engine/steady.py)
  title       chapter, index, text, note, place, seconds, theme   words over the clip's start, or in a picture before
              it (place "opening" for the film, "card" for a chapter; engine/openings has the themes); empty text
              takes them away
  titles      on[, place][, theme]        every chapter's name, over its first clip (place "corner") or on a card before it
              ("card", in the film's opening theme unless `theme` says another)
  cards       cards [{chapter, name, text, note, theme[, was]}]   a card with its own words and picture for each chapter
  undo

Marked clips carry "marker": [ids] and are locked; Shorter and the change box leave locked clips alone. Swap and
replace refuse them, a trim may not uncover the moment, and removing one skips its marked moments.
"""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from spike.files import read_text, write_text
from engine import color as colors, follow, framing, steady as steadying, titles as wording
from engine import markers as markers_mod
from engine.library import LibraryError
from spike import moments as mo
from spike.audio import load_audio
from spike.describe import load_catalog
from spike.ff import FFmpegError
from spike.plan import (MAX_CLIP_S, MIN_CLIP_S, TIME_EPS, Spec, covered, default_span, film_seconds,
                        link_windows, lively, must_name, must_shots, overlaps, reach, resolve, shooting_order, span_of, strong, top_up,
                        validate)
from spike.shots import load_segments

HISTORY_KEEP = 50
NEAR_S = 30.0  # another part of the same recording this close by still shows a must-have
# What the person did to this footage; a title belongs to the place. "inherits": it had its recording's color and framing.
ITS_OWN = ("color", "frame", "speed", "steady", "inherits")
SPEEDS = (0.1, 8)
RESOLVED = ("take", "take_in", "take_out", "source", "source_in", "source_out", "focus")


class EditError(LibraryError):
    """An edit that can't be made; the message says why, in plain words."""


@dataclass
class Cut:
    dir: Path
    plan: dict
    by_id: dict[str, dict]
    spec: Spec
    marks: list = field(default_factory=list)  # the project's markers (engine/markers.py)
    _moments: list[dict] | None = None
    unwanted: set = field(default_factory=set)  # shots of what the description says to leave out

    @classmethod
    def load(cls, project_dir: Path, spec: Spec) -> "Cut":
        if not (project_dir / "plan.json").exists():
            raise EditError("there is no cut yet")
        catalog = load_catalog(project_dir)
        sounds = load_audio(project_dir)
        for r in catalog:
            if r["id"] in sounds:
                r["audio"] = sounds[r["id"]]
        marks = markers_mod.load(project_dir)
        catalog += markers_mod.marked_records(project_dir, marks, {r["id"]: r for r in catalog})
        if (project_dir / "shots.jsonl").exists():
            link_windows(catalog, {sg.id: sg.shot_index for sg in load_segments(project_dir, include_junk=True)})
        plan = json.loads(read_text(project_dir / "plan.json"))
        return cls(project_dir, plan, {r["id"]: r for r in catalog}, spec, marks, unwanted=set(wishes_of(project_dir).get("leave_out", {}).get("shots", [])))

    # --- helpers ---------------------------------------------------------------

    def slot(self, ci: int, si: int) -> dict:
        try:
            if ci < 0 or si < 0:
                raise IndexError
            return self.plan["chapters"][ci]["slots"][si]
        except (IndexError, KeyError, TypeError):
            raise EditError("that clip is not in the cut") from None

    def where(self, sl: dict) -> tuple[int, int]:
        """Where a clip object is now."""
        for ci, ch in enumerate(self.plan["chapters"]):
            for si, x in enumerate(ch["slots"]):
                if x is sl:
                    return ci, si
        raise EditError("that clip is no longer in the cut")

    def used(self, skip: dict | None = None) -> dict[str, str]:
        """Segment -> chapter name, for every clip but `skip`."""
        out = {}
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                if sl is skip or sl["shot"] not in self.by_id:
                    continue
                for seg in covered(sl["shot"], sl["in"], sl["out"], self.by_id):
                    out[seg] = ch["name"]
        return out

    def spans(self, skip: dict | None = None) -> list[tuple[tuple[str, float, float], str]]:
        """The footage of every clip but `skip`, in take times, with its chapter's name."""
        return [(span_of(sl, self.by_id), ch["name"]) for ch in self.plan["chapters"] for sl in ch["slots"]
                if sl is not skip and sl["shot"] in self.by_id]

    def shown(self, rec: dict) -> bool:
        """Whether the film already uses this window's best part."""
        a, b = default_span(rec)
        return any(overlaps((rec["take"], rec["start"] + a, rec["start"] + b), s) for s, _ in self.spans())

    def moments(self) -> list[dict]:
        if self._moments is None:
            self._moments = mo.build(list(self.by_id.values()))
        return self._moments

    def talk(self, take: str) -> list[mo.Unit]:
        return mo.talk([r for r in self.by_id.values() if r["take"] == take]).get(take, [])

    def room(self, sl: dict, skip: dict | None = None) -> tuple[float, float]:
        """The unused footage around a span in its own shot, in take times."""
        take, a, b = span_of(sl, self.by_id)
        prev, r = self.previous(), self.by_id[sl["shot"]]
        hi = r["start"] + reach(r["id"], self.by_id)
        while r["id"] in prev and r["start"] > b - MAX_CLIP_S:
            r = self.by_id[prev[r["id"]]]
        others = [s for s, _ in self.spans(skip if skip is not None else sl) if s[0] == take]
        return (max([r["start"]] + [s[2] for s in others if s[2] <= a + mo.EPS]),
                min([hi] + [s[1] for s in others if s[1] >= b - mo.EPS]))

    def settled(self, sl: dict, skip: dict | None = None, hold: tuple[float, float] | None = None,
                ) -> tuple[str, float, float]:
        """A clip's window, in and out with both edges moved out of any talk they land in."""
        take, a, b = span_of(sl, self.by_id)
        lo, hi = self.room(sl, skip)
        a, b = mo.settle(a, b, min(lo, a), max(hi, b), self.talk(take), hold=hold)
        return self._anchor(take, a, b)

    def clip_for(self, shot: str, skip: dict | None = None) -> tuple[str, float, float]:
        """What to show for a shot picked by name: the whole moment around its best part."""
        m = mo.at(self.moments(), self.by_id[shot])
        if m and m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS and not any(
                overlaps((m["take"], m["start"], m["end"]), s) for s, _ in self.spans(skip)):
            return m["shot"], m["in"], m["out"]
        a, b = default_span(self.by_id[shot])
        return self.settled({"shot": shot, "in": a, "out": b}, skip)

    def check_span(self, shot: str, a: float, b: float, skip: dict | None = None) -> tuple[float, float]:
        rec = self.by_id.get(shot)
        if rec is None:
            raise EditError(f"shot {shot} is not in this project")
        a = round(max(0.0, a), 2)
        b = round(min(b, reach(shot, self.by_id)), 2)
        if a >= rec["duration"] or b - a < MIN_CLIP_S - TIME_EPS:
            raise EditError(f"a clip must be at least {MIN_CLIP_S:g} s long")
        if b - a > MAX_CLIP_S + TIME_EPS:
            raise EditError(f"a clip can be at most {MAX_CLIP_S:g} s long")
        span = (rec["take"], rec["start"] + a, rec["start"] + b)
        clash = {name for other, name in self.spans(skip) if overlaps(span, other)}
        if clash:
            raise EditError(f"that footage is already in {', '.join(sorted(clash))}")
        return a, b

    @staticmethod
    def bare(span: dict) -> dict:
        return {k: v for k, v in span.items() if k not in RESOLVED}

    def chapter_days(self, ci: int) -> set[str]:
        name = self.plan["chapters"][ci]["name"].strip().lower()
        for c in self.spec.chapters:
            if c["name"].strip().lower() == name and c.get("days"):
                return set(c["days"])
        return {(self.by_id[s["shot"]].get("time") or "")[:10] for s in self.plan["chapters"][ci]["slots"]
                if s["shot"] in self.by_id}

    def must_have_shots(self) -> set[str]:
        """Shots the plan's must-have coverage points at: never dropped by 'shorter'."""
        return {c["shot"] for c in self.plan.get("must_include_coverage", [])}

    def score(self, sl: dict) -> float:
        r = self.by_id.get(sl["shot"])
        return (r["desc"]["brief_fit"] + lively(r)) if r else 0

    def per_take(self) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                if sl["shot"] in self.by_id:
                    out[self.by_id[sl["shot"]]["take"]] += sl["out"] - sl["in"]
        return out

    # --- operations ---------------------------------------------------------------

    def swap(self, chapter: int, index: int, alternate: int) -> None:
        sl = self.slot(chapter, index)
        self._not_marked(sl)
        alts = sl.get("alternates", [])
        if not 0 <= alternate < len(alts):
            raise EditError("that alternate is not offered for this clip")
        alt = alts[alternate]
        a, b = self.check_span(alt["shot"], alt["in"], alt["out"], skip=sl)
        old = self.bare({"shot": sl["shot"], "in": sl["in"], "out": sl["out"]})
        sl.update(shot=alt["shot"], **{"in": a, "out": b}, edited=True)
        sl.pop("trimmed", None)
        for k in ITS_OWN:
            sl.pop(k, None)
        alts[alternate] = old

    def replace(self, chapter: int, index: int, shot: str, **span) -> None:
        sl = self.slot(chapter, index)
        self._not_marked(sl)
        rec = self.by_id.get(shot)
        if rec is None:
            raise EditError(f"shot {shot} is not in this project")
        if "in" in span and "out" in span:
            a, b = span["in"], span["out"]
        else:
            shot, a, b = self.clip_for(shot, skip=sl)
        a, b = self.check_span(shot, a, b, skip=sl)
        old = self.bare({"shot": sl["shot"], "in": sl["in"], "out": sl["out"]})
        sl.update(shot=shot, **{"in": a, "out": b}, edited=True)
        sl.pop("trimmed", None)
        for k in ITS_OWN:
            sl.pop(k, None)
        sl["alternates"] = [old] + [x for x in sl.get("alternates", []) if x["shot"] != shot][:4]

    def trim(self, chapter: int, index: int, by_hand: bool = True, **span) -> None:
        """New edges. Set by hand they stay exactly there; set by the model they move out of any talk."""
        sl = self.slot(chapter, index)
        a, b, shot = float(span.get("in", sl["in"])), float(span.get("out", sl["out"])), sl["shot"]
        # an edge past the start of the clip's window moves the clip into the window it continues from, and back
        prev = self.previous()
        while a < -TIME_EPS and shot in prev:
            shot = prev[shot]
            a, b = a + self.by_id[shot]["duration"], b + self.by_id[shot]["duration"]
        while shot in self.by_id and a >= self.by_id[shot]["duration"] - TIME_EPS and self.by_id[shot].get("next") in self.by_id:
            a, b = a - self.by_id[shot]["duration"], b - self.by_id[shot]["duration"]
            shot = self.by_id[shot]["next"]
        if a < -TIME_EPS:
            raise EditError("there is no earlier footage in this shot")
        a, b = self.check_span(shot, max(a, 0.0), b, skip=sl)
        if not by_hand:
            shot, a, b = self.settled({"shot": shot, "in": a, "out": b}, skip=sl)
        rec = self.by_id[shot]
        for m in self.marks_of(sl):
            if not markers_mod.covers(m, rec["take"], rec["start"] + a, rec["start"] + b):
                raise EditError(f"this clip holds your marked moment {markers_mod.label(m)}: "
                                "trim it so the moment stays in, or skip the moment in this film")
        if shot != sl["shot"]:
            for c in self.plan.get("must_include_coverage", []):
                if c["shot"] == sl["shot"]:
                    c["shot"] = shot
        sl.update(shot=shot, **{"in": a, "out": b}, edited=True)
        if by_hand:
            sl["trimmed"] = True
        else:
            sl.pop("trimmed", None)

    def previous(self) -> dict[str, str]:
        """Window -> the window of the same shot just before it."""
        return {r["next"]: r["id"] for r in self.by_id.values() if r.get("next") in self.by_id}

    def limits(self, sl: dict) -> tuple[float, float]:
        """How far a clip's edges can go, in seconds from the start of its window: the earliest in (below 0 when the
        same shot runs on before it) and the latest out. Footage another clip uses, the ends of the shot and the
        1-20 s clip lengths stop them."""
        if sl["shot"] not in self.by_id:
            return sl["in"], sl["out"]
        start = self.by_id[sl["shot"]]["start"]
        lo, hi = (t - start for t in self.room(sl))
        return round(max(lo, sl["out"] - MAX_CLIP_S), 2), round(min(hi, sl["in"] + MAX_CLIP_S), 2)

    def remove(self, chapter: int, index: int) -> None:
        sl = self.slot(chapter, index)
        slots = self.plan["chapters"][chapter]["slots"]
        if len(slots) == 1:
            raise EditError("a chapter needs at least one clip")
        slots.pop(index)
        if index == 0 and sl.get("title"):  # the chapter's name stays at its start
            slots[0].setdefault("title", sl["title"])
        for mid in sl.get("marker", []):  # the app asks first: removing a marked clip skips its moments here
            self._skip(mid)

    def lock(self, chapter: int, index: int, locked: bool = True) -> None:
        sl = self.slot(chapter, index)
        if not locked and self.marks_of(sl):
            raise EditError("this clip is your marked moment, so it stays locked; delete the marker to unlock it")
        if locked:
            sl["locked"] = True
        else:
            sl.pop("locked", None)

    def move(self, chapter: int, index: int, to_index: int, to_chapter: int | None = None) -> None:
        sl = self.slot(chapter, index)
        to_chapter = chapter if to_chapter is None else to_chapter
        if not 0 <= to_chapter < len(self.plan["chapters"]):
            raise EditError("that chapter is not in the cut")
        if to_chapter != chapter and len(self.plan["chapters"][chapter]["slots"]) == 1:
            raise EditError("a chapter needs at least one clip")
        self.plan["chapters"][chapter]["slots"].pop(index)
        dest = self.plan["chapters"][to_chapter]["slots"]
        at = len(dest) + 1 + to_index if to_index < 0 else to_index  # -1 is the end
        dest.insert(max(0, min(at, len(dest))), sl)

    def length(self, chapter: int, seconds: float) -> None:
        if not 0 <= chapter < len(self.plan["chapters"]):
            raise EditError("that chapter is not in the cut")
        ch = self.plan["chapters"][chapter]
        now = sum(map(film_seconds, ch["slots"]))
        target = max(MIN_CLIP_S, now + seconds)
        if seconds < 0:
            self._shorten(ch, now, target)
        elif seconds > 0:
            self._lengthen(chapter, ch, now, target)

    def _shorten(self, ch: dict, now: float, target: float) -> None:
        keep = self.must_have_shots()
        changed = False
        while now > target + 1.0:
            pool = [s for s in ch["slots"] if not s.get("locked") and s["shot"] not in keep]
            if len(ch["slots"]) <= 1 or not pool:
                break
            for weakest in sorted(pool, key=lambda s: (self.score(s), -(s["out"] - s["in"]))):
                length = film_seconds(weakest)
                if now - length >= target - 2.0:
                    ch["slots"].remove(weakest)
                    now -= length
                    break
                out = self._earlier_end(weakest, now - target)  # removing it would overshoot: end it sooner
                if out is not None:
                    now -= (weakest["out"] - out) / weakest.get("speed", 1)
                    weakest.update(out=out, edited=True)
                    break
            else:
                break  # nothing can go without leaving someone mid-sentence
            changed = True
        if not changed:
            raise EditError("nothing in this chapter can go: its clips are locked, must-haves, or can't end sooner "
                            "without cutting someone off")

    def _earlier_end(self, sl: dict, cut: float) -> float | None:
        """An out point about `cut` seconds sooner that falls in a pause and leaves a clip worth keeping."""
        if self.marks_of(sl):
            return None
        take, a, b = span_of(sl, self.by_id)
        units = [u for u in self.talk(take) if u.hard]
        ends = [b - cut] + [mo.pad_out(u.end, units) for u in units]
        ends = [t for t in ends if a + mo.GOOD_CLIP_S <= t <= b - 0.5 and not mo.inside(t, units)]
        if not ends:
            return None
        t = min(ends, key=lambda t: abs(t - (b - cut)))
        return round(sl["in"] + t - a, 2)

    def _lengthen(self, ci: int, ch: dict, now: float, target: float) -> None:
        # never what the description leaves out: a longer chapter isn't a reason to bring it back
        taken = [s for s, _ in self.spans()] + [(r["take"], r["start"], r["end"]) for i, r in self.by_id.items() if i in self.unwanted]
        before = len(ch["slots"])
        # top_up fills to 95% of its target
        ch["slots"] = top_up(ch["slots"], self.by_id, taken, target / 0.95, 0.0, self.chapter_days(ci) or None,
                             self.per_take(), self.moments())
        if len(ch["slots"]) == before:
            raise EditError("there is no more strong, unused footage from this chapter's days")

    def add(self, chapter: int, shot: str, index: int | None = None) -> None:
        """An unused shot into a chapter: where `index` says, else where it belongs in time."""
        if not 0 <= chapter < len(self.plan["chapters"]):
            raise EditError("that chapter is not in the cut")
        if shot not in self.by_id:
            raise EditError(f"shot {shot} is not in this project")
        shot, a, b = self.clip_for(shot)
        a, b = self.check_span(shot, a, b)
        sl = {"role": "moment", "shot": shot, "in": a, "out": b, "reason": "added for you", "alternates": [], "edited": True}
        ch = self.plan["chapters"][chapter]
        if index is None:
            # before the first clip filmed later: the order of the others may have been changed on purpose
            when = lambda s: ((self.by_id[s["shot"]].get("time") or ""), self.by_id[s["shot"]]["start"] + s["in"]) if s["shot"] in self.by_id else ("", 0.0)
            index = next((i for i, s in enumerate(ch["slots"]) if when(s) > when(sl)), len(ch["slots"]))
        ch["slots"].insert(len(ch["slots"]) if index < 0 else index, sl)

    # --- must-haves ---------------------------------------------------------------------

    def must_skips(self) -> list[str]:
        """Must-haves left out on purpose, by name: their numbers change with the story."""
        return self.plan.setdefault("must_skips", [])

    def _must(self, item: int) -> str:
        if not 1 <= item <= len(self.spec.must_include):
            raise EditError("that must-have is not in the story")
        return self.spec.must_include[item - 1]

    def skip_must_have(self, item: int) -> None:
        name = must_name(self._must(item))
        if name not in self.must_skips():
            self.must_skips().append(name)

    def covered_items(self) -> dict[int, str]:
        """Each must-have the film shows, and the shot that shows it. When the clip that showed it was exchanged for another
        part of the same recording close by, that part shows it now."""
        used, out = self.used(), {}
        before = {c["item"]: c["shot"] for c in self.plan.get("must_include_coverage", [])}
        for item, text in enumerate(self.spec.must_include, 1):
            was = self.by_id.get(before.get(item, ""))
            near = [] if was is None else sorted(
                (abs(r["start"] - was["start"]), r["id"]) for r in (self.by_id[s] for s in used if s in self.by_id)
                if r["take"] == was["take"] and max(r["start"] - was["end"], was["start"] - r["end"]) <= NEAR_S)
            shot = next((s for s in [before.get(item), *must_shots(text)] if s in used), None) or (near[0][1] if near else None)
            if shot:
                out[item] = shot
        return out

    def add_must_have(self, item: int) -> None:
        text = self._must(item)
        shots = must_shots(text)
        used = self.used()
        for shot in shots:
            rec = self.by_id.get(shot)
            if rec is None or shot in used:
                continue
            try:
                shot, a, b = self.clip_for(shot)
                a, b = self.check_span(shot, a, b)
            except EditError:
                continue
            day = (rec.get("time") or "")[:10]
            ci = self._chapter_for_day(day)
            ch = self.plan["chapters"][ci]
            ch["slots"] = shooting_order(ch["slots"] + [{"role": "moment", "shot": shot, "in": a, "out": b,
                                                         "reason": "a must-have, added by you",
                                                         "alternates": [], "edited": True}], self.by_id)
            cov = [c for c in self.plan.get("must_include_coverage", []) if c["item"] != item]
            self.plan["must_include_coverage"] = sorted(cov + [{"item": item, "shot": shot}], key=lambda c: c["item"])
            self.plan["must_skips"] = [n for n in self.must_skips() if n != must_name(text)]
            return
        raise EditError("none of that must-have's shots is free to add")

    def _chapter_for_day(self, day: str) -> int:
        days = [self.chapter_days(i) for i in range(len(self.plan["chapters"]))]
        for i, ds in enumerate(days):
            if day in ds:
                return i
        # the chapter whose days are nearest
        return min(range(len(days)), key=lambda i: min((abs(_ord(day) - _ord(d)) for d in days[i] if d), default=1e9))

    # --- marked moments -----------------------------------------------------------------

    def marker(self, marker: str) -> dict:
        m = next((m for m in self.marks if m["id"] == marker), None)
        if m is None:
            raise EditError("that marked moment is not in this film's events")
        return m

    def marks_of(self, sl: dict) -> list[dict]:
        return [m for m in self.marks if m["id"] in sl.get("marker", [])]

    def take_span(self, sl: dict) -> tuple[str | None, float, float]:
        rec = self.by_id.get(sl["shot"])
        return (rec["take"], rec["start"] + sl["in"], rec["start"] + sl["out"]) if rec else (None, 0.0, 0.0)

    def skips(self) -> list[str]:
        return self.plan.setdefault("marker_skips", [])

    def missing_markers(self) -> list[dict]:
        """Marked moments not in the cut and not skipped in this film."""
        spans = [self.take_span(sl) for ch in self.plan["chapters"] for sl in ch["slots"]]
        return [m for m in self.marks if m["id"] not in self.skips()
                and not any(markers_mod.covers(m, *sp) for sp in spans)]

    def _not_marked(self, sl: dict) -> None:
        marks = self.marks_of(sl)
        if marks:
            raise EditError(f"this clip is your marked moment {markers_mod.label(marks[0])}: "
                            "skip it in this film first to use something else here")

    def _skip(self, marker: str) -> None:
        if marker not in self.skips():
            self.skips().append(marker)

    def _tag(self, sl: dict, marker: str) -> None:
        ids = sl.setdefault("marker", [])
        if marker not in ids:
            ids.append(marker)
        if not sl.get("locked"):
            sl["marker_locked"] = True
        sl["locked"] = True

    def _untag(self, sl: dict, marker: str) -> None:
        if marker in sl.get("marker", []):
            sl["marker"].remove(marker)
        if not sl.get("marker"):
            sl.pop("marker", None)
            if sl.pop("marker_locked", None):
                sl.pop("locked", None)

    def _window_at(self, take: str, t: float) -> dict | None:
        return next((r for r in self.by_id.values() if r["take"] == take and r["start"] <= t + 1e-6 < r["end"]), None) \
            or next((r for r in self.by_id.values() if r["take"] == take and abs(r["end"] - t) < 1e-6), None)

    def _take_bounds(self, take: str) -> tuple[float, float]:
        rs = [r for r in self.by_id.values() if r["take"] == take]
        return (min(r["start"] for r in rs), max(r["end"] for r in rs)) if rs else (0.0, 0.0)

    def marker_clip(self, m: dict) -> tuple[float, float]:
        """The take-time span a marked moment becomes: a range as marked (1-20 s); a point inside the AI's best span
        of its section when that holds it, else 2 s before to 3 s after."""
        lo, hi = self._take_bounds(m["take"])
        if markers_mod.is_point(m):
            t = m["take_in"]
            w = self._window_at(m["take"], t)
            best = (w or {}).get("desc", {}).get("best_span") if w and not w.get("marked_only") else None
            if best and w["start"] + best["start"] <= t <= w["start"] + best["end"]:
                a, b = w["start"] + best["start"], w["start"] + best["end"]
            else:
                a, b = t - markers_mod.BEFORE_S, t + markers_mod.AFTER_S
        else:
            a, b = m["take_in"], min(m["take_out"], m["take_in"] + MAX_CLIP_S)
        a, b = max(a, lo), min(b, hi)
        if markers_mod.is_point(m):  # a range stays as marked; around a point, let people finish
            a, b = mo.settle(a, b, lo, hi, self.talk(m["take"]), hold=(a, b))
        if b - a < MIN_CLIP_S:  # at the very end or start of a recording
            a, b = max(lo, b - MIN_CLIP_S), min(hi, max(b, a + MIN_CLIP_S))
        return round(a, 3), round(b, 3)

    def _anchor(self, take: str, a: float, b: float) -> tuple[str, float, float]:
        """A take-time span as (window, in, out), in the window it starts in, kept within the windows that follow on."""
        w = self._window_at(take, a)
        if w is None:
            raise EditError("that part of the recording was never analysed")
        a, b = a - w["start"], min(b - w["start"], reach(w["id"], self.by_id))
        return w["id"], round(a, 2), round(b, 2)

    def add_marker(self, marker: str) -> None:
        """Put a marked moment in: a clip that already shows it becomes its marked clip; one that shows part of it
        grows to show it (up to 20 s); one using the footage it needs becomes it; otherwise it goes in as a new
        clip in the chapter of its day, in time order. Locked, and its edges stay as set."""
        m = self.marker(marker)
        if m["id"] in self.skips():
            self.skips().remove(m["id"])
        slots = [(ci, sl) for ci, ch in enumerate(self.plan["chapters"]) for sl in ch["slots"]]
        for _, sl in slots:
            if markers_mod.covers(m, *self.take_span(sl)):
                self._tag(sl, m["id"])
                return
        a, b = self.marker_clip(m)
        wanted = set(covered(*self._anchor(m["take"], a, b), self.by_id))
        for _, sl in slots:  # a clip on the same footage
            take, sa, sb = self.take_span(sl)
            if take != m["take"] or not (set(covered(sl["shot"], sl["in"], sl["out"], self.by_id)) & wanted
                                         or min(sb, b) - max(sa, a) > 0):
                continue
            ua, ub = min(sa, a), max(sb, b)
            span = (ua, ub) if ub - ua <= MAX_CLIP_S else (a, b)
            shot, x, y = self._anchor(m["take"], *span)
            x, y = self.check_span(shot, x, y, skip=sl)
            sl.update(shot=shot, **{"in": x, "out": y}, edited=True, trimmed=True)
            if span == (a, b):
                sl["reason"] = "a moment you marked"
                sl["alternates"] = []
            self._tag(sl, m["id"])
            return
        shot, x, y = self._anchor(m["take"], a, b)
        x, y = self.check_span(shot, x, y)
        ci = self._chapter_for_day((self.by_id[shot].get("time") or "")[:10])
        ch = self.plan["chapters"][ci]
        sl = {"role": "moment", "shot": shot, "in": x, "out": y, "reason": "a moment you marked",
              "alternates": [], "edited": True, "trimmed": True}
        self._tag(sl, m["id"])
        ch["slots"] = shooting_order(ch["slots"] + [sl], self.by_id)

    def skip_marker(self, marker: str) -> None:
        """Leave a marked moment out of this film's must-haves. A clip that shows it stays, as an ordinary clip."""
        self.marker(marker)
        self._skip(marker)
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                self._untag(sl, marker)

    def unskip_marker(self, marker: str) -> None:
        self.add_marker(marker)

    def unmark(self, marker: str) -> None:
        """A marker deleted from this film's Recordings: clips made only for it go (unless one is its
        chapter's last clip); clips that were in the cut anyway stay, unlocked."""
        for ch in self.plan["chapters"]:
            for sl in list(ch["slots"]):
                if marker not in sl.get("marker", []):
                    continue
                if sl.get("reason") == "a moment you marked" and sl["marker"] == [marker] and len(ch["slots"]) > 1:
                    ch["slots"].remove(sl)
                else:
                    self._untag(sl, marker)
        if marker in self.skips():
            self.skips().remove(marker)

    def forget_marker(self, marker: str) -> None:
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                self._untag(sl, marker)
        if marker in self.skips():
            self.skips().remove(marker)

    def place_markers(self, rebalance: bool = True) -> list[str]:
        """After a new cut: every marked moment that isn't in and isn't skipped goes in. Chapters that grew give back
        about as much from their weakest unlocked clips, so the film keeps its length. Returns the ones that
        couldn't go in (their footage is used by a marked clip already)."""
        before = {ci: sum(map(film_seconds, ch["slots"])) for ci, ch in enumerate(self.plan["chapters"])}
        failed = []
        for m in sorted(self.missing_markers(), key=lambda m: (m["take"], m["take_in"])):
            try:
                self.add_marker(m["id"])
            except EditError:
                failed.append(m["id"])
        if rebalance:
            for ci, ch in enumerate(self.plan["chapters"]):
                now = sum(map(film_seconds, ch["slots"]))
                if now > before[ci] + 1.0:
                    try:
                        self._shorten(ch, now, before[ci])
                    except EditError:
                        pass  # every other clip is locked: the film runs long
        return failed

    def retag(self) -> None:
        """Keep each clip's marked moments true to what it shows: a clip that shows a marked moment holds it (and is
        locked); one that no longer does lets it go."""
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                span = self.take_span(sl)
                for m in self.marks:
                    if markers_mod.covers(m, *span) and m["id"] not in self.skips():
                        self._tag(sl, m["id"])
                    elif m["id"] in sl.get("marker", []):
                        self._untag(sl, m["id"])
                known = {m["id"] for m in self.marks}
                for mid in [x for x in sl.get("marker", []) if x not in known]:  # deleted markers
                    self._untag(sl, mid)

    # --- color ------------------------------------------------------------------------

    def _color(self, sl: dict, values: dict) -> None:
        try:
            sl["color"] = {**colors.clean(values), "auto": False}
        except ValueError as e:
            raise EditError(str(e)) from None

    def color(self, chapter: int, index: int, values: dict | None = None, reset: bool = False) -> None:
        sl = self.slot(chapter, index)
        self._color(sl, {**({} if reset else colors.of(sl)), **(values or {})})

    def _some(self, chapter: int | None, index: int | None) -> list[dict]:
        """One clip, a chapter's, or all of them."""
        if chapter is None:
            return [sl for ch in self.plan["chapters"] for sl in ch["slots"]]
        if index is not None:
            return [self.slot(chapter, index)]
        self.slot(chapter, 0)
        return self.plan["chapters"][chapter]["slots"]

    def adjust(self, chapter: int | None = None, index: int | None = None, look: str | None = None,
               exposure: float = 0, contrast: float = 0, highlights: float = 0, shadows: float = 0, whites: float = 0,
               blacks: float = 0, temperature: float = 0, tint: float = 0, vibrance: float = 0, saturation: float = 0,
               hue: float = 0) -> None:
        add = {k: v for k, v in locals().items() if k in colors.SLIDERS and v}
        if not add and not look:
            raise EditError("say what to change about the color")
        for sl in self._some(chapter, index):
            now = colors.of(sl)
            self._color(sl, {**now, **{k: now.get(k, 0) + v for k, v in add.items()},
                             **({"look": None if look == "none" else look} if look else {})})

    def auto_color(self, chapter: int | None = None, index: int | None = None, on: bool = True) -> None:
        if chapter is None:
            self.plan["auto_color"] = bool(on)
        for sl in self._some(chapter, index):
            look = colors.of(sl).get("look")
            sl["color"] = {**({"look": look} if look else {}), "auto": bool(on)}  # finish() works it out

    def copy_color(self, chapter: int, index: int, to: str = "recording") -> None:
        sl = self.slot(chapter, index)
        if to not in ("recording", "chapter", "film"):
            raise EditError("copy the color to the recording, the chapter or the film")
        values, take = colors.of(sl), self.by_id.get(sl["shot"], {}).get("take")
        for x in self._some(chapter if to == "chapter" else None, None):
            if x is not sl and (to != "recording" or self.by_id.get(x["shot"], {}).get("take") == take):
                self._color(x, values)
        if to == "recording" and take:
            self._keep(take, {**self.recordings.get(take, {}), "color": values})

    # --- whole recordings ----------------------------------------------------------------

    @property
    def recordings(self) -> dict[str, dict]:
        return self.plan.setdefault("recordings", {})

    def _keep(self, take: str, its: dict) -> None:
        if its := {k: v for k, v in its.items() if v}:
            self.recordings[take] = its
        else:
            self.recordings.pop(take, None)

    def _cut_from(self, takes: set[str]) -> list[dict]:
        return [sl for sl in self._some(None, None) if self.by_id.get(sl["shot"], {}).get("take") in takes]

    def recording(self, takes: list[str], color: dict | None = None, frame: dict | None = None,
                  auto: bool = False) -> None:
        known = {t["id"]: t for t in json.loads(read_text(self.dir / "takes.json"))}
        if not takes or any(t not in known for t in takes):
            raise EditError("that recording is not in this film")
        try:
            changes = {k: v for k, v in (("color", None if color is None else colors.clean(color)),
                                         ("frame", None if frame is None else framing.clean(frame, self.spec.aspect) or {})) if v is not None}
        except ValueError as e:
            raise EditError(str(e)) from None
        for take in takes:
            if auto:
                try:
                    got = colors.measure(self.dir / known[take]["proxy"], 0, known[take]["duration"])
                except (FFmpegError, OSError):
                    raise EditError("its preview isn't there, so SimpleCut can't look at its colors") from None
                look = self.recordings.get(take, {}).get("color", {}).get("look")
                changes["color"] = {**got, **({"look": look} if look else {}), "auto": True}
            self._keep(take, {**self.recordings.get(take, {}), **changes})
            for sl in self._cut_from({take}):
                if "color" in changes:
                    sl["color"] = {**colors.of(changes), "auto": False}
                if "frame" in changes:
                    self._slot_or(sl, "frame", dict(changes["frame"]))
                sl["inherits"] = True

    def put_back(self, recordings: dict, clips: list[dict]) -> None:
        """`recordings`: what each had before (or null); `clips`: their clips' own color and frame."""
        try:
            for take, its in recordings.items():
                its = its or {}
                color = its.get("color") or {}
                self._keep(take, {"color": {**colors.of(its), **({"auto": True} if color.get("auto") else {})},
                                  "frame": framing.clean(its.get("frame") or {}, (its.get("frame") or {}).get("for", "wide"))})
            had = {(c["shot"], c["in"]): c for c in clips}
            for sl in self._cut_from(set(recordings)):
                was = had.get((sl["shot"], sl["in"]))
                if was is None:
                    continue
                c = was.get("color")
                self._slot_or(sl, "color", c and {**colors.of(was), "auto": bool(c.get("auto")),
                                                  **({"of": str(c["of"])} if c.get("of") else {})})
                self._slot_or(sl, "frame", framing.clean(was.get("frame") or {}, (was.get("frame") or {}).get("for", "wide")))
                sl["inherits"] = True
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise EditError(str(e)) from None

    def _inherit(self) -> None:
        """A clip new to the cut starts with its recording's color and framing; after that they're its own."""
        for sl in self._some(None, None):
            its = self.recordings.get(sl.get("take") or "")
            if its and not sl.get("inherits"):
                if "color" in its:
                    sl.setdefault("color", {**colors.of(its), "auto": False})
                if "frame" in its:
                    sl.setdefault("frame", dict(its["frame"]))
                sl["inherits"] = True

    # --- framing, speed, shake, words ---------------------------------------------------

    def _slot_or(self, sl: dict, key: str, value) -> None:
        if value:
            sl[key] = value
        else:
            sl.pop(key, None)

    def _framed(self, sl: dict) -> dict:
        """Where a clip's framing stands now, to change it from there: one that moves, where it starts."""
        v = follow.view(self.dir, sl, self.spec.aspect) or {}
        if not v.get("path"):
            (a, b), wide = framing.ASPECTS[self.spec.aspect], 16 / 9  # nobody has looked at it yet: most videos are wide
            return {"zoom": round(100 * max(wide * b / a, a / b / wide))} if v.get("fill") else {k: x for k, x in v.items() if k in framing.LIMITS}
        return {"zoom": v["zoom"], "x": v["path"][0][1], "y": v["path"][0][2]}

    def frame(self, chapter: int, index: int, values: dict | None = None, zoom: float | None = None,
              x: float | None = None, y: float | None = None, turn: float | None = None) -> None:
        sl = self.slot(chapter, index)
        some = {k: v for k, v in (("zoom", zoom), ("x", x), ("y", y), ("turn", turn)) if v is not None}
        try:
            self._slot_or(sl, "frame", framing.clean(values if values is not None else {**self._framed(sl), **some}, self.spec.aspect))
        except ValueError as e:
            raise EditError(str(e)) from None

    def speed(self, chapter: int, index: int, speed: float) -> None:
        sl = self.slot(chapter, index)
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not SPEEDS[0] <= speed <= SPEEDS[1]:
            raise EditError(f"a clip can play from {SPEEDS[0]:g} to {SPEEDS[1]:g} times as fast")
        if (sl["out"] - sl["in"]) / speed < 1:
            raise EditError("at that speed the clip would last less than a second")
        self._slot_or(sl, "speed", round(speed, 2) if speed != 1 else None)

    def steady(self, chapter: int, index: int, on: bool = True) -> None:
        sl = self.slot(chapter, index)
        if on and not steadying.possible():
            raise EditError("this computer's ffmpeg can't steady videos")
        self._slot_or(sl, "steady", bool(on))

    def title(self, chapter: int, index: int, text: str = "", note: str = "", place: str = "middle",
              seconds: float | None = None, theme: str | None = None) -> None:
        was = self.slot(chapter, index).get("title", {})
        try:
            self._slot_or(self.slot(chapter, index), "title",
                          wording.clean({"text": text, "note": note, "place": place, "seconds": seconds,
                                         "theme": None if theme == "none" else theme}))
        except ValueError as e:
            raise EditError(str(e)) from None
        now = self.slot(chapter, index).get("title", {})
        if (chapter, index) == (0, 0) and was.get("theme") and now.get("place") == "opening" and now["theme"] != was["theme"]:
            for ch in self.plan["chapters"]:  # the chapters' cards go with the film's opening
                for sl in ch["slots"]:
                    if sl.get("title", {}).get("place") == "card" and sl["title"].get("theme") == was["theme"]:
                        sl["title"]["theme"] = now["theme"]

    def titles(self, on: bool = True, place: str = "corner", theme: str | None = None) -> None:
        """Every chapter's name: over its first clip, or on a card of its own ahead of it. A title someone wrote stays."""
        if place not in ("corner", "card"):
            raise EditError("chapter names go in the corner or on a card")
        first = self.plan["chapters"][0]["slots"][0].get("title", {}) if self.plan["chapters"] and self.plan["chapters"][0]["slots"] else {}
        theme = theme or (first.get("theme") if first.get("place") in wording.ALONE else None)
        for ch in self.plan["chapters"]:
            sl = ch["slots"][0] if ch["slots"] else None
            name = {"text": wording.chapter(ch["name"])[:wording.MOST]}
            if sl and on:
                t = sl.get("title")
                if t and t["place"] != "card" and not (t["text"] == name["text"] and t["place"] == "corner"):
                    continue
                if t and t["place"] == "card":  # its words may be the AI's, or changed by hand
                    name = {"text": t["text"]}
                try:
                    sl["title"] = wording.clean({**name, "note": (t or {}).get("note", ""), "place": place, "theme": theme if place == "card" else (t or {}).get("theme")})
                except ValueError as e:
                    raise EditError(str(e)) from None
            elif not on:
                if sl and sl.get("title", {}).get("place") == "card":
                    sl.pop("title")
                for x in ch["slots"]:
                    if x.get("title", {}).get("text") == name["text"]:
                        x.pop("title")

    def cards(self, cards: list[dict]) -> None:
        """A card for each chapter, with its own words and picture. One that names the picture it replaces (`was`) only
        changes that, where it's still there. A chapter that was renamed or moved meanwhile, and a title someone put over
        a first clip or opened the film with, stay as they are."""
        done = 0
        for c in cards:
            ch = self.plan["chapters"][c["chapter"]] if 0 <= c["chapter"] < len(self.plan["chapters"]) else None
            if not ch or not ch["slots"] or ch["name"] != c["name"]:
                continue
            sl = ch["slots"][0]
            t = sl.get("title") or {}
            try:
                if c.get("was"):
                    if t.get("place") == "card" and t.get("theme") == c["was"]:
                        sl["title"], done = wording.clean({**t, "theme": c["theme"]}), done + 1
                elif not t or t["place"] in ("corner", "card"):
                    sl["title"], done = wording.clean({"text": c["text"], "note": c.get("note", ""), "place": "card", "theme": c["theme"]}), done + 1
            except ValueError as e:
                raise EditError(str(e)) from None
        if not done:
            raise EditError("no chapter has a card to change")

    # --- saving ---------------------------------------------------------------------

    def finish(self, history: bool = True) -> dict:
        """Prune stale coverage, re-resolve times, refresh meta, keep history, write."""
        self.retag()
        self.plan["must_include_coverage"] = [{"item": i, "shot": s} for i, s in self.covered_items().items()]
        for ch in self.plan["chapters"]:
            for sl in ch["slots"]:
                sl.setdefault("alternates", [])
        resolve(self.plan, self.by_id, self.dir)
        self._inherit()
        colors.fill(self.plan, self.dir)
        steadying.fill(self.dir, self.plan)
        follow.fill(self.dir, self.plan, self.spec.aspect)
        check = validate(self.plan, self.by_id, self.spec)
        self.plan["meta"] = {**self.plan.get("meta", {}), "runtime_s": round(check.runtime_s, 2),
                             "places_share": round(check.places_share, 3), "people_share": round(check.people_share, 3),
                             "problems": check.problems, "problem_kinds": check.kinds, "edited": True}
        if history:
            snapshot(self.dir)
        write_text(self.dir / "plan.json", json.dumps(self.plan, indent=1))
        return self.plan


def place_in_new_cut(project_dir: Path, spec: Spec, skips: list[str], auto_color: bool = False,
                     recordings: dict | None = None, must_skips: list[str] = ()) -> dict:
    """Right after the planner wrote a new plan.json: keep the film's skipped marked moments skipped, and put every
    other marked moment in. Recordings keep the color and framing they were given. Part of the same undo step as the new cut."""
    cut = Cut.load(project_dir, spec)
    known = {m["id"] for m in cut.marks}
    cut.plan["marker_skips"] = [m for m in skips if m in known]
    cut.plan["must_skips"] = [n for n in must_skips if n in map(must_name, spec.must_include)]
    cut.plan["auto_color"] = auto_color
    cut.plan["recordings"] = recordings or {}
    failed = cut.place_markers()
    cut.finish(history=False)
    return {"marked": len(cut.marks), "failed": len(failed)}


def marker_states(project_dir: Path, spec: Spec, marks: list[dict]) -> list[dict]:
    """Each of the project's markers (found or not) with where it stands in this film: in_cut (with the clip),
    missing, skipped, not_found (its recording isn't in the event any more), or no_cut yet."""
    if not (project_dir / "plan.json").exists():
        return [{**m, "state": "no_cut" if m["found"] else "not_found", "clip": None} for m in marks]
    cut = Cut.load(project_dir, spec)
    missing = {m["id"] for m in cut.missing_markers()}
    out = []
    for m in marks:
        clip = None
        if m["found"]:
            for ci, ch in enumerate(cut.plan["chapters"]):
                for si, sl in enumerate(ch["slots"]):
                    if clip is None and markers_mod.covers(m, *cut.take_span(sl)):
                        clip = {"chapter": ci, "index": si}
        state = ("not_found" if not m["found"] else "skipped" if m["id"] in cut.skips()
                 else "missing" if m["id"] in missing else "in_cut")
        out.append({**m, "state": state, "clip": clip})
    return out


def wishes_of(project_dir: Path) -> dict:
    """What the description asks for outright, as the last story or cut read it (spike/wishes.py)."""
    f = project_dir / "wishes.json"
    return json.loads(read_text(f)).get("wishes", {}) if f.exists() else {}


def _ord(day: str) -> int:
    from datetime import date
    try:
        return date.fromisoformat(day).toordinal()
    except ValueError:
        return 0


def history_dir(project_dir: Path) -> Path:
    return project_dir / "history"


def undo_steps(project_dir: Path) -> int:
    d = history_dir(project_dir)
    return len(list(d.glob("plan-*.json"))) if d.exists() else 0


def snapshot(project_dir: Path) -> None:
    """Keep the current plan.json so the next change can be undone."""
    src = project_dir / "plan.json"
    if not src.exists():
        return
    d = history_dir(project_dir)
    d.mkdir(exist_ok=True)
    files = sorted(d.glob("plan-*.json"))
    n = int(files[-1].stem.split("-")[1]) + 1 if files else 1
    write_text(d / f"plan-{n:04d}.json", read_text(src))
    for old in files[:max(0, len(files) + 1 - HISTORY_KEEP)]:
        old.unlink()


def undo_keeping_marks(project_dir: Path, spec: Spec) -> dict:
    """Undo; a marked moment the undo takes out of the cut counts as skipped in this film, so undoing "Added your
    marked moment" doesn't leave the film blocked from export."""
    marks = markers_mod.load(project_dir)
    if not marks or not (project_dir / "plan.json").exists():
        return undo(project_dir)
    cut = Cut.load(project_dir, spec)
    was_in = {m["id"] for m in marks} - {m["id"] for m in cut.missing_markers()} - set(cut.skips())
    undo(project_dir)
    cut = Cut.load(project_dir, spec)
    gone = [m["id"] for m in cut.missing_markers() if m["id"] in was_in]
    if not gone:
        return cut.plan
    for mid in gone:
        cut._skip(mid)
    return cut.finish(history=False)


def undo(project_dir: Path) -> dict:
    files = sorted(history_dir(project_dir).glob("plan-*.json")) if history_dir(project_dir).exists() else []
    if not files:
        raise EditError("nothing to undo")
    shutil.move(files[-1], project_dir / "plan.json")
    return json.loads(read_text(project_dir / "plan.json"))


OPS = {"swap", "replace", "trim", "remove", "lock", "move", "length", "add_must_have", "add_marker", "skip_marker",
       "skip_must_have", "add", "unskip_marker", "forget_marker", "unmark", "place_markers", "color", "adjust", "auto_color", "copy_color",
       "recording", "put_back", "frame", "speed", "steady", "title", "titles", "cards"}


def apply(project_dir: Path, spec: Spec, op: dict) -> dict:
    """Apply one operation and save; returns the new plan."""
    name = op.get("op")
    if name == "undo":
        plan = undo_keeping_marks(project_dir, spec)
        steadying.fill(project_dir, plan)
        follow.fill(project_dir, plan, spec.aspect)
        return plan
    if name not in OPS:
        raise EditError(f"unknown edit {name!r}")
    cut = Cut.load(project_dir, spec)
    had = cut.covered_items()
    args = {k: v for k, v in op.items() if k != "op"}
    try:
        getattr(cut, name)(**args)
    except TypeError:
        raise EditError(f"{name} needs: {_signature(name)}") from None
    for item in had.keys() - cut.covered_items().keys():  # someone took it out themselves, so it isn't "missing"
        cut.skip_must_have(item)
    return cut.finish()


def apply_many(project_dir: Path, spec: Spec, ops: list[dict], history: bool = True) -> tuple[dict, list[str]]:
    """Apply several operations as one change (one undo step); skip the ones that fail. Every chapter and index
    refers to the cut as it was before the change (that is how a model reads a listing), so removing clip 3
    doesn't shift what "clip 5" means. Fields an operation doesn't take are ignored. Returns the plan and why
    each skipped op failed."""
    import inspect
    cut = Cut.load(project_dir, spec)
    chapters = list(cut.plan["chapters"])
    targets = []
    for op in ops:  # pin each op to the clip object it names, before anything moves
        try:
            targets.append(cut.slot(op["chapter"], op["index"]) if "chapter" in op and "index" in op else None)
        except EditError:
            targets.append(False)
    skipped = []
    for op, target in zip(ops, targets):
        name = op.get("op")
        try:
            if name not in OPS:
                raise EditError(f"unknown edit {name!r}")
            if target is False:
                raise EditError("that clip is not in the cut")
            params = set(inspect.signature(getattr(Cut, name)).parameters) - {"self", "span", "by_hand"}
            args = {k: v for k, v in op.items() if k in params or (name in ("trim", "replace") and k in ("in", "out"))}
            if target is not None:
                if target.get("locked") and name in ("swap", "replace", "trim", "remove", "move"):
                    raise EditError("that clip is locked")
                args["chapter"], args["index"] = cut.where(target)
                if name == "trim":
                    args["by_hand"] = False  # these come from the model, which can't hear the footage
            elif args.get("chapter") is not None and name in ("length", "adjust", "add"):
                if not 0 <= args["chapter"] < len(chapters):
                    raise EditError("that chapter is not in the cut")
                args["chapter"] = cut.plan["chapters"].index(chapters[args["chapter"]])
            had = cut.covered_items() if name == "remove" else {}
            getattr(cut, name)(**args)
            for item in had.keys() - cut.covered_items().keys():  # taking it out was the request; losing it to a swap wasn't
                cut.skip_must_have(item)
        except (EditError, TypeError) as e:
            skipped.append(f"{name}: {e if isinstance(e, EditError) else 'bad arguments'}")
    return cut.finish(history), skipped


def _signature(name: str) -> str:
    import inspect
    params = list(inspect.signature(getattr(Cut, name)).parameters)[1:]
    return ", ".join(p for p in params if p not in ("span",)) + (", in, out" if name in ("trim", "replace") else "")


def candidates(project_dir: Path, spec: Spec, chapter: int, index: int, n: int = 8) -> list[dict]:
    """Unused usable shots that could take this clip's place: same day first, then the same focus, nearest in
    time, best fit. Each with its best span, resolved for preview."""
    cut = Cut.load(project_dir, spec)
    sl = cut.slot(chapter, index)
    here = cut.by_id.get(sl["shot"])
    day = (here.get("time") or "")[:10] if here else ""
    focus = here["desc"]["focus"] if here else None
    when = here.get("time") or "" if here else ""
    pool = [r for r in cut.by_id.values() if r["id"] != sl["shot"] and r["desc"]["usable"]
            and r["duration"] >= mo.GOOD_CLIP_S and not cut.shown(r) and r["id"] not in cut.unwanted]

    def key(r):
        same_day = (r.get("time") or "")[:10] == day
        gap = abs(_seconds(r.get("time")) - _seconds(when)) if r.get("time") and when else 1e9
        return (not same_day, r["desc"]["focus"] != focus, -(strong(r)), -r["desc"]["brief_fit"], gap, r["id"])

    out, seen = [], set()
    for r in sorted(pool, key=key):
        if len(out) == n:
            break
        shot, a, b = cut.clip_for(r["id"])
        if (shot, a) in seen:  # two windows of one moment
            continue
        seen.add((shot, a))
        shift = cut.by_id[shot]["start"] - r["start"]  # times count from the window offered, even before it
        a, b = round(a + shift, 2), round(b + shift, 2)
        out.append({"shot": r["id"], "in": a, "out": b, "summary": r["desc"].get("summary", ""),
                    "brief_fit": r["desc"]["brief_fit"], "alternates": []})
    resolve({"chapters": [{"slots": out}]}, cut.by_id, project_dir)  # adds take times and focus
    for o in out:
        o.pop("alternates")
    return out


def _seconds(t: str | None) -> float:
    from datetime import datetime
    try:
        return datetime.fromisoformat(t).timestamp() if t else 0.0
    except ValueError:
        return 0.0
