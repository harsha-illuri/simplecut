"""Titles to choose from: the local model reads what the film is about and offers a few, each with a picture that suits it.

Small models like to make things up (a name, a year), so a title that says more than the film's own words is sent back. What
it offers is kept in the project's titles.json for the app; nothing descriptive is logged.

With the painter downloaded (engine/painter.py), the model also says what to paint for each title, and run_paint does it. Until
a picture is done, or when it fails, the title has the ready-made one.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path

from engine import openings, painter
from engine.edit import Cut
from engine.titles import chapter as chapter_name
from spike import logs
from spike.config import Config
from spike.files import read_text, write_text
from spike.llm import LocalModel
from spike.plan import Spec

HOW_MANY = 3
LONGEST, NOTE_LONGEST = 32, 36

SYSTEM_PROMPT = """You write titles for home films. Offer three different ones for the film described: short, warm and natural,
2 to 5 words, no emoji, no exclamation marks. One is plain (what it is), one is playful, one is about the feeling. The note
is a smaller line under the title: only a date, a place or a name that is in the description, or empty. It never repeats the
title. Never add a fact, a name, a place or a year that is not in the description. For each, pick the picture that suits
the film best; they may share one."""

CARDS_PROMPT = """You write the title cards that introduce the chapters of one home film. Write one for every chapter
listed, in the same order, with the chapter's number. `title`: 1 to 4 words about what THAT chapter shows, warm and natural, no emoji, no
exclamation marks. When the chapter's own name already says it well, keep that name; one that is only a day, a date or a number
doesn't, so say what happens in it instead. No two cards share a title, and none
is the film's title. `note` is a smaller line under it: only a date or a place that is in the description, or empty. Never add a fact, a
name, a place or a year that is not in the description. For each, pick the picture that suits what the chapter shows; use a different one
for each where you can."""

PAINT_PROMPT = """
Also say how to paint a picture for each title, as `paint`. `things`: one or two sentences for an illustrator, with two to five simple
objects, plants, animals or buildings that stand for what THIS film shows, and where each is: low along the bottom edge, in a bottom
corner, or reaching in from the left or right edge. The middle stays empty for the words. Name their colors. Choose things the
description mentions, not general ones. Never people, faces, hands, writing, logos or names of places. No wide landscapes, seas or skies: only
separate things. `background`: one plain color in words, like "deep forest green". The three pictures must differ in things, color
and style. `letters` and `air` (what drifts through the picture) suit the title; air is mostly "none"."""
CARDS_PAINT = PAINT_PROMPT[:PAINT_PROMPT.index(" The three pictures")] + """ The pictures
belong to one film: colors that go well together, but different things in each. `style` and `letters` are the same for all of them."""
PEOPLE = re.compile(r"\b(people|persons?|m[ae]n|wom[ae]n|child(ren)?|kids?|bab(y|ies)|toddlers?|boys?|girls?|famil(y|ies)|couples?|crowds?|faces?|hands?|"
                    r"figures?|silhouettes?|mothers?|fathers?|mom|dad|brides?|grooms?|friends?|dancers?|players?|swimmers?|surfers?|riders?)\b", re.I)

WHEN = set("""the of on and to day days chapter part one two three four five six seven eight nine ten first second third fourth fifth last
    monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november
    december jan feb mar apr jun jul aug sep sept oct nov dec""".split())


def only_a_day(title: str) -> bool:
    """Whether a title says when it was and nothing else: "Day 3", "May 9", "Saturday"."""
    return all(w in WHEN or re.fullmatch(r"\d+(st|nd|rd|th)?", w) for w in re.findall(r"[^\W_]+", title.lower()))


def paintable(data: dict) -> list[str]:
    """What the painter shouldn't be asked for: it would make up a person."""
    return [f'title {i}: paint only things, plants, animals or buildings, not "{m[0]}"' for i, t in enumerate(data["titles"], 1)
            if (m := PEOPLE.search(t["paint"]["things"]))]


def facts(data: dict, about: str) -> list[str]:
    """What a title claims that the film's words don't say."""
    said, out = about.lower(), []
    for i, t in enumerate(data["titles"], 1):
        words = re.findall(r"[^\W_]*\d[^\W_]*", f"{t['title']} {t['note']}") + re.findall(r"\b[A-Z][^\W\d_]+", t["note"])
        out += [f'title {i}: "{w}" is not in the description' for w in dict.fromkeys(words) if w.lower() not in said]
        if t["note"] and t["note"].lower() in t["title"].lower():
            out.append(f"title {i}: the note repeats the title")
    return out


def plain_note(note: str) -> str:
    """The note when it's what it should be, a date, a place or a name. Models like to write a second title there."""
    small = [w for w in re.findall(r"[^\W_]+", note) if len(w) > 3 and w.islower()]
    return "" if small else note.strip()


def about(plan: dict, project: dict, spec: Spec, chapter: int, index: int, cut: Cut, most: int = 14) -> str:
    """The film, or the chapter the clip begins, in the person's words and the shots'."""
    ch = plan["chapters"][chapter]
    whole = chapter == 0 and index == 0
    chapters = plan["chapters"] if whole else [ch]
    shots = [cut.by_id.get(s["shot"], {}) for c in chapters for s in c["slots"]]
    seen = [r["desc"]["summary"] for r in shots if r.get("desc", {}).get("summary")]
    days = sorted({r["time"][:10] for r in shots if r.get("time")})
    dates = [f"{d:%B} {d.day}, {d.year}" for d in map(date.fromisoformat, days)]
    every = max(1, len(seen) // most)
    lines = [f"The film: {project['title']}. {project.get('brief') or ''}".strip()]
    lines.append("Its chapters: " + ", ".join(chapter_name(c["name"]) for c in chapters) if whole
                 else f"The title is for the chapter that starts here: {chapter_name(ch['name'])}")
    if dates:
        lines.append("Filmed: " + (dates[0] if len(dates) == 1 else f"{dates[0]} to {dates[-1]}"))
    if seen:
        lines.append("Some of what it shows:\n" + "\n".join(f"- {s[:120]}" for s in seen[::every][:most]))
    return "\n".join(lines)


THINGS = {"things": {"type": "string", "minLength": 20, "maxLength": 420}, "background": {"type": "string", "minLength": 3, "maxLength": 40}}
LOOK = {"style": {"type": "string", "enum": list(painter.STYLES)}, "letters": {"type": "string", "enum": list(painter.LETTERS)}}


def _object(**fields) -> dict:
    return {"type": "object", "required": list(fields), "additionalProperties": False, "properties": fields}


def run_suggest(cfg: Config, project_dir: Path, project: dict, spec: Spec, chapter: int, index: int, *, paint: bool = False, model: LocalModel | None = None) -> dict:
    cut = Cut.load(project_dir, spec)
    cut.slot(chapter, index)  # says so when it's gone
    film = about(cut.plan, project, spec, chapter, index, cut)
    pictures = {k: f"{t['name']} ({t['style']})" for k, t in openings.built_in().items()}
    schema = {"type": "object", "required": ["titles"], "additionalProperties": False, "properties": {"titles": {
        "type": "array", "minItems": HOW_MANY, "maxItems": HOW_MANY, "items": {
            "type": "object", "required": ["title", "note", "picture"], "additionalProperties": False, "properties": {
                "title": {"type": "string", "minLength": 2, "maxLength": LONGEST}, "note": {"type": "string", "maxLength": NOTE_LONGEST},
                "picture": {"type": "string", "enum": list(pictures)}}}}}}
    if paint:
        item = schema["properties"]["titles"]["items"]
        item["required"].append("paint")
        item["properties"]["paint"] = _object(**THINGS, **LOOK, air={"type": "string", "enum": ["none", *openings.AIR]})
    messages = [{"role": "system", "content": SYSTEM_PROMPT + (PAINT_PROMPT if paint else "")},
                {"role": "user", "content": f"{film}\n\nPictures: {json.dumps(pictures)}"}]
    model, t0 = model or LocalModel(cfg.endpoint(None)), time.monotonic()
    reply = model.chat_json(messages, schema, check=lambda d: facts(d, film) + (paintable(d) if paint else []), max_tokens=1500 if paint else 600, temperature=0.7, schema_name="titles")
    out = [{"text": t["title"].strip(), "note": plain_note(t["note"]), "theme": t["picture"], **({"paint": t["paint"]} if paint else {})} for t in reply.data["titles"]]
    write_text(project_dir / "titles.json", json.dumps({"chapter": chapter, "index": index, "titles": out, "at": time.time()}, indent=1))
    logs.info("titles: %d offered, %.0fs", len(out), time.monotonic() - t0)
    return {"offered": len(out)}


def look_of(plan: dict) -> dict | None:
    """The style and lettering of the film's opening when that was painted, so its chapters match."""
    t = plan["chapters"][0]["slots"][0].get("title") or {}
    own = openings.themes().get(t.get("theme"), {}) if t.get("place") == "opening" else {}
    letters = next((k for k, face in painter.LETTERS.items() if face == own.get("font")), None)
    return {"style": own["style"], "letters": letters} if own.get("group") == openings.OWN_GROUP and own["style"] in painter.STYLES and letters else None


def run_chapters(cfg: Config, project_dir: Path, project: dict, spec: Spec, *, paint: bool = False, model: LocalModel | None = None) -> list[dict]:
    """Words and a picture for every chapter's card. With `paint`, a ready-made picture stands in until each is painted."""
    cut = Cut.load(project_dir, spec)
    chapters = cut.plan["chapters"]
    mine = [i for i, c in enumerate(chapters) if c["slots"] and (c["slots"][0].get("title") or {}).get("place", "card") in ("corner", "card")]
    if not mine:
        raise ValueError("every chapter has a title of its own already")
    said = {i: about(cut.plan, project, spec, i, 1, cut, most=8) for i in mine}
    pictures = {k: f"{t['name']} ({t['style']})" for k, t in openings.built_in().items()}
    look = look_of(cut.plan) if paint else None
    card = {"chapter": {"type": "integer", "enum": mine}, "title": {"type": "string", "minLength": 2, "maxLength": LONGEST}, "note": {"type": "string", "maxLength": NOTE_LONGEST},
            "picture": {"type": "string", "enum": list(pictures)}, **({"paint": _object(**THINGS)} if paint else {})}
    schema = _object(**(LOOK if paint and not look else {}), cards={"type": "array", "minItems": len(mine), "maxItems": len(mine), "items": _object(**card)})

    asked = 0

    def days(cards: list[dict]) -> list[str]:
        """Small models keep "Day 3" even when told not to. One that still does the third time gets its way: a plain card is better than none."""
        nonlocal asked
        out = [f'chapter {c["chapter"]}: "{c["title"]}" only says when it was; name what the chapter shows' for c in cards
               if only_a_day(c["title"]) and "\n- " in said[c["chapter"]]]
        asked += bool(out)
        return out if asked < 3 else []

    def check(d: dict) -> list[str]:
        cards = d["cards"]
        if [c["chapter"] for c in cards] != mine:
            return [f"write one card for each of these chapters, in this order: {mine}"]
        out = [f"chapter {c['chapter']}: {x.split(': ', 1)[1]}" for c in cards for x in
               facts({"titles": [c]}, said[c["chapter"]]) + (paintable({"titles": [c]}) if paint else [])]
        titles = [c["title"].strip().lower() for c in cards]
        return out + days(cards) + [f'two cards are called "{t}"' for t in dict.fromkeys(titles) if titles.count(t) > 1]
    body = "\n\n".join(f"Chapter {i}\n{said[i].split(chr(10), 1)[1]}" for i in mine)
    messages = [{"role": "system", "content": CARDS_PROMPT + (CARDS_PAINT if paint else "")},
                {"role": "user", "content": f"The film: {project['title']}. {project.get('brief') or ''}\n\n{body}\n\nPictures: {json.dumps(pictures)}"}]
    model, t0 = model or LocalModel(cfg.endpoint(None)), time.monotonic()
    data = model.chat_json(messages, schema, check=check, max_tokens=300 + 350 * len(mine), max_attempts=4, temperature=0.6, schema_name="cards").data
    look = look or {k: data[k] for k in LOOK} if paint else {}
    cards = [{"chapter": c["chapter"], "name": chapters[c["chapter"]]["name"], "text": c["title"].strip(), "note": plain_note(c["note"]), "theme": c["picture"],
              **({"paint": {**c["paint"], **look, "air": "none"}} if paint else {})} for c in data["cards"]]
    write_text(project_dir / "chapters.json", json.dumps({"cards": cards, "at": time.time()}, indent=1))
    logs.info("chapter cards: %d made, %.0fs", len(cards), time.monotonic() - t0)
    return cards


def waiting(project_dir: Path) -> list[tuple[str, int]]:
    """The pictures still to be painted: titles to open the film with first, then its chapters' cards."""
    out = []
    for name, kind in (("titles.json", "titles"), ("chapters.json", "cards")):
        f = project_dir / name
        out += [(kind, i) for i, t in enumerate(json.loads(read_text(f))[kind] if f.exists() else []) if "paint" in t]
    return out


def run_paint(cfg: Config, project_dir: Path, folder: Path) -> dict:
    """Paint the pictures that are waited for, one after another. Each shows as soon as it's done."""
    done, failed, t0 = 0, 0, time.monotonic()
    no_room, cards = None, []
    while left := waiting(project_dir):
        logs.progress("paint", done, done + len(left))
        kind, i = left[0]
        f = project_dir / ("titles.json" if kind == "titles" else "chapters.json")
        offer = json.loads(read_text(f))
        t = offer[kind][i]
        try:
            if no_room:  # it has waited long enough
                raise no_room
            theme = painter.make(cfg.models_dir, folder, t["paint"], t["text"], lambda step="paint": logs.progress(step))
            if kind == "cards":
                t["was"] = t["theme"]
            t["theme"] = theme
        except painter.PaintError as e:
            logs.warn("a title picture failed: %s", e)
            no_room = e if isinstance(e, painter.NoRoom) else None
            failed += 1
        del t["paint"]
        write_text(f, json.dumps(offer, indent=1))
        done += 1
        if kind == "cards" and not any("paint" in c for c in offer["cards"]):
            cards = [c for c in offer["cards"] if c.get("was")]
    if failed and failed == done:
        raise painter.PaintError(f"{no_room or "the pictures couldn't be painted"}. The titles have ready-made ones")
    logs.info("title pictures: %d painted, %d failed, %.0fs", done - failed, failed, time.monotonic() - t0)
    return {"painted": done - failed, "failed": failed, "cards": cards}
