"""Markers: moments the user marked in an event's recordings. A marked moment is always in the film
(docs/superpowers/specs/2026-12-13-source-view-markers-design.md).

Markers belong to the event and live in the library database. Each is anchored to a source file (a take part's
path, as in takes.json) and the time inside it, not to take or segment ids, so re-analysing or adding footage
never moves one. A project sees its events' markers in its own take ids through <project>/markers.json, which is
rewritten whenever markers or the project's events change; engine.edit reads it.

Notes are footage-derived text: they go to the app, never to logs.
"""

from __future__ import annotations

import json
import time
import tomllib
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from spike.files import read_text, write_text

SCHEMA = """
create table if not exists markers (
    id text primary key, event_id text not null references events(id) on delete cascade,
    source text not null, t_in real not null, t_out real not null, note text not null default '',
    created real not null);
"""

POINT_S = 0.05  # a marker shorter than this is a point
COVER_S = 2.0  # a range counts as in the film when a clip shows this much of it (or half, if shorter)
BEFORE_S, AFTER_S = 2.0, 3.0  # a point becomes a clip from 2 s before to 3 s after, unless the AI's best span holds it


class MarkerError(ValueError):
    pass


# --- time on a take <-> time in a source file -----------------------------------------------------------

def to_take(takes: list[dict], source: str, a: float, b: float) -> tuple[str, float, float] | None:
    """A source-file span in take time, or None when no take has that file (any more)."""
    for t in takes:
        for p in t.get("parts", []):
            if p["path"] == source:
                return t["id"], round(p["offset"] + a, 3), round(min(p["offset"] + b, t["duration"]), 3)
    return None


def to_source(takes: list[dict], take_id: str, a: float, b: float) -> tuple[str, float, float]:
    """A take-time span anchored to the file it starts in."""
    t = next((t for t in takes if t["id"] == take_id), None)
    if t is None:
        raise MarkerError("that recording is not in this event")
    if not 0 <= a <= b <= t["duration"] + 0.01:
        raise MarkerError("that time is outside the recording")
    parts = t.get("parts") or []
    p = next((p for p in parts if a < p["offset"] + p["duration"]), parts[-1] if parts else None)
    if p is None:
        raise MarkerError("that recording has no source files")
    return p["path"], round(a - p["offset"], 3), round(b - p["offset"], 3)


def is_point(m: dict) -> bool:
    return m["take_out"] - m["take_in"] < POINT_S


def covers(m: dict, take: str | None, a: float, b: float) -> bool:
    """Whether a clip (take, a-b in take time) shows a marked moment: it holds the point, or shows half the range or
    2 s of it, whichever is shorter. The one rule for the cut, the export check and recall."""
    if take != m["take"]:
        return False
    if is_point(m):
        return a - 0.01 <= m["take_in"] <= b + 0.01
    need = min(COVER_S, (m["take_out"] - m["take_in"]) / 2)
    return min(b, m["take_out"]) - max(a, m["take_in"]) >= need - 1e-6


def label(m: dict) -> str:
    return f"“{m['note']}”" if m.get("note") else "a moment you marked"


# --- the library's markers ---------------------------------------------------------------------------------

class Markers:
    def __init__(self, lib):
        self.lib = lib
        lib.db.executescript(SCHEMA)

    def _takes(self, event_id: str) -> list[dict]:
        f = self.lib.event_dir(event_id) / "takes.json"
        return json.loads(read_text(f)) if f.exists() else []

    def _row(self, r, takes: list[dict]) -> dict:
        at = to_take(takes, r["source"], r["t_in"], r["t_out"])
        return {"id": r["id"], "event": r["event_id"], "note": r["note"], "source": r["source"],
                "found": at is not None, "take": at[0] if at else None,
                "take_in": at[1] if at else None, "take_out": at[2] if at else None, "created": r["created"]}

    def list(self, event_id: str) -> list[dict]:
        self.lib.event(event_id)
        takes = self._takes(event_id)
        rows = self.lib.q("select * from markers where event_id = ? order by source, t_in", (event_id,))
        out = [self._row(r, takes) for r in rows]
        return sorted(out, key=lambda m: (m["take"] or "~", m["take_in"] or 0))

    def get(self, marker_id: str) -> dict:
        rows = self.lib.q("select * from markers where id = ?", (marker_id,))
        if not rows:
            raise MarkerError("that marker is not in the library")
        return self._row(rows[0], self._takes(rows[0]["event_id"]))

    def add(self, event_id: str, take: str, t_in: float, t_out: float | None = None, note: str = "") -> dict:
        self.lib.event(event_id)
        t_out = t_in if t_out is None else t_out
        source, a, b = to_source(self._takes(event_id), take, float(t_in), float(t_out))
        mid = uuid.uuid4().hex[:10]
        self.lib.x("insert into markers (id, event_id, source, t_in, t_out, note, created) values (?, ?, ?, ?, ?, ?, ?)",
                   (mid, event_id, source, a, b, note.strip()[:200], time.time()))
        self.sync_event(event_id)
        return self.get(mid)

    def update(self, marker_id: str, *, take: str | None = None, t_in: float | None = None,
               t_out: float | None = None, note: str | None = None) -> dict:
        m = self.get(marker_id)
        if t_in is not None or t_out is not None or take is not None:
            if not m["found"] and take is None:
                raise MarkerError("that marker's recording is not in the event any more")
            a = m["take_in"] if t_in is None else float(t_in)
            b = (a if t_in is not None and t_out is None and is_point(m) else m["take_out"]) if t_out is None else float(t_out)
            source, a, b = to_source(self._takes(m["event"]), take or m["take"], a, b)
            self.lib.x("update markers set source = ?, t_in = ?, t_out = ? where id = ?", (source, a, b, marker_id))
        if note is not None:
            self.lib.x("update markers set note = ? where id = ?", (note.strip()[:200], marker_id))
        self.sync_event(m["event"])
        return self.get(marker_id)

    def delete(self, marker_id: str) -> dict:
        m = self.get(marker_id)
        self.lib.x("delete from markers where id = ?", (marker_id,))
        self.sync_event(m["event"])
        return m

    def import_toml(self, event_id: str, path: Path) -> dict:
        """spike/score.py's must-have list ([[must]] file, start, end, label) as range markers. Files are matched to
        the event's take parts by path, or by name when the path doesn't match."""
        from spike.score import parse_time
        self.lib.event(event_id)
        with Path(path).open("rb") as f:
            items = tomllib.load(f).get("must", [])
        takes = self._takes(event_id)
        paths = [p["path"] for t in takes for p in t.get("parts", [])]
        existing = {(r["source"], r["t_in"], r["t_out"]) for r in
                    self.lib.q("select source, t_in, t_out from markers where event_id = ?", (event_id,))}
        added = unknown = dupes = 0
        for m in items:
            f = str(m["file"])
            source = f if f in paths else next((p for p in paths if p.endswith("/" + f) or f.endswith("/" + p)
                                                or Path(p).name == Path(f).name), None)
            if source is None:
                unknown += 1
                continue
            a, b = float(parse_time(m["start"])), float(parse_time(m["end"]))
            if (source, a, b) in existing:
                dupes += 1
                continue
            self.lib.x("insert into markers (id, event_id, source, t_in, t_out, note, created) values (?, ?, ?, ?, ?, ?, ?)",
                       (uuid.uuid4().hex[:10], event_id, source, a, b, str(m.get("label", ""))[:200], time.time()))
            existing.add((source, a, b))
            added += 1
        self.sync_event(event_id)
        return {"listed": len(items), "added": added, "already": dupes, "unknown_files": unknown}

    # --- projects ---------------------------------------------------------------------------------------

    def for_project(self, project_id: str) -> list[dict]:
        """The project's events' markers, in the project's take ids (see Library.assemble)."""
        events = self.lib.project(project_id)["events"]
        out = []
        for i, eid in enumerate(events):
            prefix = self.lib.take_prefix(len(events), i)
            for m in self.list(eid):
                out.append({**m, "take": prefix + m["take"] if m["take"] else None})
        return out

    def sync(self, project_id: str) -> None:
        d = self.lib.project_dir(project_id)
        if d.exists():
            write_text(d / "markers.json", json.dumps(self.for_project(project_id), indent=1))

    def sync_event(self, event_id: str) -> None:
        for r in self.lib.q("select project_id from project_events where event_id = ?", (event_id,)):
            self.sync(r["project_id"])


# --- a project's workspace ---------------------------------------------------------------------------------

def load(project_dir: Path) -> list[dict]:
    """The project's markers, as Markers.sync wrote them (only those whose recording is found)."""
    f = Path(project_dir) / "markers.json"
    return [m for m in json.loads(read_text(f)) if m.get("found")] if f.exists() else []


def marked_records(project_dir: Path, markers: list[dict], catalog: dict[str, dict]) -> list[dict]:
    """Catalogue records for the segments marked moments fall in that the catalogue left out (unusable: blurry, dark,
    duplicate). A marked moment goes in even there, so the cut needs a record to point at."""
    d = Path(project_dir)
    if not markers or not (d / "shots.jsonl").exists():
        return []
    takes = {t["id"]: t for t in json.loads(read_text(d / "takes.json"))} if (d / "takes.json").exists() else {}
    out = []
    for line in read_text(d / "shots.jsonl").splitlines():
        if not line.strip():
            continue
        s = json.loads(line)
        if s["id"] in catalog:
            continue
        hit = [m for m in markers if m["take"] == s["take"]
               and min(s["end"], m["take_out"] + AFTER_S) - max(s["start"], m["take_in"] - BEFORE_S) > 0]
        if not hit:
            continue
        created = (takes.get(s["take"]) or {}).get("created")
        when = (datetime.fromisoformat(created) + timedelta(seconds=s["start"])).isoformat() if created else None
        out.append({"id": s["id"], "take": s["take"], "start": s["start"], "end": s["end"],
                    "duration": round(s["end"] - s["start"], 3), "time": when, "marked_only": True,
                    "desc": {"summary": hit[0]["note"] or "A moment you marked", "usable": True, "brief_fit": 5,
                             "focus": "people", "best_span": {"start": 0.0, "end": round(s["end"] - s["start"], 3)}}})
    return out
