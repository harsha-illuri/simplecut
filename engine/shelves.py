"""The online music browser's shelves: fixed searches, so opening the browser costs no typing.

Every query here is a fixed string. A film's shelves are picked on this Mac by matching the project's brief,
story and events' names against a small vocabulary; only the theme's own fixed words are ever sent to Openverse,
never the brief or a name. Queries use Openverse's search syntax: `|` is OR, quotes make a phrase.
"""

from __future__ import annotations

import re
from datetime import date

MOODS = [
    ("upbeat", "Upbeat", "upbeat | happy | energetic"),
    ("calm", "Calm", "calm | relaxing | peaceful"),
    ("sentimental", "Sentimental", "sentimental | emotional | nostalgic"),
]

# key, title, the words that pick it (whole words, any case), the fixed query sent to Openverse
THEMES = [
    ("beach", "Beach days", r"beach(es)?|ocean|seaside|sea|surf(ing)?|snorkel(l?ing)?|island(s)?|coast|tropical|hawaii",
     "beach | tropical | ukulele"),
    ("road_trip", "Road trip", r"road ?trip(s)?|driving|drive|highway|route 66", '"road trip" | driving | travel'),
    ("snow", "Snow days", r"snow(y)?|ski(ing|s)?|snowboard(ing)?|sled(ding)?", "snow | winter"),
    ("mountains", "Mountains", r"mountain(s)?|hik(e|es|ing)|trail(s)?|alps|rockies|summit|national park(s)?",
     "mountains | adventure"),
    ("camping", "Camping", r"camp(ing|ground|fire)?|tent(s)?|cabin", "campfire | acoustic | folk"),
    ("city", "City lights", r"city|cities|downtown|new york|nyc|paris|london|tokyo", "city | urban"),
    ("birthday", "Birthday", r"birthday(s)?|b-?day", "birthday | celebration | party"),
    ("wedding", "Wedding", r"wedding(s)?|bride|groom|anniversary", "wedding | romantic | love"),
    ("holidays", "Holidays", r"christmas|xmas|holiday(s)?|thanksgiving|hanukkah|new year'?s?",
     "christmas | holiday"),
    ("theme_park", "Theme park", r"theme park(s)?|amusement park(s)?|disney(land| world)?|universal studios|"
     r"roller ?coaster(s)?", "playful | fun | carnival"),
    ("lake", "By the lake", r"lake(s|side)?|canoe(ing)?|kayak(ing)?", "peaceful | water | acoustic"),
    ("desert", "Desert", r"desert(s)?|dunes|sahara|joshua tree", "desert | western"),
    ("safari", "Safari", r"safari|serengeti|kenya|tanzania", "africa | safari"),
    ("cruise", "Cruise", r"cruise(s)?|sailing|sailboat", "sailing | ocean"),
]
_PATTERNS = {key: re.compile(rf"\b({words})\b", re.IGNORECASE) for key, _, words, _ in THEMES}


def season(today: date) -> tuple[str, str]:
    """(title, query) for the time of year, in the northern hemisphere."""
    m, d = today.month, today.day
    if (m == 12 and d >= 20) or (m == 1 and d == 1):
        return "Holidays", "christmas | holiday"
    if m == 12:
        return "Winter and holidays", "winter | holiday"
    if m in (1, 2):
        return "Winter", "winter | snow"
    if m in (3, 4, 5):
        return "Spring", "spring"
    if m in (6, 7, 8):
        return "Summer", "summer"
    return "Autumn", "autumn | fall"


def themes(text: str, limit: int = 2) -> list[tuple[str, str, str]]:
    """The film's themes found in its own text, most mentioned first: [(key, title, query)]. Runs locally."""
    counts = []
    for i, (key, title, _, query) in enumerate(THEMES):
        n = len(_PATTERNS[key].findall(text or ""))
        if n:
            counts.append((-n, i, key, title, query))
    return [(k, t, q) for _, _, k, t, q in sorted(counts)[:limit]]


def all_queries() -> set[str]:
    """Every query a shelf can send (tests check nothing else leaves)."""
    out = {q for _, _, q in MOODS} | {q for *_, q in THEMES}
    out |= {season(date(2026, m, d))[1] for m in range(1, 13) for d in (1, 15, 25)}
    return out
