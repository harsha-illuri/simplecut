"""What a film's description asks for outright, and the shots it's about.

A small model reads "leave out the surfing, end on the sunset", agrees, and forgets half of it while it plans. So the
description is read once for such wishes, each shot is checked against them, and code keeps to the answer:

- what to leave out is gone before the story and the plan see the footage;
- shots of what the film is about count for more, the others for a little less;
- the film opens and ends on what was asked for, when it was filmed.

Descriptions without such wishes cost one short question. wishes.json in the run folder keeps the answer for the plan.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from spike import logs
from spike import moments as mo
from spike.files import read_text, write_text
from spike.llm import LocalModel, ModelError

VERSION = 1
BATCH = 40  # shots per question: small models lose their place in long lists
KINDS = ("leave_out", "about", "open_on", "end_on")

_WISH = {"type": "array", "maxItems": 6, "items": {
    "type": "object", "additionalProperties": False, "required": ["quote", "what"],
    "properties": {"quote": {"type": "string", "maxLength": 200}, "what": {"type": "string", "maxLength": 80}}}}
WISHES_SCHEMA: dict = {"type": "object", "additionalProperties": False, "required": list(KINDS), "properties": {k: _WISH for k in KINDS}}

READ_PROMPT = """You read what someone wrote about the film they want from their own videos, and list only what they
ask for outright. Most descriptions ask for few of these, so most lists are empty.

- leave_out: things that must not be in the film ("leave out the surfing", "no food shots", "skip the drive").
- about: what the film should be mostly or all about, when they say so ("all about the dogs", "mostly the kids").
  Only with words that put it above everything else, such as all, only, mostly or just. "A trip with friends and the
  dog", "our week in Rome" and "don't forget the cake" say what was there, not what the film is about: leave this empty.
- open_on: what the film should begin with, when they say so.
- end_on: what the film should end with, when they say so ("ending on the sunset").

For each, "quote" is their exact words, copied, and "what" is the thing itself in a few plain words ("surfing").
Never add anything they didn't write. Reply with one JSON object only."""

MATCH_PROMPT = """You check shots from someone's videos against a few questions. Go only by what each shot's description
says. For each question, list the ids of the shots that clearly match, and no others. An empty list is a fine answer.
Reply with one JSON object only."""

ASKS = {
    "leave_out": "Which shots show any of this, or people busy with it: {}? (These will be left out of the film.)",
    "about": "In which shots can {} be seen or heard?",
    "open_on": "Which shots show {}?",
    "end_on": "Which shots show {}?",
}


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))


def _line(r: dict) -> str:
    d = r["desc"]
    who = ", ".join([*(r.get("names") or []), *(p["who"] for p in d["people"])])
    return " | ".join(x for x in (r["id"], (r.get("time") or "")[11:16], d["summary"].replace("\n", " "), d["setting"], d["place"] or "", who) if x)


def _key(brief: str, catalog: list[dict], model: str) -> str:
    return hashlib.sha1(json.dumps([VERSION, brief.strip(), model, [_line(r) for r in catalog]]).encode()).hexdigest()


def read_wishes(model: LocalModel, brief: str, catalog: list[dict], run_dir: Path | None = None) -> dict:
    """{kind: {"what": [...], "shots": [ids]}} for each kind of wish in the brief. Nothing at all if the AI can't say."""
    key, saved = _key(brief, catalog, model.endpoint.model), run_dir / "wishes.json" if run_dir else None
    if saved and saved.exists():
        old = json.loads(read_text(saved))
        if old.get("key") == key:
            return old["wishes"]
    said = _plain(brief)
    try:
        asked = model.chat_json([{"role": "system", "content": READ_PROMPT}, {"role": "user", "content": f"The description:\n{brief.strip()}"}],
                                WISHES_SCHEMA, max_tokens=800, temperature=0.0, schema_name="wishes").data
        # a wish counts only when its words really are in the description
        wishes = {k: {"what": [w["what"] for w in asked[k] if _plain(w["quote"]) and _plain(w["quote"]) in said], "shots": []} for k in KINDS}
        wishes = {k: w for k, w in wishes.items() if w["what"]}
        for at in range(0, len(catalog) if wishes else 0, BATCH):
            rows = catalog[at:at + BATCH]
            ids = {"type": "array", "items": {"type": "string", "enum": [r["id"] for r in rows]}, "maxItems": len(rows)}
            schema = {"type": "object", "additionalProperties": False, "required": list(wishes), "properties": {k: ids for k in wishes}}
            text = ("Shots (id | time | what happens | setting | place | who):\n" + "\n".join(map(_line, rows)) + "\n\nQuestions:\n"
                    + "\n".join(f"{k}: " + ASKS[k].format(" or ".join(w["what"])) for k, w in wishes.items()))
            found = model.chat_json([{"role": "system", "content": MATCH_PROMPT}, {"role": "user", "content": text}],
                                    schema, max_tokens=3000, temperature=0.0, schema_name="matches").data
            for k, w in wishes.items():
                w["shots"] += [i for i in dict.fromkeys(found[k]) if i not in w["shots"]]
    except ModelError as e:
        logs.warn("  the description's wishes couldn't be read (%s)", type(e).__name__)
        return {}
    logs.info("wishes: %s", ", ".join(f"{k} {len(w['shots'])} of {len(catalog)} shots" for k, w in wishes.items()) or "none")
    logs.content("wishes: %s", json.dumps(wishes))
    if saved:
        write_text(saved, json.dumps({"key": key, "wishes": wishes}, indent=1))
    return wishes


def apply(catalog: list[dict], wishes: dict) -> list[dict]:
    """The footage as the description wants it: without what it leaves out, and with what it's about first."""
    out = set(wishes.get("leave_out", {}).get("shots", []))
    kept = [r for r in catalog if r["id"] not in out] or catalog  # a film of nothing helps nobody
    ids = {r["id"] for r in kept}
    for r in kept:
        if r.get("next") not in ids:
            r.pop("next", None)
    about = set(wishes.get("about", {}).get("shots", []))
    if about & ids:
        for r in kept:
            fit = r["desc"]["brief_fit"] + (1 if r["id"] in about else -1)
            r["desc"] = {**r["desc"], "brief_fit": max(1, min(5, fit))}
    return kept


def notes(wishes: dict, catalog: list[dict]) -> list[str]:
    """What to tell the person about it, in the story."""
    out, by = [], {r["id"] for r in catalog}
    if w := wishes.get("leave_out"):
        n = len(by & set(w["shots"]))
        out.append(f"{n} {'moment was' if n == 1 else 'moments were'} left out because you asked for no {' or '.join(w['what'])}." if n
                   else f"You asked to leave out {' and '.join(w['what'])}, but none was found in the footage.")
    for k, words in (("open_on", "open"), ("end_on", "end")):
        if (w := wishes.get(k)) and not by & set(w["shots"]):
            out.append(f"You asked to {words} on {' and '.join(w['what'])}, but none was found in the footage.")
    return out


def brief_with(brief: str, wishes: dict, catalog: list[dict]) -> str:
    """The description, and what it comes to in this footage, for the models that plan."""
    ids, lines = {r["id"] for r in catalog}, []
    if (w := wishes.get("about")) and (here := [i for i in w["shots"] if i in ids]):
        lines.append(f"The film is about {' and '.join(w['what'])}. These shots show it: {', '.join(here)}. Choose them first, and take the "
                     "must-haves from them. The other shots only set the scene: use a few at most.")
    if w := wishes.get("leave_out"):
        lines.append(f"Every shot of {' and '.join(w['what'])} is already taken out. Don't mention it in names or hints.")
    for k, words in (("open_on", "opens"), ("end_on", "ends")):
        if (w := wishes.get(k)) and ids & set(w["shots"]):
            lines.append(f"The film {words} on {' and '.join(w['what'])}: {', '.join(i for i in w['shots'] if i in ids)}.")
    return "\n".join([brief.strip(), *([""] if lines else []), *lines])


def first_about(must: list[dict], wishes: dict, catalog: list[dict]) -> list[dict]:
    """Must-haves for a film about something: those that show it, and no more others than that."""
    about = set(wishes.get("about", {}).get("shots", [])) & {r["id"] for r in catalog}
    ends = {s for k in ("open_on", "end_on") for s in wishes.get(k, {}).get("shots", [])}
    its = [m for m in must if (about | ends) & set(m["shots"])]
    if not about or not its:
        return must
    others = [m for m in must if m not in its][:len(its) // 2]
    return [m for m in must if m in its or m in others]


def few_places(catalog: list[dict], wishes: dict) -> bool:
    """Whether the film is about something that isn't scenery, so scenery shouldn't be asked for."""
    about = [r for r in catalog if r["id"] in set(wishes.get("about", {}).get("shots", []))]
    return bool(about) and sum(r["desc"]["focus"] == "place" for r in about) < 0.3 * len(about)


def keep_about(plan: dict, by_id: dict[str, dict], wishes: dict, held: set[str]) -> int:
    """In a film as long as it needs, what it's about fills at least half of it: the weakest other clips go. Returns how many."""
    from spike.plan import film_seconds
    about = set(wishes.get("about", {}).get("shots", [])) & set(by_id)
    keep, gone = {c["shot"] for c in plan.get("must_include_coverage", [])} | held, 0
    while about:
        slots = [(ch, sl, _shows(sl, by_id, about)) for ch in plan["chapters"] for sl in ch["slots"]]
        its, rest = (sum(film_seconds(sl) for _, sl, x in slots if x == want) for want in (True, False))
        pool = [(ch, sl) for ch, sl, x in slots if not x and sl["shot"] not in keep and len(ch["slots"]) > 1]
        if not its or rest <= its or not pool:
            break
        ch, sl = min(pool, key=lambda p: (by_id[p[1]["shot"]]["desc"]["brief_fit"], -film_seconds(p[1])))
        ch["slots"].remove(sl)
        gone += 1
    return gone


def _shows(slot: dict, by_id: dict[str, dict], shots: set[str]) -> bool:
    from spike.plan import covered
    return bool(shots & set(covered(slot["shot"], slot["in"], slot["out"], by_id)))


def place_ends(plan: dict, by_id: dict[str, dict], spec, wishes: dict) -> set[str]:
    """Open and end the film on what was asked for. A clip already in the film moves there; otherwise the best one joins.
    Returns the shots of both clips, which must not be dropped again."""
    from spike.plan import clip_of, overlaps, span_of
    held: set[str] = set()
    for kind, last in (("open_on", False), ("end_on", True)):
        shots = set(wishes.get(kind, {}).get("shots", [])) & set(by_id)
        chapters = plan["chapters"]
        full = [c for c in chapters if c["slots"]]
        if not shots or not full:
            continue
        edge = full[-1 if last else 0]
        now = edge["slots"][-1 if last else 0]
        if not _shows(now, by_id, shots):
            rank = lambda sl: (by_id[sl["shot"]]["desc"]["brief_fit"], (by_id[sl["shot"]].get("time") or "") if last else "")
            inside = [(c, sl) for c in chapters for sl in c["slots"] if sl["shot"] not in held and _shows(sl, by_id, shots)]
            spare = [(c, sl) for c, sl in inside if len(c["slots"]) > 1]
            spans = [span_of(sl, by_id) for c in chapters for sl in c["slots"]]
            fresh = [clip_of(m, "closer" if last else "opener", "the description asks for it") for m in mo.build(list(by_id.values()))
                     if shots & set(m["windows"]) and not any(overlaps((m["take"], m["start"], m["end"]), s) for s in spans)]
            if spare:
                home, now = max(spare, key=lambda p: rank(p[1]))
                home["slots"].remove(now)
                edge["slots"].insert(len(edge["slots"]) if last else 0, now)
            elif fresh:
                now = max(fresh, key=rank)
                edge["slots"].insert(len(edge["slots"]) if last else 0, now)
            elif inside:  # a chapter of just this clip goes there whole
                home, now = max(inside, key=lambda p: rank(p[1]))
                names = [c["name"].strip().lower() for c in spec.chapters]
                chapters.remove(home)
                chapters.insert(len(chapters) if last else 0, home)
                if home["name"].strip().lower() in names:
                    spec.chapters = list(spec.chapters)
                    moved = spec.chapters.pop(names.index(home["name"].strip().lower()))
                    spec.chapters.insert(len(spec.chapters) if last else 0, moved)
            else:
                continue
        now["role"] = "closer" if last else "opener"
        held.add(now["shot"])
    return held
