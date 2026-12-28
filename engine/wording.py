"""Titles to choose from: the local model reads what the film is about and offers a few, each with a picture that suits it.

Small models like to make things up (a name, a year), so a title that says more than the film's own words is sent back. What
it offers is kept in the project's titles.json for the app; nothing descriptive is logged.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path

from engine import openings
from engine.edit import Cut
from engine.titles import chapter as chapter_name
from spike import logs
from spike.config import Config
from spike.files import write_text
from spike.llm import LocalModel
from spike.plan import Spec

HOW_MANY = 3
LONGEST, NOTE_LONGEST = 32, 36

SYSTEM_PROMPT = """You write titles for home films. Offer three different ones for the film described: short, warm and natural,
2 to 5 words, no emoji, no exclamation marks. One is plain (what it is), one is playful, one is about the feeling. The note
is a smaller line under the title: only a date, a place or a name that is in the description, or empty. It never repeats the
title. Never add a fact, a name, a place or a year that is not in the description. For each, pick the picture that suits
the film best; they may share one."""


def facts(data: dict, about: str) -> list[str]:
    """What a title claims that the film's words don't say."""
    said, out = about.lower(), []
    for i, t in enumerate(data["titles"], 1):
        words = re.findall(r"[^\W_]*\d[^\W_]*", f"{t['title']} {t['note']}") + re.findall(r"\b[A-Z][^\W\d_]+", t["note"])
        out += [f'title {i}: "{w}" is not in the description' for w in dict.fromkeys(words) if w.lower() not in said]
        if t["note"] and t["note"].lower() in t["title"].lower():
            out.append(f"title {i}: the note repeats the title")
    return out


def about(plan: dict, project: dict, spec: Spec, chapter: int, index: int, cut: Cut) -> str:
    """The film, or the chapter the clip begins, in the person's words and the shots'."""
    ch = plan["chapters"][chapter]
    whole = chapter == 0 and index == 0
    chapters = plan["chapters"] if whole else [ch]
    shots = [cut.by_id.get(s["shot"], {}) for c in chapters for s in c["slots"]]
    seen = [r["desc"]["summary"] for r in shots if r.get("desc", {}).get("summary")]
    days = sorted({r["time"][:10] for r in shots if r.get("time")})
    dates = [f"{d:%B} {d.day}, {d.year}" for d in map(date.fromisoformat, days)]
    every = max(1, len(seen) // 14)
    lines = [f"The film: {project['title']}. {project.get('brief') or ''}".strip()]
    lines.append("Its chapters: " + ", ".join(chapter_name(c["name"]) for c in chapters) if whole
                 else f"The title is for the chapter that starts here: {chapter_name(ch['name'])}")
    if dates:
        lines.append("Filmed: " + (dates[0] if len(dates) == 1 else f"{dates[0]} to {dates[-1]}"))
    if seen:
        lines.append("Some of what it shows:\n" + "\n".join(f"- {s[:120]}" for s in seen[::every][:14]))
    return "\n".join(lines)


def run_suggest(cfg: Config, project_dir: Path, project: dict, spec: Spec, chapter: int, index: int, *, model: LocalModel | None = None) -> dict:
    cut = Cut.load(project_dir, spec)
    cut.slot(chapter, index)  # says so when it's gone
    film = about(cut.plan, project, spec, chapter, index, cut)
    pictures = {k: f"{t['name']} ({t['style']})" for k, t in openings.themes().items()}
    schema = {"type": "object", "required": ["titles"], "additionalProperties": False, "properties": {"titles": {
        "type": "array", "minItems": HOW_MANY, "maxItems": HOW_MANY, "items": {
            "type": "object", "required": ["title", "note", "picture"], "additionalProperties": False, "properties": {
                "title": {"type": "string", "minLength": 2, "maxLength": LONGEST}, "note": {"type": "string", "maxLength": NOTE_LONGEST},
                "picture": {"type": "string", "enum": list(pictures)}}}}}}
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"{film}\n\nPictures: {json.dumps(pictures)}"}]
    model, t0 = model or LocalModel(cfg.endpoint(None)), time.monotonic()
    reply = model.chat_json(messages, schema, check=lambda d: facts(d, film), max_tokens=600, temperature=0.7, schema_name="titles")
    out = [{"text": t["title"].strip(), "note": t["note"].strip(), "theme": t["picture"]} for t in reply.data["titles"]]
    write_text(project_dir / "titles.json", json.dumps({"chapter": chapter, "index": index, "titles": out, "at": time.time()}, indent=1))
    logs.info("titles: %d offered, %.0fs", len(out), time.monotonic() - t0)
    return {"offered": len(out)}
