"""Stage 6: plan the story from the brief, the story spec and the catalog.

    uv run python -m spike.plan [--config local.toml] [--spec story.toml] [--baseline]

The model gets the brief, the hand-written story spec and a compact catalog.
It plans in steps, because local models write plans far shorter than asked
when told to write a whole 7-10 minute film in one reply:

1. an outline: seconds of runtime and of place footage per chapter;
2. per chapter, a first pass for its slots: whole moments (spike/moments.py:
   a conversation, a laugh, an action), a reason and ranked alternates, sized
   to that chapter's seconds; then, while it is short, batches of "about N
   more clips". The model never sets a time, so it can't cut into talk. A
   chapter still short after its calls is topped up by code with the best
   unused moments from the same days. Clips run in shooting order inside
   each chapter.
3. the model looks at frames around every clip and lets an action that is
   still going on at an edge finish (spike/edges.py).

The catalogue sits at the front of every request, so the server can reuse its
prompt cache between steps. Code then checks the whole plan:

- every shot id exists in the catalog and is usable
- every in/out point lies inside its shot (or runs on into the windows that
  directly continue it), and clips are long enough
- no footage is used twice
- total runtime is within the spec's minutes
- the places share of runtime is within the spec
- every must-include item is covered by a slot in the plan

--baseline skips the model
and builds a plan from brief_fit scores alone, as a point of comparison.
Writes plan.json. Console output: counts, runtime, shares, problem kinds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from spike.files import read_text, write_text
from spike import logs, moments as mo
from spike.config import Config, load_config
from spike.describe import load_catalog
from spike import wishes as asked
from spike.audio import load_audio
from spike.ingest import load_takes
from spike.shots import load_segments
from spike.llm import LocalModel, ModelError

ROLES = ["opener", "establishing", "interaction", "reaction", "peak", "scenery", "transition", "closer"]
MIN_CLIP_S = 1.0  # what a person may trim a clip to; clips the plan picks are at least mo.GOOD_CLIP_S
MAX_CLIP_S = mo.MAX_CLIP_S
TIME_EPS = 0.006  # plan times are rounded to 2 decimals; shot lengths are not
MERGE_GAP_S = 5.0  # clips from one recording this close together play through the gap instead of cutting
CHAPTER_CAP = 0.35  # without strong-footage counts: at most this share of a chapter's days' footage
SCENE_GAP_S = 5 * 60  # no footage for this long starts a new scene
STRONG_CAP = 0.5  # a chapter gets at most half its days' strong footage...
FLOOR_CAP = 0.2  # ...or a fifth of all their footage, whichever is more
MAX_PER_TAKE_S = 45.0  # at most this much film from any one recording...
TAKE_SHARE = 0.3  # ...or this share of a long one, so a long conversation isn't cut off by the rule

_SPAN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["shot", "in", "out"],
    "properties": {"shot": {"type": "string"}, "in": {"type": "number", "minimum": 0},
                   "out": {"type": "number", "minimum": 0}},
}

PLAN_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "chapters", "must_include_coverage"],
    "properties": {
        "title": {"type": "string", "maxLength": 120},
        "chapters": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "slots"],
                "properties": {
                    "name": {"type": "string", "maxLength": 80},
                    "slots": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["role", "shot", "in", "out", "reason", "alternates"],
                            "properties": {
                                "role": {"type": "string", "enum": ROLES},
                                "shot": {"type": "string"},
                                "in": {"type": "number", "minimum": 0},
                                "out": {"type": "number", "minimum": 0},
                                "reason": {"type": "string", "maxLength": 200},
                                "alternates": {"type": "array", "maxItems": 3, "items": _SPAN},
                            },
                        },
                    },
                },
            },
        },
        "must_include_coverage": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["item", "shot"],
                "properties": {"item": {"type": "integer", "minimum": 1}, "shot": {"type": "string"}},
            },
        },
    },
}

OUTLINE_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "chapters"],
    "properties": {
        "title": {"type": "string", "maxLength": 120},
        "chapters": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "days", "seconds", "place_seconds", "idea"],
                "properties": {
                    "name": {"type": "string", "maxLength": 80},
                    "days": {"type": "array", "items": {"type": "string", "maxLength": 10}},
                    "seconds": {"type": "number", "minimum": 0},
                    "place_seconds": {"type": "number", "minimum": 0},
                    "idea": {"type": "string", "maxLength": 300},
                },
            },
        },
    },
}

_PICK_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["role", "moment", "reason", "alternates"],
    "properties": {
        "role": {"type": "string", "enum": ROLES},
        "moment": {"type": "string"},
        "reason": {"type": "string", "maxLength": 200},
        "alternates": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
    },
}

CHAPTER_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["slots", "must_include_coverage"],
    "properties": {
        "slots": {"type": "array", "items": _PICK_SCHEMA},
        "must_include_coverage": PLAN_SCHEMA["properties"]["must_include_coverage"],
    },
}

FOUND_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["found"],
    "properties": {"found": {"type": "array", "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["item", "clip"],
        "properties": {"item": {"type": "integer"}, "clip": {"type": ["string", "null"]}},
    }}},
}

SYSTEM_PROMPT = """You are the editor of a film made from someone's own videos. You plan it
from a catalogue of moments; you never see the footage itself. You work in
steps: first an outline of the chapters, then one chapter at a time.

The brief says what its maker wants this film to be. It matters more than
anything else here: when moments compete, the one that serves the brief wins,
and what the brief leaves out stays out.

Rules:
- Use only moment ids from the catalogue. A moment is always used whole: it
  starts before the first word or action and ends after the last, so you
  never set times. Its length is how long it will run in the film.
- A length marked "+" means the moment carries straight on into the next id.
  Pick both, in order, when the exchange is worth hearing out; they play
  without a cut.
- Fewer, longer clips feel calmer than many short cuts. Never use a moment
  twice.
- Ids in square brackets are the shots a moment shows, as must-include items
  name them.
- Follow the story spec: its chapters in order, its runtime, its share of
  places versus people, and every must-include item.
- Keep shooting order inside a chapter unless the story needs otherwise.
- Build each chapter with an opener or establishing shot, then interaction
  and reaction moments, and a closer. Mark the film's climax as "peak".
- For each slot give a one-line reason and up to two alternates (ids of
  other moments that could fill the same slot), best first.
- sound is the moment's own audio. Laughter, singing, cheering and a child's
  voice usually mark the real moments: prefer those. Judge a conversation by
  what is said: skip small talk and instructions to the camera.
- Fill each chapter up to the seconds you are given, but only with moments worth watching. Leave out
  footage where nothing much happens, and don't repeat one ongoing activity:
  from a long recording take only its best moments, about 45 s of it at most. A chapter that runs short is
  better than one padded with similar clips.
- must_include_coverage lists, for each must-include item (numbered from 1),
  the moment that covers it.

Reply with one JSON object only."""


@dataclass
class Spec:
    min_minutes: float = 7.0
    max_minutes: float = 10.0
    places_share_min: float = 0.0
    places_share_max: float = 1.0
    chapters: list[dict] = field(default_factory=list)  # [{name, hint, days?, seconds?}]
    must_include: list[str] = field(default_factory=list)
    featured: list[str] = field(default_factory=list)
    tone: str = ""
    shape: str = ""
    aspect: str = "wide"  # the film's frame (engine/framing.py); kept with the project
    notes: str = ""
    auto_length: bool = False  # as long as the good footage lasts: the minutes above are what that comes to

    @classmethod
    def load(cls, path: Path) -> "Spec":
        with path.open("rb") as f:
            d = tomllib.load(f)
        spec = cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})
        spec.chapters = [c if isinstance(c, dict) else {"name": c} for c in spec.chapters]
        return spec

    def render(self) -> str:
        lines = [f"Runtime: as long as it needs and no longer, at most {self.max_minutes:g} minutes. Every moment that matters "
                 "is in; leave out repeats, near-duplicates and anything without impact."] if self.auto_length else [
            f"Runtime: {self.min_minutes:g} to {self.max_minutes:g} minutes."]
        lines.append(f"Places, scenery, wildlife, food and activities (focus=place) must fill between "
                     f"{self.places_share_min:.0%} and {self.places_share_max:.0%} of the runtime.")
        if self.chapters:
            lines.append("Chapters, in order:")
            lines += [f"  - {c['name']}" + (f" ({', '.join(c['days'])})" if c.get("days") else "")
                      + (f": {c['hint']}" if c.get("hint") else "") for c in self.chapters]
        if self.must_include:
            lines.append("Must include:")
            lines += [f"  {i}. {m}" for i, m in enumerate(self.must_include, 1)]
        if self.featured:
            lines.append("Feature these people: " + ", ".join(self.featured))
        if self.tone:
            lines.append(f"Tone: {self.tone}")
        if self.shape:
            lines.append(f"Shape: {self.shape}")
        if self.notes:
            lines.append(self.notes.strip())
        return "\n".join(lines)


SOUND_TAGS = ["laughter", "singing", "cheering", "crying", "child_voice", "music", "waves", "water", "vehicle", "birds"]
LIVELY = {"laughter", "singing", "cheering", "child_voice"}


def sound_text(r: dict) -> str:
    """The segment's own sound, from audio.jsonl: top events with times, and what is said."""
    a = r.get("audio")
    if not a:
        return "-"
    top = sorted((e for e in a["events"] if e["tag"] in SOUND_TAGS), key=lambda e: -e["score"])[:4]
    parts = [f"{e['tag']} {e['start']:.1f}-{e['end']:.1f}" for e in sorted(top, key=lambda e: e["start"])]
    words = " ".join(p["text"] for p in a["speech"]).strip()
    if words:
        parts.append(f'says "{words[:160]}" {a["speech"][0]["start"]:.1f}-{a["speech"][-1]["end"]:.1f}')
    elif any(e["tag"] == "speech" for e in a["events"]):
        parts.append("talking")
    return "; ".join(parts) or "quiet"


def lively(r: dict) -> bool:
    return any(e["tag"] in LIVELY for e in (r.get("audio") or {}).get("events", []))


def compact_catalog(rows: list[dict]) -> str:
    """One line per moment: id | time | length | focus/type | fit | emotion | who | summary | place | sound."""
    lines = ["id [shots shown] | time | length (+ = carries straight on into the next id) | focus/type | fit | "
             "emotion | who | summary | place | sound"]
    for r in rows:
        d = r["desc"]
        who = ", ".join(p["who"] for p in d["people"]) or "-"
        if r.get("names"):  # recognised faces, from the People library
            who = ", ".join(r["names"]) + ("; " + who if who != "-" else "")
        lines.append(" | ".join([
            r["id"] + (f" [{', '.join(r['windows'])}]" if r.get("windows") else ""),
            (r.get("time") or "?")[:16].replace("T", " "),
            f"{r['duration']:.1f}s" + ("+" if r.get("next") else ""), f"{d['focus']}/{d['moment_type']}",
            str(d["brief_fit"]), d["emotion"], who, d["summary"].replace("\n", " "), d["place"] or "-",
            sound_text(r),
        ]))
    return "\n".join(lines)


# --- joined windows -------------------------------------------------------------
# Long shots are cut into ~8 s windows, blind to what happens in them. A clip may
# start in one window and run on into the windows that directly follow it in the
# same shot, so a moment that straddles a window boundary can still be used whole.

def link_windows(catalog: list[dict], shot_index: dict[str, int]) -> None:
    """Set r["next"] on each segment directly continued, in the same shot, by another catalogued one."""
    by_take: dict[str, list[dict]] = defaultdict(list)
    for r in catalog:
        r.pop("next", None)
        by_take[r["take"]].append(r)
    for rs in by_take.values():
        rs.sort(key=lambda r: r["start"])
        for a, b in zip(rs, rs[1:]):
            if (a["id"] in shot_index and shot_index[a["id"]] == shot_index.get(b["id"])
                    and abs(b["start"] - a["end"]) < 0.05):
                a["next"] = b["id"]


def reach(shot: str, catalog: dict[str, dict]) -> float:
    """How far, in seconds from the start of shot, a clip starting in it may run."""
    rec = catalog[shot]
    total, r = rec["duration"], rec
    while r.get("next") in catalog and total < MAX_CLIP_S + rec["duration"]:
        r = catalog[r["next"]]
        total += r["duration"]
    return total


def covered(shot: str, a: float, b: float, catalog: dict[str, dict]) -> list[str]:
    """The segments a clip (a to b seconds from the start of shot) shows more than a sliver of."""
    out, r, offset = [], catalog.get(shot), 0.0
    while r is not None:
        lo, hi = offset, offset + r["duration"]
        if min(b, hi) - max(a, lo) > 0.05:
            out.append(r["id"])
        if b <= hi + TIME_EPS:
            break
        offset, r = hi, catalog.get(r.get("next"))
    return out


def span_of(slot: dict, catalog: dict[str, dict]) -> tuple[str, float, float]:
    """A clip as (take, start, end) in take times."""
    rec = catalog[slot["shot"]]
    return rec["take"], rec["start"] + slot["in"], rec["start"] + slot["out"]


def overlaps(a: tuple[str, float, float], b: tuple[str, float, float]) -> bool:
    """Whether two clips show the same footage (more than a sliver of it)."""
    return a[0] == b[0] and min(a[2], b[2]) - max(a[1], b[1]) > 0.05


# --- validation ---------------------------------------------------------------

@dataclass
class Check:
    problems: list[str]
    kinds: dict[str, int]
    runtime_s: float
    places_share: float
    people_share: float


def film_seconds(slot: dict) -> float:
    """How long a clip lasts in the film: a slowed one lasts longer than its footage."""
    return (slot["out"] - slot["in"]) / slot.get("speed", 1)


def validate(plan: dict, catalog: dict[str, dict], spec: Spec) -> Check:
    problems: list[str] = []
    kinds: dict[str, int] = defaultdict(int)

    def bad(kind: str, msg: str):
        kinds[kind] += 1
        problems.append(msg)

    def check_span(where: str, shot: str, a: float, b: float) -> bool:
        rec = catalog.get(shot)
        if rec is None:
            bad("unknown_shot", f"{where}: shot {shot!r} is not in the catalogue")
            return False
        limit = reach(shot, catalog)
        if not (0 <= a < rec["duration"] and a < b <= limit + TIME_EPS):
            extra = f", or up to {limit:.2f} running on into {rec['next']}" if rec.get("next") else ""
            bad("bad_time", f"{where}: in/out {a}-{b} is outside shot {shot} (0-{rec['duration']:.2f}{extra})")
            return False
        return True

    used: dict[str, str] = {}
    spans: list[tuple[tuple, str]] = []
    runtime = places = people = 0.0
    for ci, ch in enumerate(plan["chapters"], 1):
        for si, slot in enumerate(ch["slots"], 1):
            where = f"chapter {ci} slot {si}"
            if not check_span(where, slot["shot"], slot["in"], slot["out"]):
                continue
            length = slot["out"] - slot["in"]
            if length < MIN_CLIP_S:
                bad("too_short", f"{where}: clip is {length:.1f}s, minimum {MIN_CLIP_S:g}s")
            elif length > MAX_CLIP_S:
                bad("too_long", f"{where}: clip is {length:.1f}s, maximum {MAX_CLIP_S:g}s")
            span = span_of(slot, catalog)
            for other, at in spans:
                if overlaps(span, other):
                    bad("reused", f"{where}: footage of shot {slot['shot']} is already used at {at}")
            spans.append((span, where))
            for seg in covered(slot["shot"], slot["in"], slot["out"], catalog):
                used.setdefault(seg, where)
            length = film_seconds(slot)
            runtime += length
            focus = catalog[slot["shot"]]["desc"]["focus"]
            places += length if focus == "place" else 0
            people += length if focus == "people" else 0
            for ai, alt in enumerate(slot["alternates"], 1):
                check_span(f"{where} alternate {ai}", alt["shot"], alt["in"], alt["out"])

    if spec.auto_length:
        pass  # it is as long as it is
    elif runtime < spec.min_minutes * 60 or runtime > spec.max_minutes * 60:
        bad("runtime", f"runtime is {runtime / 60:.1f} min; it must be {spec.min_minutes:g}-{spec.max_minutes:g} min")
    share = places / runtime if runtime else 0.0
    if share < spec.places_share_min - 0.02:
        bad("places_share", f"places fill {share:.0%} of the runtime; at least {spec.places_share_min:.0%} needed "
                            "(swap people shots for place, scenery, wildlife, food or activity shots)")
    elif share > spec.places_share_max + 0.02:
        bad("places_share", f"places fill {share:.0%} of the runtime; at most {spec.places_share_max:.0%} allowed")

    if spec.chapters:
        want = [c["name"].strip().lower() for c in spec.chapters]
        got = [c["name"].strip().lower() for c in plan["chapters"]]
        missing = [c["name"] for c in spec.chapters if c["name"].strip().lower() not in got]
        if missing:
            bad("chapters", "missing chapters: " + ", ".join(missing))
        elif [g for g in got if g in want] != want:
            bad("chapters", "chapters are not in the spec's order")

    covered_items = {c["item"] for c in plan.get("must_include_coverage", []) if c["shot"] in used}
    for c in plan.get("must_include_coverage", []):
        if c["shot"] not in used:
            bad("coverage", f"must-include {c['item']} names shot {c['shot']}, which is not in the plan")
    for i, text in enumerate(spec.must_include, 1):
        if i not in covered_items and must_name(text) not in plan.get("must_skips", []):
            bad("must_include", f"must-include item {i} is not covered by any slot")

    return Check(problems, dict(kinds), runtime, share, people / runtime if runtime else 0.0)


def must_name(text: str) -> str:
    """A must-have without its list of shots: "the cake (shots T001.02)" -> "the cake"."""
    return text.split(" (shot")[0].strip()


def must_shots(text: str) -> list[str]:
    m = re.search(r"\(shots? ([^)]*)\)", text)
    return [s.strip() for s in m.group(1).split(",")] if m else []


# --- planners -------------------------------------------------------------------

def default_span(r: dict) -> tuple[float, float]:
    """A shot's best part, 3 to 8 seconds where it is that long. Blind to talk: see moments.at for clips."""
    d = r["desc"]["best_span"]
    a, b = mo.settle(d["start"], min(d["end"], d["start"] + 8), 0.0, r["duration"], [])
    return round(a, 2), round(b, 2)


def clip_of(m: dict, role: str, reason: str) -> dict:
    return {"role": role, "shot": m["shot"], "in": m["in"], "out": m["out"], "reason": reason, "alternates": []}


def take_caps(catalog: list[dict]) -> dict[str, float]:
    """Film seconds allowed from each recording."""
    length: dict[str, float] = defaultdict(float)
    for r in catalog:
        length[r["take"]] += r["duration"]
    return {t: max(MAX_PER_TAKE_S, TAKE_SHARE * x) for t, x in length.items()}


def chapter_list(spec: Spec, catalog: list[dict]) -> list[dict]:
    """The spec's chapters, or one per shooting day when the spec has none."""
    if spec.chapters:
        return spec.chapters
    days = sorted({(r.get("time") or "unknown")[:10] for r in catalog})
    return [{"name": f"Day {i}", "hint": f"shots from {d}"} for i, d in enumerate(days, 1)]


def strong(r: dict) -> bool:
    """Footage worth adding without the model's say-so: a high fit, lively sound, or decent scenery."""
    d = r["desc"]
    return d["usable"] and (d["brief_fit"] >= 4 or lively(r) or (d["focus"] == "place" and d["brief_fit"] >= 3))


def strong_footage(catalog: list[dict]) -> dict[str, float]:
    """Seconds of strong footage per shooting day."""
    out: dict[str, float] = defaultdict(float)
    for r in catalog:
        if strong(r):
            out[(r.get("time") or "unknown")[:10]] += r["duration"]
    return dict(out)


def worth_showing(catalog: list[dict]) -> dict[str, float]:
    """Film seconds per shooting day when the film may be as long as it needs: the strong moments, all of the lively
    ones and about half of the rest (the same view a second time, a longer look than it takes)."""
    out: dict[str, float] = defaultdict(float)
    left = take_caps(catalog)
    for m in sorted(mo.build(catalog), key=lambda m: (-lively(m), -m["desc"]["brief_fit"], m["id"])):
        if strong(m) and m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS:
            secs = min(m["duration"], left[m["take"]])
            left[m["take"]] -= secs
            out[(m.get("time") or "unknown")[:10]] += secs * (1 if lively(m) else STRONG_CAP)
    return dict(out)


def day_footage(catalog: list[dict]) -> dict[str, float]:
    """Usable seconds of footage per shooting day."""
    out: dict[str, float] = defaultdict(float)
    for r in catalog:
        if r["desc"]["usable"]:
            out[(r.get("time") or "unknown")[:10]] += r["duration"]
    return dict(out)


def budgets(spec: Spec, chapters: list[dict], outline: dict | None,
            footage: dict[str, float] | None = None,
            strong_s: dict[str, float] | None = None) -> list[tuple[float, float]]:
    """(seconds, place seconds) per chapter.

    A chapter with "seconds" in the story spec gets exactly that (how the app will make one longer or
    shorter). The rest share the remaining runtime as the outline split it, each capped by the footage on
    the days the outline gave it: half its strong footage or a fifth of all of it, whichever is more (or
    CHAPTER_CAP of all of it when strong counts aren't given). What a capped chapter can't use goes to
    the others; if every chapter is capped, the film comes out shorter rather than padded.
    """
    target = (spec.min_minutes + spec.max_minutes) / 2 * 60
    place_target = min(spec.places_share_max, spec.places_share_min + 0.03) * target
    got = {c["name"].strip().lower(): c for c in (outline or {}).get("chapters", [])}
    rows = [got.get(c["name"].strip().lower(), {}) for c in chapters]
    fixed = [float(c["seconds"]) if c.get("seconds") else None for c in chapters]
    free = max(0.0, target - sum(f for f in fixed if f is not None))
    want = [max(float(r.get("seconds", 0)), 0.0) for r in rows]
    mean = sum(want) / len(want) if any(want) else 1.0
    want = [x if x > 0 else mean / 2 for x in want]
    caps = []
    for r in rows:
        days = [d for d in r.get("days", []) if footage and d in footage]
        if not days:
            caps.append(float("inf"))
        elif strong_s is None:
            caps.append(CHAPTER_CAP * sum(footage[d] for d in days))
        else:
            caps.append(max(STRONG_CAP * sum(strong_s.get(d, 0.0) for d in days),
                            FLOOR_CAP * sum(footage[d] for d in days)))
    secs = [0.0] * len(chapters)
    open_ = [i for i in range(len(chapters)) if fixed[i] is None]
    left = free
    while open_ and left > 0.5:  # share out, cap, and pass the excess on
        total_w = sum(want[i] for i in open_)
        capped = False
        for i in list(open_):
            share = left * want[i] / total_w
            if secs[i] + share >= caps[i]:
                left -= caps[i] - secs[i]
                secs[i] = caps[i]
                open_.remove(i)
                capped = True
        if not capped:
            for i in open_:
                secs[i] += left * want[i] / total_w
            left = 0.0
    secs = [f if f is not None else x for f, x in zip(fixed, secs)]
    places = [max(float(r.get("place_seconds", 0)), 0.0) for r in rows]
    if not any(places):
        places = secs[:]
    total_p = sum(places) or 1.0
    places = [p * place_target / total_p for p in places]
    return [(round(x, 1), round(min(p, 0.6 * x), 1)) for x, p in zip(secs, places)]


def apply_spec_days(outline: dict | None, chapters: list[dict]) -> dict:
    """The spec's own chapter days, when it gives them, override the outline's guess."""
    outline = json.loads(json.dumps(outline or {}))
    rows = outline.setdefault("chapters", [])
    by_name = {c["name"].strip().lower(): c for c in rows}
    for c in chapters:
        if c.get("days"):
            row = by_name.get(c["name"].strip().lower())
            if row is None:
                row = {"name": c["name"], "seconds": 0, "place_seconds": 0, "idea": ""}
                rows.append(row)
            row["days"] = list(c["days"])
    return outline


def chapter_days(outline: dict | None, chapters: list[dict], footage: dict[str, float]) -> list[set[str]]:
    got = {c["name"].strip().lower(): c for c in (outline or {}).get("chapters", [])}
    return [{d for d in got.get(c["name"].strip().lower(), {}).get("days", []) if d in footage} for c in chapters]


def check_chapter(slots: list[dict], by_id: dict[str, dict], used: list[tuple],
                  seconds: float, place_seconds: float) -> Check:
    """Validate one chapter's slots against its budget and the shots used so far."""
    lo, hi = 0.85 * seconds, 1.2 * seconds
    sub = Spec(min_minutes=lo / 60, max_minutes=hi / 60,
               places_share_min=max(0.0, place_seconds / seconds - 0.08) if seconds else 0.0)
    check = validate({"chapters": [{"name": "c", "slots": slots}], "must_include_coverage": []}, by_id, sub)
    check.problems = [p for p in check.problems if not p.startswith("runtime is")]
    if lo <= check.runtime_s <= hi:
        check.kinds.pop("runtime", None)
    else:
        mean = check.runtime_s / len(slots) if slots else 3.5
        n = max(1, round(abs(seconds - check.runtime_s) / max(mean, 2.0)))
        verb = "add about" if check.runtime_s < lo else "remove about"
        check.problems.insert(0, f"the chapter runs {check.runtime_s:.0f}s in {len(slots)} clips; it needs "
                                 f"{lo:.0f}-{hi:.0f}s, so {verb} {n} clips")
    for i, slot in enumerate(slots, 1):
        if slot["shot"] not in by_id:
            continue
        if any(overlaps(span_of(slot, by_id), u) for u in used):
            check.problems.append(f"slot {i}: shot {slot['shot']} is already used in an earlier chapter")
            check.kinds["reused"] = check.kinds.get("reused", 0) + 1
    return check


def merge_close(slots: list[dict], by_id: dict[str, dict], blocked: list[tuple],
                max_gap: float = MERGE_GAP_S) -> tuple[list[dict], dict[str, str]]:
    """Join consecutive clips from one continuous shot when the footage between them is shorter than
    max_gap: the film plays through the gap instead of cutting it out. Never across a real cut (reach
    stops there), past MAX_CLIP_S, or through footage in `blocked` (take spans). Returns the slots and a map
    {absorbed shot: shot it now belongs to}, so must-include coverage can follow."""
    out: list[dict] = []
    renamed: dict[str, str] = {}
    for sl in slots:
        if out:
            prev = out[-1]
            a, b = by_id[prev["shot"]], by_id[sl["shot"]]
            if a["take"] == b["take"]:
                b_in = b["start"] + sl["in"] - a["start"]  # times relative to prev's shot
                b_out = b["start"] + sl["out"] - a["start"]
                gap = b_in - prev["out"]
                if (-TIME_EPS <= gap <= max_gap and b_out <= reach(prev["shot"], by_id) + TIME_EPS
                        and b_out - prev["in"] <= MAX_CLIP_S
                        and not any(overlaps((a["take"], a["start"] + prev["out"], a["start"] + b_in), x)
                                    for x in blocked)):
                    prev["out"] = round(b_out, 2)
                    if sl.get("role") == "peak":
                        prev["role"] = "peak"
                    prev["reason"] = f"{prev['reason']} / {sl['reason']}"[:300]
                    if sl["shot"] != prev["shot"]:
                        renamed[sl["shot"]] = prev["shot"]
                        for k, v in renamed.items():
                            if v == sl["shot"]:
                                renamed[k] = prev["shot"]
                    continue
        out.append(sl)
    return out, renamed


def shooting_order(slots: list[dict], by_id: dict[str, dict]) -> list[dict]:
    return sorted(slots, key=lambda s: ((by_id[s["shot"]].get("time") or ""), by_id[s["shot"]]["start"], s["shot"], s["in"]))


def top_up(slots: list[dict], by_id: dict[str, dict], taken: list[tuple], seconds: float,
           place_seconds: float = 0.0, days: set[str] | None = None,
           per_take: dict[str, float] | None = None, moments: list[dict] | None = None) -> list[dict]:
    """Add the best unused strong moments from the chapter's days: place moments first while the chapter is short
    of its place seconds (even past its length, up to 115%), then others until it reaches 95% of its seconds.
    Never weak filler, never too much of one recording. `taken` is the footage already in the film (take spans);
    what is added joins it."""
    days = days or {(by_id[s["shot"]].get("time") or "")[:10] for s in slots if s["shot"] in by_id}
    per_take = per_take if per_take is not None else defaultdict(float)
    caps = take_caps(list(by_id.values()))
    moments = mo.build(list(by_id.values())) if moments is None else moments
    pool = sorted((m for m in moments if strong(m) and m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS
                   and (m.get("time") or "")[:10] in days),
                  key=lambda m: (-(m["desc"]["brief_fit"] + lively(m)), -m["stats"].get("sharpness", 0), m["id"]))
    runtime = sum(s["out"] - s["in"] for s in slots)
    places = sum(s["out"] - s["in"] for s in slots if by_id[s["shot"]]["desc"]["focus"] == "place")
    added: list[dict] = []
    for want_place in (True, False):
        for m in pool:
            is_place, length = m["desc"]["focus"] == "place", m["duration"]
            if want_place:
                if not is_place or places >= place_seconds or runtime >= 1.15 * seconds:
                    continue
            elif runtime >= 0.95 * seconds:
                break
            span = (m["take"], m["start"], m["end"])
            if (runtime + length > max(1.2 * seconds, seconds + 2) and slots + added  # far too long for what's left
                    or per_take.get(m["take"], 0.0) + length > caps[m["take"]] or any(overlaps(span, t) for t in taken)):
                continue
            per_take[m["take"]] = per_take.get(m["take"], 0.0) + length
            added.append(clip_of(m, "scenery" if is_place else "interaction", "added by code: the chapter was short"
                                 + (" of place shots" if want_place else "")))
            taken.append(span)
            runtime += length
            places += length if is_place else 0
    return shooting_order(slots + added, by_id) if added else slots


def scenes(moments: list[dict]) -> list[list[dict]]:
    """Moments in the order they were filmed, split wherever nothing worth showing was filmed for SCENE_GAP_S."""
    timed = sorted((datetime.fromisoformat(m["time"]).timestamp(), m["id"], m) for m in moments if m.get("time"))
    out: list[list[dict]] = []
    last = None
    for at, _, m in timed:
        if last is None or at - last > SCENE_GAP_S:
            out.append([])
        out[-1].append(m)
        last = at
    return out


def missed_scenes(slots: list[dict], by_id: dict[str, dict], taken: list[tuple], days: set[str], per_take: dict[str, float],
                  moments: list[dict]) -> list[dict]:
    """For a film as long as it needs: the best moment of every scene with strong footage that isn't in the film at all.
    What is added joins `taken`."""
    caps = take_caps(list(by_id.values()))
    good = [m for m in moments if strong(m) and m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS and (m.get("time") or "")[:10] in days]
    added = []
    for scene in scenes(good):
        if any(shown_in(m, taken) for m in scene):
            continue
        for m in sorted(scene, key=lambda m: (-(m["desc"]["brief_fit"] + lively(m)), -m["stats"].get("sharpness", 0), m["id"])):
            if per_take.get(m["take"], 0.0) + m["duration"] <= caps[m["take"]]:
                per_take[m["take"]] = per_take.get(m["take"], 0.0) + m["duration"]
                added.append(clip_of(m, "scenery" if m["desc"]["focus"] == "place" else "interaction",
                                     "added by code: nothing else from this scene was in the film"))
                taken.append((m["take"], m["start"], m["end"]))
                break
    return shooting_order(slots + added, by_id) if added else slots


def shown_in(m: dict, spans: list[tuple]) -> bool:
    return any(overlaps((m["take"], m["start"], m["end"]), s) for s in spans)


def plan_with_model(model: LocalModel, brief: str, spec: Spec, catalog: list[dict], rounds: int = 4
                    ) -> tuple[dict, Check, int]:
    """Outline, then each chapter in turn. Returns the plan, its check, and the number of model calls."""
    by_id = {r["id"]: r for r in catalog}
    named = " ".join(spec.must_include)
    everything = mo.build(catalog)
    # a shot under 3 s is only offered when a must-have names it
    moments = {m["id"]: m for m in everything
               if m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS or any(w in named for w in m["windows"])}
    caps = take_caps(catalog)
    cat_text = compact_catalog(list(moments.values()))
    chapters = chapter_list(spec, catalog)
    if not spec.chapters:
        spec = Spec(**{**spec.__dict__, "chapters": chapters})
    logs.info("plan: %d moments in %d shots, about %dk prompt tokens, %d chapters", len(moments), len(catalog),
              len(cat_text) // 4000 + 1, len(chapters))
    base = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Brief:\n{brief.strip()}\n\nStory spec:\n{spec.render()}\n\n"
                                    f"Catalogue:\n{cat_text}"},
    ]
    target = (spec.min_minutes + spec.max_minutes) / 2 * 60
    calls = 0

    def ask(messages, schema, name, max_tokens):
        nonlocal calls
        calls += 1
        reply = model.chat_json(messages, schema, max_tokens=max_tokens, temperature=0.3, schema_name=name)
        if reply.prompt_tokens and reply.prompt_tokens < len(cat_text) // 6:
            logs.warn("  the server read only %d prompt tokens: it may be truncating the catalogue "
                      "(raise its context length)", reply.prompt_tokens)
        return reply

    footage = day_footage(catalog)
    outline_q = {"role": "user", "content": (
        f"Step 1, the outline. Split about {target:.0f} seconds of film across the chapters, in order, "
        f"by how much good footage each has and how much it matters to the story; list the shooting days "
        f"(YYYY-MM-DD) each chapter draws on; say how many of each chapter's seconds should be "
        f"place-focused shots, and give a one-line idea per chapter. Usable footage per day: "
        + "; ".join(f"{d}: {v / 60:.1f} min" for d, v in sorted(footage.items()))
        + ". Chapter names: " + "; ".join(c["name"] for c in chapters) + ".")}
    try:
        outline = ask(base + [outline_q], OUTLINE_SCHEMA, "outline", 2000)
        outline_data = outline.data
    except ModelError as e:
        logs.warn("  outline failed (%s); splitting the runtime evenly", type(e).__name__)
        outline_data = None
    outline_data = apply_spec_days(outline_data, chapters) if outline_data or any(c.get("days") for c in chapters) \
        else outline_data
    budget = budgets(spec, chapters, outline_data, footage, strong_footage(catalog))
    days_of = chapter_days(outline_data, chapters, footage)
    logs.info("  budgets: %s", ", ".join(f"{b[0]:.0f}s" for b in budget))
    title = (outline_data or {}).get("title") or "Untitled"
    # Every chapter request shares this prefix, so the server's prompt cache is reused; earlier
    # chapters reach the model only as the list of shots it may not use again.
    history = base + [outline_q, {"role": "assistant", "content": json.dumps(outline_data or {})}]

    used: list[tuple] = []  # footage in earlier chapters, as take spans
    items_done: dict[int, str] = {}
    take_s: dict[str, float] = defaultdict(float)  # film seconds per recording, earlier chapters
    out_chapters = []
    for ci, (ch, (secs, place_secs)) in enumerate(zip(chapters, budget), 1):
        missing = [(i, m) for i, m in enumerate(spec.must_include, 1) if i not in items_done]
        ask_text = (
            f"Step 2, chapter {ci} of {len(chapters)}: \"{ch['name']}\""
            + (f" ({ch['hint']})" if ch.get("hint") else "") + f". Plan its slots in film order. "
            + (f"Use as many moments as it deserves, up to {secs:.0f} seconds (about {max(1, round(secs / 7))} moments): everything "
               f"that matters, nothing twice, " if spec.auto_length else
               f"It must run {secs:.0f} seconds in total (about {max(1, round(secs / 7))} moments), ") +
            f"with about {place_secs:.0f} s of place-focused shots. "
            + ("Do not use these moments, they are already in earlier chapters: "
               + ", ".join(i for i, m in moments.items() if shown_in(m, used)) + ". " if used else "")
            + ("Must-include items not covered yet (cover the ones that belong in this chapter"
               + (", and all of them, since this is the last chapter" if ci == len(chapters) else "") + "): "
               + "; ".join(f"{i}. {m}" for i, m in missing) + ". " if missing else "")
            + "Reply with this chapter's slots and the must-include items they cover.")
        messages = history + [{"role": "user", "content": ask_text}]
        taken = list(used)
        slots: list[dict] = []
        coverage: list[dict] = []

        def accept(data: dict) -> tuple[int, int]:
            """Keep the reply's valid new slots; repair times in code rather than spend a round on them."""
            kept = dropped = 0
            for pick in data["slots"]:
                m = moments.get(pick["moment"])
                if m is None:
                    dropped += 1
                    continue
                span = (m["take"], m["start"], m["end"])
                here = take_s[m["take"]] + sum(x["out"] - x["in"] for x in slots if by_id[x["shot"]]["take"] == m["take"])
                if any(overlaps(span, t) for t in taken) or here + m["duration"] > caps[m["take"]] + 0.5:
                    dropped += 1
                    continue
                sl = clip_of(m, pick["role"], pick["reason"])
                sl["alternates"] = [{k: moments[a][k] for k in ("shot", "in", "out")} for a in pick["alternates"]
                                    if a in moments and a != m["id"]]
                taken.append(span)
                slots.append(sl)
                kept += 1
            coverage.extend(data.get("must_include_coverage", []))
            return kept, dropped

        calls_here = 0
        for rnd in range(1, rounds + 1):
            try:
                reply = ask(messages, CHAPTER_SCHEMA, "chapter", 12000)
                calls_here += 1
            except ModelError as e:
                logs.warn("  chapter %d call %d failed (%s)", ci, rnd, type(e).__name__)
                continue
            kept, dropped = accept(reply.data)
            # chronological inside a chapter; clips close together in one recording become one clip
            slots[:], _ = merge_close(shooting_order(slots, by_id), by_id, used)
            taken[:] = used + [span_of(sl, by_id) for sl in slots]
            runtime = sum(sl["out"] - sl["in"] for sl in slots)
            if runtime >= (0.6 if spec.auto_length else 0.95) * secs or (rnd > 1 and kept == 0):
                break
            need = secs - runtime
            place_now = sum(sl["out"] - sl["in"] for sl in slots if by_id[sl["shot"]]["desc"]["focus"] == "place")
            messages = messages + [
                {"role": "assistant", "content": json.dumps(reply.data)},
                {"role": "user", "content": (
                    f"Kept so far: {len(slots)} clips, {runtime:.0f}s ("
                    + ", ".join(i for i, m in moments.items() if shown_in(m, taken[len(used):])) + ")"
                    + (f"; {dropped} of your clips were dropped (unknown, already used, or too much from one recording)"
                       if dropped else "")
                    + f". The chapter could use {secs:.0f}s, so add up to {max(1, round(need / 7))} more clips "
                    f"({need:.0f}s) not used yet, but only moments worth watching that differ from "
                    f"what is kept; if there are none, reply with an empty slots list"
                    + (f", including about {place_secs - place_now:.0f}s of place-focused shots"
                       if place_secs - place_now > 3 else "")
                    + ". Reply with only the new slots.")},
            ]
        model_clips = len(slots)
        days = days_of[ci - 1] or None
        per_take = defaultdict(float, take_s)
        for sl in slots:
            per_take[by_id[sl["shot"]]["take"]] += sl["out"] - sl["in"]
        # with no length to reach, code only steps in when the model left a chapter nearly empty
        filled = top_up(slots, by_id, taken, secs * (0.4 if spec.auto_length else 1), place_secs * (0.4 if spec.auto_length else 1), days, per_take,
                        everything) if (slots or days) else slots
        if spec.auto_length:  # a day's scenes are judged once its last chapter is chosen
            ending = set(days_of[ci - 1] or ()) - {d for later in days_of[ci:] for d in later or ()}
            filled = missed_scenes(filled, by_id, taken, ending, per_take, everything)
        code_clips = len(filled) - model_clips
        filled, _ = merge_close(filled, by_id, used)
        runtime = sum(sl["out"] - sl["in"] for sl in filled)
        logs.info("  chapter %d/%d: %d clips, %.0fs of %.0fs target (%d chosen by the model in %d calls, "
                  "%d added by code, before merging)", ci, len(chapters), len(filled), runtime, secs,
                  model_clips, calls_here, code_clips)
        for sl in filled:
            take_s[by_id[sl["shot"]]["take"]] += sl["out"] - sl["in"]
            used.append(span_of(sl, by_id))
        for c in coverage:  # named by moment, or by a shot it shows
            m = moments.get(c["shot"]) or by_id.get(c["shot"])
            sl = next((sl for sl in filled if m and shown_in(m, [span_of(sl, by_id)])), None)
            if sl and 1 <= c["item"] <= len(spec.must_include):
                items_done.setdefault(c["item"], sl["shot"])
        out_chapters.append({"name": ch["name"], "slots": filled})

    # A smaller model often picks a must-include and forgets to say so, so ask once about those left over.
    missing = [(i, m) for i, m in enumerate(spec.must_include, 1) if i not in items_done]
    in_film = {sl["shot"]: "; ".join(r["desc"]["summary"] for r in catalog if overlaps(
        (r["take"], r["start"], r["end"]), span_of(sl, by_id))) for ch in out_chapters for sl in ch["slots"]}
    if missing and in_film:
        try:
            reply = ask([{"role": "system", "content": "You check a finished film against a list of moments its maker asked for. "
                          "Go only by what each clip's description says."},
                         {"role": "user", "content": "The clips in the film:\n" + "\n".join(f"{k}: {v}" for k, v in in_film.items())
                          + "\n\nFor each of these items, give the id of the clip that clearly shows it, or null if none does:\n"
                          + "\n".join(f"{i}. {m.split(" (shots")[0]}" for i, m in missing)}], FOUND_SCHEMA, "found", 1000)
            for f in reply.data["found"]:
                if f["clip"] in in_film and f["item"] in dict(missing):
                    items_done.setdefault(f["item"], f["clip"])
        except ModelError as e:
            logs.warn("  the check for must-include items failed (%s)", type(e).__name__)

    plan = {"title": title, "chapters": out_chapters,
            "must_include_coverage": [{"item": i, "shot": sh} for i, sh in sorted(items_done.items())]}
    return plan, validate(plan, by_id, spec), calls


def plan_baseline(spec: Spec, catalog: list[dict]) -> dict:
    """No model: best brief_fit shots, best spans, in shooting order, one chapter per day."""
    target = (spec.min_minutes + spec.max_minutes) / 2 * 60
    place_target = max(spec.places_share_min, min(spec.places_share_max, 0.4)) * target

    by_id = {r["id"]: r for r in catalog}
    pool = [m for m in mo.build(catalog) if m["duration"] >= mo.GOOD_CLIP_S - TIME_EPS]
    ranked = sorted(pool, key=lambda r: (-r["desc"]["brief_fit"], -r["stats"]["sharpness"], r["id"]))
    chosen, total, place_total = [], 0.0, 0.0
    for want_place in (True, False):
        for r in ranked:
            if r in chosen or total >= target:
                continue
            is_place = r["desc"]["focus"] == "place"
            if want_place and (not is_place or place_total >= place_target):
                continue
            chosen.append(r)
            total += r["duration"]
            place_total += r["duration"] if is_place else 0
    chosen.sort(key=lambda r: (r.get("time") or "", r["id"]))
    days: dict[str, list] = defaultdict(list)
    for r in chosen:
        days[(r.get("time") or "unknown")[:10]].append(r)
    chapters = []
    for i, (day, rs) in enumerate(sorted(days.items()), 1):
        slots = []
        for j, r in enumerate(rs):
            role = "opener" if j == 0 else "closer" if j == len(rs) - 1 else (
                "scenery" if r["desc"]["focus"] == "place" else "interaction")
            slots.append(clip_of(r, role, "highest brief fit"))
        chapters.append({"name": f"Day {i}", "slots": merge_close(slots, by_id, [])[0]})
    return {"title": "Baseline cut", "chapters": chapters, "must_include_coverage": []}


def resolve(plan: dict, catalog: dict[str, dict], run_dir: Path) -> dict:
    """Add take times and source-file times to every slot, for render and score. A clip that runs on into the
    next file of a split recording keeps its whole length in the take; its source times cover the first file."""
    takes = {t.id: t for t in load_takes(run_dir)}

    def add(span: dict):
        rec = catalog[span["shot"]]
        take = takes[rec["take"]]
        a, b = rec["start"] + span["in"], rec["start"] + span["out"]
        part = next((p for p in take.parts if a < p.offset + p.duration), take.parts[-1])
        span["take"] = take.id
        span["take_in"], span["take_out"] = round(a, 3), round(b, 3)
        span["source"], span["source_in"] = take.source_at(a)
        span["source_in"] = round(span["source_in"], 3)
        span["source_out"] = round(span["source_in"] + (min(b, part.offset + part.duration) - a), 3)
        span["focus"] = rec["desc"]["focus"]

    for ch in plan["chapters"]:
        for slot in ch["slots"]:
            if slot["shot"] in catalog:
                add(slot)
            for alt in slot["alternates"]:
                if alt["shot"] in catalog:
                    add(alt)
    return plan


def trim_to_length(plan: dict, by_id: dict[str, dict], spec: Spec, held: set[str] = frozenset()) -> int:
    """Drop the weakest clips, whole, while the film runs past its longest allowed length."""
    keep = {c["shot"] for c in plan.get("must_include_coverage", [])} | held
    dropped = 0
    while True:
        slots = [(sl, ch) for ch in plan["chapters"] for sl in ch["slots"]]
        over = sum(sl["out"] - sl["in"] for sl, _ in slots) - spec.max_minutes * 60
        pool = [(sl, ch) for sl, ch in slots if sl["shot"] not in keep and len(ch["slots"]) > 1]
        if over <= 0 or not pool:
            return dropped
        sl, ch = min(pool, key=lambda p: (by_id[p[0]["shot"]]["desc"]["brief_fit"] + lively(by_id[p[0]["shot"]]),
                                          p[0]["out"] - p[0]["in"]))
        ch["slots"].remove(sl)
        dropped += 1


def widen_edges(cfg: Config, plan: dict, by_id: dict[str, dict], spec: Spec, model: LocalModel, held: set[str] = frozenset()) -> None:
    from spike.edges import finish_actions
    s = finish_actions(cfg, plan, by_id, model)
    dropped = trim_to_length(plan, by_id, spec, held)
    logs.info("  edges: looked at %d clips (%d seen before), %d let run longer by %.0fs in all, %d not checked; "
              "%d clips dropped for length", s["looked"], s["cached"], s["widened"], s["seconds"], s["failed"], dropped)


def run_plan(cfg: Config, brief: str, spec: Spec, *, baseline: bool = False, endpoint: str | None = None,
             rounds: int = 4, model: LocalModel | None = None, out_name: str = "plan.json",
             catalog_name: str = "catalog.jsonl") -> dict:
    run_dir = cfg.run_dir
    catalog = load_catalog(run_dir, name=catalog_name)
    sounds = load_audio(run_dir)
    for r in catalog:
        if r["id"] in sounds:
            r["audio"] = sounds[r["id"]]
    if (run_dir / "shots.jsonl").exists():
        link_windows(catalog, {sg.id: sg.shot_index for sg in load_segments(run_dir, include_junk=True)})
    t0 = time.monotonic()
    wishes: dict = {}
    if not baseline:
        ep = cfg.endpoint(endpoint)
        model = model or LocalModel(ep)
        wishes = asked.read_wishes(model, brief, catalog, run_dir)
        catalog = asked.apply(catalog, wishes)
    by_id = {r["id"]: r for r in catalog}
    if baseline:
        plan, used_rounds, model_name = plan_baseline(spec, catalog), 0, "baseline"
        check = validate(plan, by_id, spec)
    else:
        plan, check, used_rounds = plan_with_model(model, asked.brief_with(brief, wishes, catalog), spec, catalog, rounds)
        model_name = ep.model
        held = asked.place_ends(plan, by_id, spec, wishes)
        if spec.auto_length and (gone := asked.keep_about(plan, by_id, wishes, held)):
            logs.info("  %d clips dropped that weren't about what the film is about", gone)
        widen_edges(cfg, plan, by_id, spec, model, held)
        check = validate(plan, by_id, spec)
    plan = resolve(plan, by_id, run_dir)
    plan["meta"] = {
        "model": model_name, "rounds": used_rounds, "seconds": round(time.monotonic() - t0, 1),
        "brief": hashlib.sha1(brief.encode()).hexdigest()[:12], "catalog_shots": len(catalog),
        "runtime_s": round(check.runtime_s, 2), "places_share": round(check.places_share, 3),
        "people_share": round(check.people_share, 3), "problems": check.problems, "problem_kinds": check.kinds,
    }
    write_text(run_dir / out_name, json.dumps(plan, indent=1))
    n_slots = sum(len(c["slots"]) for c in plan["chapters"])
    logs.info("plan (%s, %d model calls): %d chapters, %d slots, %.1f min, places %.0f%% / people %.0f%%, "
              "%d problems %s", model_name, used_rounds, len(plan["chapters"]), n_slots, check.runtime_s / 60, check.places_share * 100,
              check.people_share * 100, len(check.problems), check.kinds or "")
    return plan


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--spec", help="story spec TOML (default: story_spec in local.toml)")
    p.add_argument("--brief", help="brief text file (default: brief_file in local.toml)")
    p.add_argument("--endpoint", help="endpoint name from local.toml")
    p.add_argument("--rounds", type=int, default=4,
                   help="model calls per chapter: a first pass, then batches of more clips (default 4)")
    p.add_argument("--baseline", action="store_true", help="no model: rank by brief_fit (comparison cut)")
    p.add_argument("--catalog", default="catalog.jsonl", help="descriptions to plan from, in the run folder, to compare models")
    p.add_argument("--out", default=None, help="output name in the run folder (default plan.json, "
                                                "plan-baseline.json with --baseline)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    spec_path = Path(a.spec) if a.spec else cfg.story_spec
    spec = Spec.load(spec_path) if spec_path else Spec()
    brief_path = Path(a.brief) if a.brief else cfg.brief_file
    brief = read_text(brief_path) if brief_path else ""
    if not brief and not a.baseline:
        logs.warn("no brief: set brief_file in local.toml or pass --brief")
        return 2
    out = a.out or ("plan-baseline.json" if a.baseline else "plan.json")
    try:
        plan = run_plan(cfg, brief, spec, baseline=a.baseline, endpoint=a.endpoint, rounds=a.rounds, out_name=out, catalog_name=a.catalog)
    except ModelError as e:
        logs.warn("planner failed: %s", e)
        return 1
    return 0 if not plan["meta"]["problems"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
