"""Moments: what a clip should be, instead of a slice of an 8-second window.

Long shots are described in windows of about 8 s, cut blind to what happens in them. Here the windows of one
continuous shot are laid end to end and split where nothing is going on: a conversation, a laugh or a song is one
moment, from before its first word to after its last; footage with no talk gives one moment per window, around the
window's best part. A long conversation is split at its longest pauses. Moments never overlap.

A moment is a dict shaped like a catalogue record (id, take, start, end, duration, time, desc, audio, next...), so
the planner's scoring works on it, plus where its clip goes: "shot" (the window it starts in), "in" and "out"
(seconds from that window's start) and "windows" (every window it shows).

settle() moves the edges of any other span (a must-have, a marked point, a model's trim) to the same safe places.
All times here are take times, from audio.jsonl's talk: sentences, voices without a transcript, laughter, cheering.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

GOOD_CLIP_S = 3.0  # clips chosen by code or the model are at least this long
MAX_CLIP_S = 20.0
QUIET_S = 4.0  # a moment without talk is at least this long when its window allows
QUIET_MAX_S = 8.0
EXCHANGE_GAP_S = 1.5  # a pause shorter than this is part of the conversation
CHUNK_S = 12.0  # conversations longer than this split at a clear pause...
CLEAR_PAUSE_S = 0.6  # ...this long; past MAX_CLIP_S any gap between sentences will do
PAD_IN_S, PAD_OUT_S = 0.2, 0.3  # air before the first word and after the last
SOUNDS = {"laughter", "cheering", "singing", "crying"}
VOICES = {"speech", "child_voice"}
EPS = 0.05


@dataclass
class Unit:
    """Something a cut should not land in. Hard: words, or a voice. Soft: sounds timed only to about a second."""
    start: float
    end: float
    hard: bool = True


def _joined(items: list[tuple[float, float, str]], edges: set[float], same_text: bool) -> list[tuple[float, float]]:
    """Intervals cut at window edges by audio.jsonl, whole again."""
    out: list[list] = []
    for a, b, text in sorted(items):
        if (out and abs(a - out[-1][1]) < 0.03 and round(a, 1) in edges
                and (not same_text or out[-1][2] == text)):
            out[-1][1] = b
        else:
            out.append([a, b, text])
    return [(a, b) for a, b, _ in out]


def _uncovered(a: float, b: float, by: list[tuple[float, float]]) -> list[tuple[float, float]]:
    parts = [(a, b)]
    for x, y in by:
        parts = [p for s, e in parts for p in ((s, min(e, x)), (max(s, y), e)) if p[1] - p[0] > 0]
    return parts


def talk(records: list[dict]) -> dict[str, list[Unit]]:
    """Every take's units, from records with take, start and (when the sound was analysed) audio."""
    speech, voice, events = defaultdict(list), defaultdict(list), defaultdict(list)
    edges: dict[str, set[float]] = defaultdict(set)
    heard_voice = set()
    for r in records:
        a = r.get("audio") or {}
        t, take = r["start"], r["take"]
        edges[take].add(round(t, 1))
        speech[take] += [(t + s["start"], t + s["end"], s["text"]) for s in a.get("speech", [])]
        events[take] += [(t + e["start"], t + e["end"], e["tag"]) for e in a.get("events", [])]
        if "voice" in a:
            heard_voice.add(take)
            voice[take] += [(t + v["start"], t + v["end"], "") for v in a["voice"]]
    out = {}
    for take in edges:
        said = _joined(speech[take], edges[take], same_text=True)
        units = [Unit(a, b) for a, b in said]
        for a, b in _joined(voice[take], edges[take], same_text=False):  # voices Whisper wrote nothing for
            units += [Unit(x, y) for x, y in _uncovered(a, b, said) if y - x >= 0.4]
        for tag in sorted(SOUNDS | (set() if take in heard_voice else VOICES)):
            spans = _joined([e for e in events[take] if e[2] == tag], edges[take], same_text=True)
            for a, b in spans:
                if b - a > MAX_CLIP_S:
                    continue  # it goes on too long for one clip to hold, so it says nothing about where to cut
                parts = _uncovered(a, b, said) if tag in VOICES else [(a, b)]
                units += [Unit(x, y, hard=False) for x, y in parts if y - x >= 1.0]
        out[take] = sorted(units, key=lambda u: (u.start, u.end))
    return out


# --- safe edges -------------------------------------------------------------------

def inside(t: float, units: list[Unit], hard: bool = True) -> bool:
    return any(u.start + EPS < t < u.end - EPS for u in units if u.hard == hard)


def pad_out(t: float, units: list[Unit]) -> float:
    """A little air after a unit that ends at t, at most half the pause that follows."""
    after = min((u.start for u in units if u.hard and u.start >= t - EPS), default=None)
    return t + PAD_OUT_S if after is None else t + min(PAD_OUT_S, max(0.0, after - t) / 2)


def pad_in(t: float, units: list[Unit]) -> float:
    before = max((u.end for u in units if u.hard and u.end <= t + EPS), default=None)
    return t - PAD_IN_S if before is None else t - min(PAD_IN_S, max(0.0, t - before) / 2)


def settle(a: float, b: float, lo: float, hi: float, units: list[Unit], *, hold: tuple[float, float] | None = None,
           min_s: float = GOOD_CLIP_S, max_s: float = MAX_CLIP_S) -> tuple[float, float]:
    """The span nearest a-b, inside lo-hi, whose edges fall in a pause: later ends and earlier starts are preferred
    to losing part of what was chosen. `hold` is footage that must stay in. At least min_s long when lo-hi allows."""
    a, b = max(a, lo), min(b, hi)
    if b - a < min_s:
        spare = min_s - (b - a)
        a = max(lo, a - spare / 2)
        b = min(hi, a + min_s)
        a = max(lo, b - min_s)
    need = min(min_s, hi - lo)
    max_s = max(max_s, need)

    def cost(t: float, moved: float) -> float:
        return moved + 30 * inside(t, units) + 2 * inside(t, units, hard=False)

    def best(cands: set[float], ok, price) -> float | None:
        cands = [c for c in cands if ok(c)]
        return min(cands, key=lambda c: (price(c), c)) if cands else None

    pauses = {pad_out(u.end, units) for u in units} | {pad_in(u.start, units) for u in units}
    floor = max(a + need, hold[1] if hold else 0.0) - 1e-6
    end = best({b, hi, a + need} | {min(hi, t) for t in pauses},
               lambda c: floor <= c <= min(hi, a + max_s) + 1e-6,
               lambda c: cost(c, c - b if c >= b else 2 * (b - c))
               + 1.5 * any(u.hard and -EPS <= u.start - c < 0.5 for u in units))  # someone is about to answer
    b = end if end is not None else min(b, a + max_s)
    ceil = min(b - need, hold[0] if hold else b) + 1e-6
    start = best({a, lo, b - need} | {max(lo, t) for t in pauses},
                 lambda c: max(lo, b - max_s) - 1e-6 <= c <= ceil,
                 lambda c: cost(c, a - c if c <= a else 2 * (c - a)))
    a = start if start is not None else a
    return round(a, 3), round(b, 3)


# --- building moments ----------------------------------------------------------------

def runs(catalog: list[dict]) -> list[list[dict]]:
    """Windows that follow on from each other in one shot (spike.plan.link_windows), in order."""
    by_id = {r["id"]: r for r in catalog}
    followers = {r["next"] for r in catalog if r.get("next") in by_id}
    out = []
    for r in catalog:
        if r["id"] in followers:
            continue
        run = [r]
        while run[-1].get("next") in by_id:
            run.append(by_id[run[-1]["next"]])
        out.append(run)
    return out


def _split(units: list[Unit], a: float, b: float) -> list[tuple[float, float, bool]]:
    """One conversation as (start, end, carries straight on) parts no longer than a clip can be."""
    if b - a <= CHUNK_S:
        return [(a, b, False)]
    hard = [u for u in units if u.hard]
    best = None
    reached = None
    for u in hard:
        if reached is not None and u.start >= reached - EPS:
            gap, t = max(0.0, u.start - reached), (max(reached, a) + u.start) / 2
            if t - a >= GOOD_CLIP_S and b - t >= GOOD_CLIP_S and (gap >= CLEAR_PAUSE_S or b - a > MAX_CLIP_S):
                score = min(gap, 2.0) - abs(t - (a + b) / 2) / (b - a)
                if best is None or score > best[0]:
                    best = (score, t, reached, u.start)
        reached = u.end if reached is None else max(reached, u.end)
    if best is None:
        if b - a <= MAX_CLIP_S:
            return [(a, b, False)]
        n = int(-(-(b - a) // CHUNK_S))  # one unbroken voice or sound: nothing better than even parts
        step = (b - a) / n
        return [(a + i * step, a + (i + 1) * step, i < n - 1) for i in range(n)]
    _, t, end, start = best
    left = _split([u for u in units if u.end <= t], a, min(t, end + PAD_OUT_S))
    right = _split([u for u in units if u.start >= t], max(t, start - PAD_IN_S), b)
    left[-1] = (*left[-1][:2], True)
    return left + right


def _exchanges(units: list[Unit], lo: float, hi: float) -> list[list]:
    """[start, end, carries on] for every conversation, laugh or song in lo-hi, at least GOOD_CLIP_S if there's room."""
    units = [Unit(max(u.start, lo), min(u.end, hi), u.hard) for u in units if min(u.end, hi) - max(u.start, lo) > EPS]
    groups: list[list[Unit]] = []
    end = None
    for u in units:
        if end is not None and u.start - end < EXCHANGE_GAP_S:
            groups[-1].append(u)
            end = max(end, u.end)
        else:
            groups.append([u])
            end = u.end
    spans: list[list] = []
    for g in groups:
        a, b = max(lo, pad_in(g[0].start, units)), min(hi, pad_out(max(u.end for u in g), units))
        spans += [list(p) for p in _split(g, a, b)]
    out: list[list] = []
    for i, (a, b, on) in enumerate(spans):
        left = out[-1][1] if out else lo
        right = spans[i + 1][0] if i + 1 < len(spans) else hi
        if b - a < GOOD_CLIP_S:  # a word or a laugh: show what led to it and what came of it
            spare = GOOD_CLIP_S - (b - a)
            a = max(left, a - spare / 2)
            b = min(right, a + GOOD_CLIP_S)
            a = max(left, b - GOOD_CLIP_S)
        if b - a < GOOD_CLIP_S and out and a - out[-1][1] < EPS and b - out[-1][0] <= MAX_CLIP_S:
            out[-1][1:] = [b, on]
        else:
            out.append([a, b, on])
    return out


def _free(lo: float, hi: float, taken: list[tuple[float, float]]) -> list[tuple[float, float]]:
    return _uncovered(lo, hi, sorted(taken))


def _quiet(run: list[dict], taken: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """One span per window whose best part no conversation already shows."""
    out = []
    for r in run:
        best = r["desc"]["best_span"]
        a, b = r["start"] + best["start"], r["start"] + best["end"]
        shown = sum(max(0.0, min(b, y) - max(a, x)) for x, y in taken)
        spoken = any(min(r["end"], y) - max(r["start"], x) > EPS for x, y in taken)
        if spoken and shown >= 0.5 * (b - a):
            continue
        rooms = _free(r["start"], r["end"], taken)
        if not rooms:
            continue
        x, y = max(rooms, key=lambda p: (min(b, p[1]) - max(a, p[0]), p[1] - p[0]))
        if spoken and y - x < GOOD_CLIP_S:
            continue
        a, b = min(max(a, x), y), max(min(b, y), x)
        want = min(max(QUIET_S, b - a), QUIET_MAX_S, y - x)
        a = min(max(x, (a + b) / 2 - want / 2), y - want) if b - a < want else a
        out.append((a, a + want))
    return out


def _moment(run: list[dict], a: float, b: float, take_units: list[Unit]) -> dict:
    shown = [(min(b, r["end"]) - max(a, r["start"]), r) for r in run]
    shown = [(s, r) for s, r in shown if s > EPS] or [max(shown, key=lambda p: p[0])]
    first, main = shown[0][1], max(shown, key=lambda p: p[0])[1]
    a = max(a, first["start"])  # a sliver of the window before isn't a start before this one
    # a window the moment only touches doesn't get to describe it
    told = [r for s, r in shown if s >= min(1.5, 0.4 * (b - a))] or [main]
    people, names, summaries = [], [], []
    for r in told:
        people += [p for p in r["desc"].get("people", []) if p["who"] not in {q["who"] for q in people}]
        names += [n for n in r.get("names") or [] if n not in names]
        if r["desc"].get("summary", "") not in summaries:
            summaries.append(r["desc"].get("summary", ""))
    audio = None
    if any("audio" in r for _, r in shown):
        audio = {"events": [], "speech": []}
        for _, r in shown:
            for key in audio:
                for e in (r.get("audio") or {}).get(key, []):
                    x, y = max(a, r["start"] + e["start"]), min(b, r["start"] + e["end"])
                    if y - x <= EPS:
                        continue
                    item = {**e, "start": round(x - a, 2), "end": round(y - a, 2)}
                    last = next((p for p in reversed(audio[key]) if p.get("tag") == e.get("tag")), None)
                    if last and item["start"] - last["end"] < 0.03 and last.get("text") == item.get("text"):
                        last["end"] = item["end"]  # split by a window edge
                        if "score" in item:
                            last["score"] = max(last["score"], item["score"])
                    else:
                        audio[key].append(item)
    time = first.get("time")
    if time:
        time = (datetime.fromisoformat(time) + timedelta(seconds=max(0.0, a - first["start"]))).isoformat()
    out = {"take": first["take"], "shot": first["id"], "in": round(a - first["start"], 2),
           "out": round(b - first["start"], 2), "windows": [r["id"] for _, r in shown],
           "start": round(a, 3), "end": round(b, 3), "duration": round(b - a, 3), "time": time,
           "stats": main.get("stats", {}), "talk": any(min(u.end, b) - max(u.start, a) > EPS for u in take_units),
           "desc": {**main["desc"], "people": people, "summary": " / ".join(summaries)[:400],
                    "brief_fit": max(r["desc"]["brief_fit"] for r in told),
                    "best_span": {"start": 0.0, "end": round(b - a, 2)}}}
    if names:
        out["names"] = names
    if audio:
        out["audio"] = audio
    return out


def build(catalog: list[dict]) -> list[dict]:
    """Every moment in the (linked) catalogue, in catalogue order. Moments under GOOD_CLIP_S, from shots that are
    themselves that short, are included; it is for the caller to leave them out."""
    units = talk(catalog)
    out = []
    for run in runs(catalog):
        lo, hi = run[0]["start"], run[-1]["end"]
        mine = units.get(run[0]["take"], [])
        said = _exchanges(mine, lo, hi)
        spans = [(a, b, on) for a, b, on in said] + [(a, b, False) for a, b in _quiet(run, [(a, b) for a, b, _ in said])]
        letters: dict[str, int] = defaultdict(int)
        before = None
        for a, b, on in sorted(spans):
            m = _moment(run, a, b, mine)
            m["id"] = f"{m['shot']}{_letter(letters[m['shot']])}"
            letters[m["shot"]] += 1
            if before is not None:
                before["next"] = m["id"]
            before = m if on else None
            out.append(m)
    return out


def _letter(i: int) -> str:
    return chr(97 + i) if i < 26 else _letter(i // 26 - 1) + chr(97 + i % 26)


def at(moments: list[dict], rec: dict) -> dict | None:
    """The moment that best stands for a window: the one showing most of its best part, else most of the window."""
    best = rec["desc"]["best_span"]
    a, b = rec["start"] + best["start"], rec["start"] + best["end"]
    mine = [m for m in moments if rec["id"] in m["windows"]]
    return max(mine, key=lambda m: (round(min(b, m["end"]) - max(a, m["start"]), 2),
                                    min(rec["end"], m["end"]) - max(rec["start"], m["start"])), default=None)
