"""Music to look for: the AI reads what the film is about and picks the words to search Openverse with.

It chooses from WORDS and nothing else, so what goes to openverse.org is still only fixed words: never the brief, a name, a
place or anything it read. The film's own text goes to the AI machine the person chose, as for a story or a title. The words
are kept in the project's songs.json; the songs themselves are searched for when the app asks (Music.suggested_songs).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from spike import logs
from spike.config import Config
from spike.files import write_text
from spike.llm import LocalModel

WORDS = {
    "feeling": ("happy", "joyful", "playful", "upbeat", "energetic", "hopeful", "inspiring", "romantic", "tender", "warm", "dreamy", "peaceful",
                "calm", "relaxing", "nostalgic", "sentimental", "emotional", "bittersweet", "epic", "adventure", "celebration", "party",
                "love", "funny", "magical", "gentle", "bright", "carefree"),
    "sound": ("acoustic", "guitar", "ukulele", "piano", "strings", "violin", "orchestra", "whistling", "claps", "drums", "brass",
              "accordion", "flute", "harp", "bells", "synth", "banjo", "sitar", "tabla", "marimba", "steelpan"),
    "style": ("folk", "indie", "pop", "rock", "jazz", "swing", "funk", "soul", "lofi", "ambient", "electronic", "house", "cinematic",
              "classical", "waltz", "country", "bluegrass", "latin", "salsa", "bossa nova", "reggae", "surf", "blues", "bollywood",
              "celtic", "world", "african", "lullaby"),
    "occasion": ("christmas", "birthday", "wedding", "summer", "winter", "spring", "autumn", "snow", "beach", "tropical", "ocean", "travel",
                 "road trip", "mountains", "campfire", "city", "carnival", "children", "graduation", "sports", "fireworks", "desert"),
}
ALL = tuple(w for ws in WORDS.values() for w in ws)
HOW_MANY = 3

SYSTEM_PROMPT = """You pick music for home films. You get what a film is about and a list of search words for a music library.
Think about what the film feels like to the people in it, then write three different searches, best first. Each is two or
three words from the list that describe one kind of song that would suit the whole film: a feeling with a sound or a style, or
the occasion with a feeling. Don't just name what the film shows. Use only words from the list."""


def query(words: list[str]) -> str:
    """Words for Openverse's search of tags, which finds songs with any of them and puts those with most first."""
    return " ".join(f'"{w}"' if " " in w else w for w in words)


def check(data: dict) -> list[str]:
    seen, out = set(), []
    for i, s in enumerate(data["searches"], 1):
        key = frozenset(s)
        if len(key) < len(s):
            out.append(f"search {i} has a word twice")
        if key in seen:
            out.append(f"search {i} is the same as another one")
        seen.add(key)
    return out


def run_words(cfg: Config, project_dir: Path, film: str, tone: str, *, model: LocalModel | None = None) -> dict:
    schema = {"type": "object", "required": ["searches"], "additionalProperties": False, "properties": {"searches": {
        "type": "array", "minItems": HOW_MANY, "maxItems": HOW_MANY, "items": {
            "type": "array", "minItems": 2, "maxItems": 3, "items": {"type": "string", "enum": list(ALL)}}}}}
    listed = "\n".join(f"{k}: {', '.join(ws)}" for k, ws in WORDS.items())
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"The film:\n{film.strip()[:6000]}\n" + (f"Its tone: {tone}\n" if tone else "") + f"\nThe words:\n{listed}"}]
    model, t0 = model or LocalModel(cfg.endpoint(None)), time.monotonic()
    data = model.chat_json(messages, schema, check=check, max_tokens=300, temperature=0.5, schema_name="searches").data
    searches = [[w for w in s if w in ALL] for s in data["searches"]]  # whatever the machine sends back, only these words go out
    write_text(project_dir / "songs.json", json.dumps({"searches": [s for s in searches if s], "at": time.time()}))
    logs.info("music words: %d searches, %.0fs", len(searches), time.monotonic() - t0)
    return {"searches": len(searches)}
