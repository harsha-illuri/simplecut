"""Stage 5b: propose the story spec from the catalogue, with the opening questions.

    uv run python -m spike.story [--brief FILE] [--endpoint NAME] [--answers FILE] [--out FILE]

The story spec keeps the planner from cutting aimlessly: chapters, must-have
moments, the people-versus-places balance, runtime, tone and shape. Today it is
written by hand; this stage drafts it from what the analysis found.

1. The model reads the brief and a digest of the catalogue (each day's notable
   shots) and proposes chapters in trip order, each with its shooting days;
   must-have moments it actually found, each tied to catalogue shots; and a
   tone and shape.
2. Code checks the proposal against the catalogue: unknown days and shots are
   dropped, every day with footage lands in a chapter, and the places share
   is capped at what the footage can supply.
3. Code turns it into a fixed set of opening questions, each with options and a
   default: balance, chapters to keep, must-haves to keep, shape, tone,
   length. The app will show these; answers apply to the spec mechanically.

Writes story-proposal.json (the proposal and questions) and the spec as TOML in
the run folder: with the defaults, or with --answers (a JSON file of
{question id: choice}). Console output: counts only.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from spike.files import read_text, write_text
from spike import logs
from spike.audio import load_audio
from spike.config import Config, load_config
from spike.describe import load_catalog
from spike.llm import LocalModel, ModelError
from spike.shots import load_segments
from spike import wishes as asked
from spike.plan import Spec, link_windows, lively, sound_text, worth_showing

DIGEST_MAX_PER_DAY = 40
DIGEST_MIN_PER_DAY = 6    # always show a day's best few, even when none is "notable"
BIG_DAY_MIN = 3.0         # a day with this many minutes of footage gets its own chapter
# a brief that names a length
LENGTH = re.compile(r"\b(min(s|ut\w*)?|secs?|seconds|sekunden?|hours?|stunden?)\b|\d\s*-?\s*(m|s|sec|second)\b", re.I)
MOST_MIN = 30.0  # a film left to find its own length stops here
TINY_DAY_MIN = 1.0        # a day with less footage folds into the nearest chapter

PROPOSAL_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "chapters", "must_haves", "tone", "shape", "minutes"],
    "properties": {
        "title": {"type": "string", "maxLength": 120},
        "chapters": {
            "type": "array", "minItems": 1,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["name", "days", "hint"],
                "properties": {
                    "name": {"type": "string", "maxLength": 60},
                    "days": {"type": "array", "items": {"type": "string", "maxLength": 10}},
                    "hint": {"type": "string", "maxLength": 300},
                },
            },
        },
        "must_haves": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["moment", "shots"],
                "properties": {
                    "moment": {"type": "string", "maxLength": 120},
                    "shots": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
                },
            },
        },
        "tone": {"type": "string", "maxLength": 80},
        "shape": {"type": "string", "maxLength": 160},
        "minutes": {
            "type": "object", "additionalProperties": False, "required": ["min", "max"],
            "properties": {"min": {"type": "number", "minimum": 0}, "max": {"type": "number", "minimum": 0}},
        },
    },
}

SYSTEM_PROMPT = """You help plan a film from someone's own videos. You never see
the footage; you read a digest of described shots, grouped by shooting day.

The brief says what its maker wants this film to be. It matters more than anything
else here: choose the chapters' focus, the must-haves and the tone by it, and leave
out what it leaves out.

Propose the film's story spec:
- chapters: in the order things happened. One per day. A day with more than
  3 minutes of footage always gets its own chapter (or two, if it holds two
  big events); only days with little footage are merged with a neighbour.
  Give each its shooting days (YYYY-MM-DD, from the digest) and a short hint
  naming what happens in it. Never name a chapter after something the brief
  leaves out. Every day with footage belongs to a chapter.
- must_haves: 5 to 8 moments the people in it would hate to lose, found in the
  digest (a first, a meeting, a celebration, a ride, a striking sight). Look
  for one on every day with a lot of footage, not only the biggest day. Name
  the moment plainly and list the shot ids that show it.
- tone and shape: from the brief; shape usually means chronological, day by
  day.
- minutes: the runtime range the brief asks for, or 0 and 0 if it doesn't name one.

Reply with one JSON object only."""

BALANCE = {"mostly people": 0.10, "an even mix": 0.30, "mostly places and sights": 0.50}
AUTO = [0, 0]  # the answer to "how long": as long as it needs
LONG = "How long should it be?"
SPLIT = "How should the film split between people and places?"
SHAPES = ["chronological, day by day in the order things happened",
          "by theme (beaches, food, celebrations) rather than by day"]
TONES = ["upbeat, warm", "sentimental", "calm"]


# --- digest --------------------------------------------------------------------

def notable(r: dict) -> bool:
    d = r["desc"]
    return d["brief_fit"] >= 4 or d["focus"] == "place" or lively(r)


def digest(catalog: list[dict]) -> str:
    """Per day: minutes of footage, its common settings, and its notable shots (one line each)."""
    days: dict[str, list[dict]] = defaultdict(list)
    for r in catalog:
        days[(r.get("time") or "unknown")[:10]].append(r)
    out = []
    for day in sorted(days):
        rs = sorted(days[day], key=lambda r: (r.get("time") or "", r["start"]))
        mins = sum(r["duration"] for r in rs) / 60
        settings = Counter(r["desc"]["setting"].split(",")[0][:30] for r in rs).most_common(4)
        out.append(f"== {day}: {len(rs)} shots, {mins:.1f} min; settings: "
                   + "; ".join(f"{s} ({n})" for s, n in settings))
        best = sorted(rs, key=lambda r: (-r["desc"]["brief_fit"], -r["duration"]))
        keep = {r["id"] for r in best[:DIGEST_MIN_PER_DAY]} | {r["id"] for r in rs if notable(r)}
        if len(keep) > DIGEST_MAX_PER_DAY:  # keep the best, in shooting order
            keep = {r["id"] for r in [r for r in best if r["id"] in keep][:DIGEST_MAX_PER_DAY]}
        picks = [r for r in rs if r["id"] in keep]
        for r in picks:
            d = r["desc"]
            out.append(f"{r['id']} | {(r.get('time') or '')[11:16]} | {d['focus']}/{d['moment_type']} | "
                       f"fit {d['brief_fit']} | {d['summary'][:140]}" + (f" | sound: {sound_text(r)}"
                                                                         if r.get("audio") else ""))
    return "\n".join(out)


# --- checking ------------------------------------------------------------------

def place_share_ceiling(catalog: list[dict], minutes: float) -> float:
    """The largest places share the footage can supply: usable place footage over the target runtime,
    halved, because clips use only part of each shot."""
    place_s = sum(r["duration"] for r in catalog if r["desc"]["focus"] == "place" and r["desc"]["usable"])
    return round(min(0.6, 0.5 * place_s / (minutes * 60)), 2) if minutes else 0.0


def day_minutes(catalog: list[dict]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for r in catalog:
        out[(r.get("time") or "unknown")[:10]] += r["duration"] / 60
    return dict(out)


def problems(p: dict, catalog: list[dict]) -> list[str]:
    """What the model should fix in its proposal: big days merged together, big days left out."""
    mins = day_minutes(catalog)
    out = []
    for c in p["chapters"]:
        big = [d for d in c["days"] if mins.get(d, 0) >= BIG_DAY_MIN]
        if len(big) > 1:
            out.append(f"Chapter {c['name']!r} merges {', '.join(f'{d} ({mins[d]:.1f} min)' for d in big)}; "
                       "each of these days has enough footage for its own chapter.")
    covered = {d for c in p["chapters"] for d in c["days"]}
    for d, m in sorted(mins.items()):
        if d not in covered and m >= TINY_DAY_MIN:
            out.append(f"Day {d} ({m:.1f} min of footage) is in no chapter.")
    return out


def check_proposal(p: dict, catalog: list[dict]) -> tuple[dict, list[str]]:
    """Drop what the catalogue doesn't support; make sure every day with footage has a chapter.
    A day left out with little footage joins the nearest chapter in time; a bigger one gets its own."""
    notes = []
    by_id = {r["id"]: r for r in catalog}
    mins = day_minutes(catalog)
    days = sorted(mins)
    seen: set[str] = set()
    chapters: list[dict] = []
    shared: list[str] = []
    for c in p["chapters"]:
        good = [d for d in c["days"] if d in days and d not in seen]
        home = next((x for x in chapters if set(c["days"]) & set(x["days"])), None)
        if home and not good:  # a day is one chapter: what happens in it stays in the hint
            home["hint"] = "; ".join(h for h in (home["hint"], c["hint"]) if h)[:300]
            if home["name"] not in shared:
                shared.append(home["name"])
            notes.append(f"“{c['name']}” is on the same day as “{home['name']}”, so they are one chapter.")
            continue
        if len(good) < len(c["days"]):
            notes.append(f"“{c['name']}” now covers only days with footage that no other chapter uses.")
        if not good:
            notes.append(f"“{c['name']}” was left out: none of its days have footage of their own.")
            continue
        seen.update(good)
        chapters.append({**c, "days": sorted(good)})
    for d in days:
        if d in seen:
            continue
        if mins[d] < TINY_DAY_MIN and chapters:
            near = min(chapters, key=lambda c: min(abs(_ordinal(d) - _ordinal(x)) for x in c["days"]))
            near["days"] = sorted(near["days"] + [d])
            notes.append(f"{_day_name(d)} had only {mins[d]:.1f} min of footage and no chapter, so it joined “{near['name']}”.")
        else:
            notes.append(f"{_day_name(d)} had no chapter, so it got one of its own.")
            chapters.append({"name": _day_name(d), "days": [d], "hint": ""})
    if len(chapters) == 1 and shared and p["title"].strip():  # the first scene's name doesn't fit the whole day
        notes = [n.replace(f"“{chapters[0]['name']}”", f"“{p['title'].strip()[:60]}”") for n in notes]
        chapters[0]["name"] = p["title"].strip()[:60]
    chapters.sort(key=lambda c: c["days"][0])  # trip order
    must = []
    for m in p["must_haves"]:
        shots = [s for s in m["shots"] if s in by_id]
        if not shots:
            notes.append(f"“{m['moment']}” was left out of the must-haves: it isn't in the footage.")
            continue
        must.append({"moment": m["moment"], "shots": shots})
    lo, hi = sorted((max(1.0, p["minutes"]["min"]), max(1.0, p["minutes"]["max"])))
    if not p["minutes"]["max"]:
        lo = hi = 0
    return {**p, "chapters": chapters, "must_haves": must, "minutes": {"min": lo, "max": hi}}, notes


def _chapter_option(c: dict) -> str:
    """'Beach (March 2–3)', or just 'March 3' when the chapter is named after its one day."""
    days = [_day_name(d) for d in c["days"]]
    if days == [c["name"]]:
        return c["name"]
    span = days[0] if len(days) == 1 else f"{days[0]}–{days[-1]}"
    return f"{c['name']} ({span})"


def _day_name(d: str) -> str:
    """'2026-03-03' -> 'March 3'."""
    from datetime import date
    x = date.fromisoformat(d)
    return f"{x:%B} {x.day}"


def _ordinal(day: str) -> int:
    try:
        return date.fromisoformat(day).toordinal()
    except ValueError:
        return 10**7  # "unknown" sorts last


# --- questions and answers -------------------------------------------------------

def questions(p: dict, ceiling: float, prefer_balance: str | None = None) -> list[dict]:
    """The opening questions, built by code from the proposal. Each has options and a default.
    prefer_balance (Settings > New films) is the default when the footage can carry it."""
    balance = list(BALANCE)
    default_balance = "mostly people" if ceiling < 0.2 else "an even mix"
    if prefer_balance in BALANCE and BALANCE[prefer_balance] <= max(ceiling, BALANCE["mostly people"]):
        default_balance = prefer_balance
    qs = [
        {"id": "balance", "kind": "one",
         "question": SPLIT,
         "options": balance, "default": default_balance,
         "note": f"the footage supports up to about {ceiling:.0%} places"},
        {"id": "chapters", "kind": "many", "question": "Which chapters should the film have?",
         "options": [_chapter_option(c) for c in p["chapters"]],
         "default": list(range(len(p["chapters"])))},
        {"id": "must_haves", "kind": "many", "question": "Which moments must be in it?",
         "options": [m["moment"] for m in p["must_haves"]], "default": list(range(len(p["must_haves"])))},
        {"id": "shape", "kind": "one", "question": "How should the story run?",
         "options": SHAPES, "default": SHAPES[0]},
        {"id": "tone", "kind": "one", "question": "What tone?",
         "options": TONES + ([p["tone"]] if p["tone"] and p["tone"] not in TONES else []),
         "default": p["tone"] if p["tone"] else TONES[0]},
        {"id": "minutes", "kind": "range", "question": LONG,
         "default": [p["minutes"]["min"], p["minutes"]["max"]]},
    ]
    return qs


def load_proposal(path: Path) -> dict:
    """story-proposal.json. Stories from before Dec 25, 2026 say "family" where the balance now says "people"."""
    data = json.loads(read_text(path))
    new = lambda v: "mostly people" if v == "mostly family" else v
    for q in data["questions"]:
        if q["id"] == "minutes":
            q["question"] = LONG
        if q["id"] == "balance":
            q |= {"question": SPLIT, "default": new(q["default"]), "options": [new(o) for o in q["options"]]}
    if "balance" in data.get("answers", {}):
        data["answers"]["balance"] = new(data["answers"]["balance"])
    return data


def apply_answers(p: dict, qs: list[dict], answers: dict, ceiling: float) -> Spec:
    """Turn the proposal plus answers (defaults where unanswered) into a story spec."""
    pick = {q["id"]: answers.get(q["id"], q["default"]) for q in qs}
    keep_ch = [i for i in pick["chapters"] if 0 <= i < len(p["chapters"])] or list(range(len(p["chapters"])))
    keep_mh = [i for i in pick["must_haves"] if 0 <= i < len(p["must_haves"])]
    share = BALANCE.get(pick["balance"], 0.3)
    lo_share = round(min(share, ceiling), 2)
    lo_min, hi_min = sorted(float(x) for x in pick["minutes"])
    auto = not hi_min
    if auto:
        lo_min, hi_min = enough(p, sorted(keep_ch))
    chapters = [{"name": p["chapters"][i]["name"], "days": p["chapters"][i]["days"],
                 "hint": p["chapters"][i]["hint"]} for i in sorted(keep_ch)]
    must = []
    for i in keep_mh:
        m = p["must_haves"][i]
        must.append(f"{m['moment']} (shots {', '.join(m['shots'])})")
    return Spec(min_minutes=lo_min, max_minutes=hi_min, places_share_min=lo_share,
                places_share_max=round(min(0.6, max(lo_share + 0.2, share + 0.15)), 2),
                chapters=chapters, must_include=must, tone=pick["tone"], shape=pick["shape"], auto_length=auto)


def worth(run_dir: Path) -> dict[str, float]:
    """Seconds worth showing per shooting day (spike.plan.worth_showing), from the run's catalogue."""
    return {d: round(s, 1) for d, s in worth_showing(heard(run_dir)).items()}


def heard(run_dir: Path) -> list[dict]:
    """The catalogue with each segment's sound and what carries straight on into the next."""
    catalog, sounds = load_catalog(run_dir), load_audio(run_dir)
    for r in catalog:
        if r["id"] in sounds:
            r["audio"] = sounds[r["id"]]
    if (run_dir / "shots.jsonl").exists():
        link_windows(catalog, {s.id: s.shot_index for s in load_segments(run_dir, include_junk=True)})
    return catalog


def enough(p: dict, chapters: list[int]) -> tuple[float, float]:
    """About how many minutes these chapters need for everything worth showing."""
    days = {d for i in chapters for d in p["chapters"][i]["days"]}
    need = sum(s for d, s in p.get("worth", {}).items() if d in days) / 60 or 8.0
    need = min(MOST_MIN, max(0.5, need))
    return round(need * 0.5, 1), round(need * 1.2, 1)


def spec_toml(spec: Spec, title: str) -> str:
    """The spec as TOML (strings JSON-quoted, which TOML accepts); chapter tables last."""
    q = json.dumps
    lines = [f"# Story spec for {title!s}, proposed by spike.story; edit freely.", "",
             f"min_minutes = {spec.min_minutes:g}", f"max_minutes = {spec.max_minutes:g}",
             f"places_share_min = {spec.places_share_min:g}", f"places_share_max = {spec.places_share_max:g}",
             *(["auto_length = true"] if spec.auto_length else []), f"tone = {q(spec.tone)}", f"shape = {q(spec.shape)}",
             "must_include = [" + "".join(f"\n    {q(m)}," for m in spec.must_include) + "\n]",
             f"featured = {q(spec.featured)}", ""]
    for c in spec.chapters:
        lines += ["[[chapters]]", f"name = {q(c['name'])}", f"days = {q(c['days'])}", f"hint = {q(c['hint'])}", ""]
    return "\n".join(lines)


# --- stage ---------------------------------------------------------------------

def run_story(cfg: Config, brief: str, *, endpoint: str | None = None, answers: dict | None = None,
              out_name: str = "story.toml", model: LocalModel | None = None,
              minutes: tuple[float, float] | None = None, prefer_balance: str | None = None) -> tuple[Spec, dict]:
    """A length in `minutes` (the project's) counts before one in the brief. With neither, or (0, 0), the film is as long
    as it needs."""
    run_dir = cfg.run_dir
    catalog = heard(run_dir)
    model = model or LocalModel(cfg.endpoint(endpoint))
    t0 = time.monotonic()
    wishes = asked.read_wishes(model, brief, catalog, run_dir)
    said = asked.notes(wishes, catalog)
    catalog = asked.apply(catalog, wishes)
    text = digest(catalog)
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Brief:\n{asked.brief_with(brief, wishes, catalog)}\n\nDigest:\n{text}\n\nPropose the spec as JSON."}]
    reply = model.chat_json(messages, PROPOSAL_SCHEMA, max_tokens=4000, temperature=0.3, schema_name="story")
    data, repaired = reply.data, 0
    fix = problems(data, catalog)
    if fix:  # one round of feedback; whatever is left, code repairs or reports
        messages += [{"role": "assistant", "content": json.dumps(data)},
                     {"role": "user", "content": "Please fix these and reply with the whole spec again:\n- "
                      + "\n- ".join(fix)}]
        data = model.chat_json(messages, PROPOSAL_SCHEMA, max_tokens=4000, temperature=0.3, schema_name="story").data
        repaired = len(fix)
    if minutes and minutes[1]:
        data["minutes"] = {"min": minutes[0], "max": minutes[1]}
    elif not LENGTH.search(brief):  # models like to name a length nobody asked for
        data["minutes"] = {"min": 0, "max": 0}
    proposal, notes = check_proposal(data, catalog)
    proposal["must_haves"] = asked.first_about(proposal["must_haves"], wishes, catalog)
    notes = said + [f"model fixed on feedback: {repaired} problems"] * bool(repaired) + notes + problems(proposal, catalog)
    proposal["worth"] = {d: round(s, 1) for d, s in worth_showing(catalog).items()}
    lo, hi = (proposal["minutes"]["min"], proposal["minutes"]["max"]) if proposal["minutes"]["max"] else enough(proposal, list(range(len(proposal["chapters"]))))
    ceiling = place_share_ceiling(catalog, (lo + hi) / 2)
    qs = questions(proposal, ceiling, "mostly people" if asked.few_places(catalog, wishes) else prefer_balance)
    spec = apply_answers(proposal, qs, answers or {}, ceiling)
    write_text(run_dir / "story-proposal.json", json.dumps(
        {"proposal": proposal, "questions": qs, "answers": answers or {}, "notes": notes,
         "places_ceiling": ceiling}, indent=1))
    write_text(run_dir / out_name, spec_toml(spec, proposal["title"]))
    logs.content("story proposal: %s; notes: %s", json.dumps(proposal), notes)
    logs.info("story: %d chapters, %d must-haves, %d questions, places share %.0f-%.0f%% (footage allows %.0f%%), "
              "%d fixes to the model's proposal, %.0fs", len(spec.chapters), len(spec.must_include), len(qs),
              spec.places_share_min * 100, spec.places_share_max * 100, ceiling * 100, len(notes),
              time.monotonic() - t0)
    return spec, {"proposal": proposal, "questions": qs, "notes": notes}


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--brief", help="brief text file (default: brief_file in local.toml)")
    p.add_argument("--endpoint", help="endpoint name from local.toml")
    p.add_argument("--answers", help="JSON file of answers: {question id: choice}")
    p.add_argument("--out", default="story.toml", help="spec file name in the run folder (default story.toml)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    brief_path = Path(a.brief) if a.brief else cfg.brief_file
    if not brief_path:
        logs.warn("no brief: set brief_file in local.toml or pass --brief")
        return 2
    answers = json.loads(read_text(Path(a.answers))) if a.answers else None
    try:
        run_story(cfg, read_text(brief_path), endpoint=a.endpoint, answers=answers, out_name=a.out)
    except ModelError as e:
        logs.warn("story failed: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
