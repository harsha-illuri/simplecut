"""The library: events (footage plus its analysis) and the job queue, in one SQLite file.

    <library>/library.db          events, their sources, jobs
    <library>/events/<id>/        the event's analysis workspace (the spike run-folder layout:
                                   media.jsonl, takes.json, proxies/, shots.jsonl, catalog.jsonl, ...)
    <library>/events/<id>/sources/ one link per folder or file the user added (spike/links.py)
    <library>/projects/<id>/      a film's workspace: its events' analysis assembled into one catalogue,
                                   story-proposal.json, story.toml, plan.json, render/

    <library>/footage/<event>/    copies of the videos the user asked to copy in (engine/footage.py)

Footage is referenced where it is, or copied into the library when the user asks. Originals are never
changed. Deleting an event removes its workspace and links, never the footage they point to; the app
moves an event's copies to the Trash.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

from spike.files import read_text, write_text
from spike.config import Config
from spike.ingest import find_media
from spike.links import real
from spike.system import data_dir
from engine.framing import ASPECTS

KINDS = ("trip", "party", "everyday", "other")
DEFAULT_LIBRARY = data_dir()

SCHEMA = """
create table if not exists events (
    id text primary key, name text not null, kind text not null, note text not null default '',
    created real not null);
create table if not exists sources (
    id integer primary key, event_id text not null references events(id) on delete cascade,
    path text not null, link text not null, added real not null,
    copy_to text, original text);
create table if not exists projects (
    id text primary key, title text not null, brief text not null default '',
    min_minutes real not null default 7, max_minutes real not null default 10, created real not null,
    auto integer not null default 0, aspect text not null default 'wide');
create table if not exists project_events (
    project_id text not null references projects(id) on delete cascade,
    event_id text not null references events(id) on delete cascade,
    position integer not null, primary key (project_id, event_id));
create table if not exists jobs (
    id integer primary key, kind text not null, target text not null, state text not null,
    not_before real not null default 0, created real not null, started real, finished real,
    stages text not null default '[]', options text not null default '{}', error text);
"""


class LibraryError(ValueError):
    pass


class Library:
    def __init__(self, root: Path, base: Config | None = None, *, first_machine: str | None = None):
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)
        self.base = base or Config()
        from engine.llama import make as make_llama
        from engine.machines import Machines
        from engine.settings import Settings
        self.settings = Settings(self.root, self.base, first_machine=first_machine)
        self.llama = make_llama(self.base.models_dir)
        self.machines = Machines(self.settings, self.llama)
        self.pinned_machine: str | None = None  # the command line's --endpoint: always that machine
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.root / "library.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma foreign_keys = on")
        self.db.execute("pragma journal_mode = wal")
        self.db.executescript(SCHEMA)
        columns = {r["name"] for r in self.db.execute("pragma table_info(sources)")}
        for c in ("copy_to", "original"):  # libraries from before copying
            if c not in columns:
                self.db.execute(f"alter table sources add column {c} text")
        if "auto" not in {r["name"] for r in self.db.execute("pragma table_info(projects)")}:  # from before films made themselves
            self.db.execute("alter table projects add column auto integer not null default 0")
        if "aspect" not in {r["name"] for r in self.db.execute("pragma table_info(projects)")}:  # from before films had a shape
            self.db.execute("alter table projects add column aspect text not null default 'wide'")
        from engine.footage import Footage
        self.footage = Footage(self)
        from engine.music import Music
        from engine.people import People
        self.people = People(self)
        self.music = Music(self)
        from engine.markers import Markers
        self.markers = Markers(self)
        from engine.luts import Luts
        self.luts = Luts(self)
        from engine import openings
        openings.use(self.root / "titles")  # pictures painted for this library's films
        self.color_tables = self.root / "cache" / "color"  # engine/color.py makes them again when they're gone

    def free_to_remove(self) -> None:
        """Refuse to delete AI models while something may be using or fetching them."""
        if self.q("select id from jobs where state = 'running' or (state in ('queued', 'paused') and kind in "
                  "('download', 'runtime'))"):
            raise LibraryError("SimpleCut is working. Wait for it to finish, or cancel it, and try again")

    # --- low level -------------------------------------------------------------

    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            return self.db.execute(sql, args).lastrowid

    # --- events ----------------------------------------------------------------

    def event_dir(self, event_id: str) -> Path:
        return self.root / "events" / event_id

    def event_config(self, event_id: str) -> Config:
        """The spike config for this event: its workspace is the run folder, its sources the footage."""
        return replace(self.settings.config(self.base), runs_dir=self.root / "events", run_name=event_id,
                       footage_dir=self.event_dir(event_id) / "sources", event_luts=self.luts.for_config(event_id))

    def create_event(self, name: str, kind: str = "trip", note: str = "") -> dict:
        name = name.strip()
        if not name:
            raise LibraryError("an event needs a name")
        if kind not in KINDS:
            raise LibraryError(f"kind must be one of {', '.join(KINDS)}")
        eid = uuid.uuid4().hex[:12]
        (self.event_dir(eid) / "sources").mkdir(parents=True)
        self.x("insert into events (id, name, kind, note, created) values (?, ?, ?, ?, ?)",
               (eid, name, kind, note, time.time()))
        return self.event(eid)

    def events(self) -> list[dict]:
        return [self._with_state(e) for e in self.q("select * from events order by created")]

    def event(self, event_id: str) -> dict:
        rows = self.q("select * from events where id = ?", (event_id,))
        if not rows:
            raise KeyError(event_id)
        return self._with_state(rows[0])

    def update_event(self, event_id: str, **fields) -> dict:
        self.event(event_id)
        for k, v in fields.items():
            if v is None:
                continue
            if k not in ("name", "kind", "note"):
                raise LibraryError(f"cannot change {k}")
            if k == "kind" and v not in KINDS:
                raise LibraryError(f"kind must be one of {', '.join(KINDS)}")
            self.x(f"update events set {k} = ? where id = ?", (v, event_id))
        return self.event(event_id)

    def delete_event(self, event_id: str) -> None:
        """Removes the workspace and the links in it; the footage they point to is untouched."""
        self.event(event_id)
        if self.q("select id from jobs where target = ? and state = 'running'", (event_id,)):
            raise LibraryError("the event is being worked on; cancel the job first")
        if self.q("select project_id from project_events where event_id = ?", (event_id,)):
            raise LibraryError("a project uses this event; remove it from the project first")
        self.x("delete from jobs where target = ?", (event_id,))
        self.x("delete from events where id = ?", (event_id,))
        shutil.rmtree(self.event_dir(event_id), ignore_errors=True)  # rmtree unlinks symlinks, never follows

    def brief(self, event: dict) -> str:
        """What the describe step scores shots against: the event itself, not any one film."""
        kind = {"trip": "a trip", "party": "a celebration", "everyday": "everyday life", "other": "someone's own videos"}[event["kind"]]
        text = f"A film of {event['name']} ({kind}). Keep the moments the people in it would want to see again."
        return text + (f" {event['note'].strip()}" if event["note"].strip() else "")

    def earlier_brief(self, event: dict) -> str:
        """The same until Dec 25, 2026. Footage described with it isn't described again."""
        kind = {"trip": "a family trip", "party": "a family celebration", "everyday": "everyday family life",
                "other": "family footage"}[event["kind"]]
        text = f"A family film of {event['name']} ({kind}). Keep the moments the family would want to see again."
        return text + (f" {event['note'].strip()}" if event["note"].strip() else "")

    # --- sources ---------------------------------------------------------------

    def sources(self, event_id: str) -> list[dict]:
        return self.q("select id, path, link, added, copy_to, original from sources where event_id = ? order by id",
                      (event_id,))

    def add_sources(self, event_id: str, paths: list[str], copy: bool = False) -> list[dict]:
        """Add folders or video files, where they are or (copy) to be copied into the library by a "copy" job."""
        self.event(event_id)
        self.footage.add(event_id, paths, copy)
        return self.sources(event_id)

    def remove_source(self, event_id: str, source_id: int) -> list[dict]:
        rows = self.q("select * from sources where id = ? and event_id = ?", (source_id, event_id))
        if not rows:
            raise KeyError(source_id)
        self.footage.unlink(event_id, rows[0])
        return self.sources(event_id)

    def scan(self, event_id: str) -> dict:
        """A quick look before analysis: how many video files and how many bytes. No probing."""
        found, skipped = find_media(self.event_dir(event_id) / "sources")
        offline = [s["path"] for s in self.sources(event_id) if not Path(s["path"]).exists()]
        return {"files": len(found), "bytes": sum(p.stat().st_size for p in map(real, found) if p.exists()),
                "skipped": skipped, "offline_sources": len(offline)}

    def event_files(self, event_id: str) -> dict:
        """The event's videos for the event page: see engine/footage.py."""
        self.event(event_id)
        return self.footage.files(event_id)

    # --- what the analysis found (aggregates; text files only) -----------------------

    def summary(self, event_id: str) -> dict:
        d = self.event_dir(event_id)
        out: dict = {}
        media = _jsonl(d / "media.jsonl")
        if media:
            times = sorted(m["created"] for m in media if m.get("created"))
            per_day: dict[str, float] = {}
            for m in media:
                if m.get("created"):
                    per_day[m["created"][:10]] = per_day.get(m["created"][:10], 0.0) + m["duration"] / 60
            out["per_day"] = {d: round(v, 1) for d, v in sorted(per_day.items())}
            out["files"] = len(media)
            out["cameras"] = sorted({m["camera"] for m in media})
            out["dates"] = [times[0][:10], times[-1][:10]] if times else None
        if (d / "takes.json").exists():
            takes = json.loads(read_text(d / "takes.json"))
            out["recordings"] = len(takes)
            out["minutes"] = round(sum(t["duration"] for t in takes) / 60, 1)
        segs = _jsonl(d / "shots.jsonl")
        if segs:
            out["segments"] = len(segs)
            out["kept"] = sum(not s.get("junk") for s in segs)
        cat = _jsonl(d / "catalog.jsonl")
        if cat:
            desc = [r["desc"] for r in cat if r.get("desc")]
            out["described"] = len(desc)
            out["strong"] = sum(x["brief_fit"] >= 4 for x in desc)
            out["unusable"] = sum(not x.get("usable", True) for x in desc)
            out["focus"] = dict(Counter(x["focus"] for x in desc))
        out["poster"] = self._event_poster(d)
        if (d / "clusters.json").exists():
            clusters = self.people.event_clusters(event_id)
            out["people"] = sorted({c["person"]["name"] for c in clusters if c["person"] and not c["ignored"]})
            out["new_people"] = sum(1 for c in clusters if not c["person"] and not c["ignored"] and not c["minor"])
        out["used_by"] = self.q("select p.id, p.title from projects p join project_events pe on pe.project_id = p.id "
                                "where pe.event_id = ? order by p.created", (event_id,))
        audio = _jsonl(d / "audio.jsonl")
        if audio:
            out["sound_tags"] = dict(Counter(e["tag"] for a in audio for e in a.get("events", [])))
        return out

    def segments(self, event_id: str) -> list[dict]:
        """The segment browser's rows: each described segment with its sound. Footage-derived text, for
        the local app only; never logged."""
        d = self.event_dir(event_id)
        sound = {a["id"]: a for a in _jsonl(d / "audio.jsonl")}
        proxy = {t["id"]: str((d / t["proxy"]).resolve()) for t in self._takes(d)}
        names = self.people.segment_people(event_id)
        out = []
        for r in _jsonl(d / "catalog.jsonl"):
            a = sound.get(r["id"], {})
            out.append({"id": r["id"], "take": r["take"], "start": r["start"], "end": r["end"],
                        "time": r.get("time"), "desc": r.get("desc"), "proxy": proxy.get(r["take"]),
                        "people": names.get(r["id"], []),
                        "sound": sorted({e["tag"] for e in a.get("events", [])}),
                        "speech": [s["text"] for s in a.get("speech", [])]})
        return out

    def _event_poster(self, d: Path) -> dict | None:
        """A frame for the event's card: the middle of its best-fitting usable segment."""
        proxy = {t["id"]: d / t["proxy"] for t in self._takes(d)}
        rows = [r for r in _jsonl(d / "catalog.jsonl") if r.get("desc") and r["desc"].get("usable", True) and r["take"] in proxy]
        if not rows:
            return None
        best = max(rows, key=lambda r: r["desc"].get("brief_fit", 0))  # the first of the best, in time order
        return {"proxy": str(proxy[best["take"]].resolve()), "at": round((best["start"] + best["end"]) / 2, 2)}

    def _project_poster(self, d: Path, events: list[str]) -> dict | None:
        """The film's opening clip once there is a cut; the first event's poster before that."""
        if (d / "plan.json").exists() and (d / "takes.json").exists():
            proxy = {t["id"]: t["proxy"] for t in self._takes(d)}
            for c in json.loads(read_text(d / "plan.json")).get("chapters", []):
                for slot in c.get("slots", []):
                    if slot.get("take") in proxy:
                        return {"proxy": str((d / proxy[slot["take"]]).resolve()),
                                "at": round((slot["take_in"] + slot["take_out"]) / 2, 2)}
        return self._event_poster(self.event_dir(events[0])) if events else None

    def refresh_previews(self, event_id: str) -> None:
        """Films keep playing the right previews after some were made again, with another LUT for one."""
        now = {t["id"]: t for t in self._takes(self.event_dir(event_id))}
        for r in self.q("select project_id from project_events where event_id = ?", (event_id,)):
            d, changed = self.project_dir(r["project_id"]), False
            takes = self._takes(d)
            for t in takes:
                new = now.get(t.get("event_take")) if t.get("event") == event_id else None
                if new and new["key"] != t["key"] and abs(new["duration"] - t["duration"]) < 0.05:
                    t["key"], t["proxy"], changed = new["key"], str((self.event_dir(event_id) / new["proxy"]).resolve()), True
            if changed:
                write_text(d / "takes.json", json.dumps(takes, indent=1))

    @staticmethod
    def _takes(d: Path) -> list[dict]:
        return json.loads(read_text(d / "takes.json")) if (d / "takes.json").exists() else []

    def takes_of(self, event_id: str) -> list[dict]:
        """An event's takes with absolute proxy paths."""
        d = self.event_dir(event_id)
        return [{"id": t["id"], "proxy": str((d / t["proxy"]).resolve())} for t in self._takes(d)]

    def takes(self, project_id: str) -> list[dict]:
        """The project's takes with absolute proxy paths, for the app's preview. Assembles the
        workspace first if it isn't there yet."""
        self.project(project_id)
        d = self.project_dir(project_id)
        if not (d / "takes.json").exists():
            self.assemble(project_id)
        out = [{"id": t["id"], "proxy": str((d / t["proxy"]).resolve()), "duration": t["duration"],
                "event": t.get("event"), "event_take": t.get("event_take")} for t in self._takes(d)]
        events = self.project(project_id)["events"]
        for t in out:  # workspaces assembled before takes named their event
            if t["event"] is None:
                for i, eid in enumerate(events):
                    prefix = self.take_prefix(len(events), i)
                    if t["id"].startswith(prefix) and (len(events) == 1 or t["id"][len(prefix):][:1] == "T"):
                        t["event"], t["event_take"] = eid, t["id"][len(prefix):]
                        break
        return out

    def recordings(self, event_id: str, project_id: str | None = None) -> list[dict]:
        """The source view: an event's recordings, each with its segments (in the film, looked at, unusable), the AI's
        best moments and the markers. With a project, which segments its cut uses, and in which chapter.
        Footage-derived text, for the local app only; never logged."""
        self.event(event_id)
        d = self.event_dir(event_id)
        cat = {r["id"]: r for r in _jsonl(d / "catalog.jsonl")}
        sound = {a["id"]: a for a in _jsonl(d / "audio.jsonl")}
        names = self.people.segment_people(event_id)
        used: list[tuple[str, float, float, str]] = []  # event take, take in, take out, chapter
        if project_id:
            p = self.project(project_id)
            if event_id not in p["events"]:
                raise LibraryError("that event is not in this project")
            prefix = self.take_prefix(len(p["events"]), p["events"].index(event_id))
            plan = self.plan(project_id) or {"chapters": []}
            for ch in plan["chapters"]:
                for sl in ch["slots"]:
                    take = sl.get("take") or ""
                    if take.startswith(prefix) and "take_in" in sl:
                        used.append((take[len(prefix):], sl["take_in"], sl["take_out"], ch["name"]))
        markers = self.markers.list(event_id)
        segs: dict[str, list[dict]] = {}
        for s in _jsonl(d / "shots.jsonl"):
            r = cat.get(s["id"])
            desc = (r or {}).get("desc") or {}
            chapter = next((c for t, a, b, c in used if t == s["take"] and min(b, s["end"]) - max(a, s["start"]) > 0.05),
                           None)
            if chapter:
                state = "used"
            elif s.get("junk") or not r or not desc.get("usable", True):
                state = "unusable"
            else:
                state = "unused"
            best = desc.get("best_span")
            a = sound.get(s["id"], {})
            segs.setdefault(s["take"], []).append({
                "id": s["id"], "start": s["start"], "end": s["end"], "state": state, "chapter": chapter,
                "reason": s.get("junk") or (desc.get("quality_issue") or "other" if desc else "not_described")
                if state == "unusable" else None,
                "summary": desc.get("summary"), "brief_fit": desc.get("brief_fit"),
                "best": [round(s["start"] + best["start"], 2), round(s["start"] + best["end"], 2)] if best else None,
                "people": names.get(s["id"], []), "sound": sorted({e["tag"] for e in a.get("events", [])})})
        out = []
        for t in self._takes(d):
            out.append({"id": t["id"], "camera": t.get("camera"), "created": t.get("created"),
                        "duration": t["duration"], "proxy": str((d / t["proxy"]).resolve()),
                        "orientation": t.get("orientation"),
                        "segments": sorted(segs.get(t["id"], []), key=lambda x: x["start"]),
                        "markers": [m for m in markers if m["take"] == t["id"]]})
        return out

    # --- projects ----------------------------------------------------------------

    def project_dir(self, project_id: str) -> Path:
        return self.root / "projects" / project_id

    def library_config(self) -> Config:
        """For library-wide jobs (music analysis): logs go to <library>/library."""
        return replace(self.settings.config(self.base), runs_dir=self.root, run_name="library", footage_dir=None)

    def project_config(self, project_id: str) -> Config:
        return replace(self.settings.config(self.base), runs_dir=self.root / "projects", run_name=project_id,
                       footage_dir=None)

    def create_project(self, title: str, events: list[str], brief: str = "", min_minutes: float = 7,
                       max_minutes: float = 10, aspect: str = "wide") -> dict:
        title = title.strip()
        if not title:
            raise LibraryError("a project needs a title")
        if not events:
            raise LibraryError("pick at least one event")
        for e in events:
            self.event(e)
        lo, hi = sorted((float(min_minutes), float(max_minutes)))
        if lo <= 0 and (lo, hi) != (0, 0):  # both 0: as long as it needs
            raise LibraryError("the length must be positive")
        if aspect not in ASPECTS:
            raise LibraryError("a film is wide, tall or classic")
        pid = uuid.uuid4().hex[:12]
        self.project_dir(pid).mkdir(parents=True)
        self.x("insert into projects (id, title, brief, min_minutes, max_minutes, created, aspect) values (?, ?, ?, ?, ?, ?, ?)",
               (pid, title, brief, lo, hi, time.time(), aspect))
        self.set_project_events(pid, events)
        return self.project(pid)

    def set_project_events(self, project_id: str, events: list[str]) -> None:
        if not events:
            raise LibraryError("pick at least one event")
        for e in events:
            self.event(e)
        self.x("delete from project_events where project_id = ?", (project_id,))
        for i, e in enumerate(dict.fromkeys(events)):
            self.x("insert into project_events (project_id, event_id, position) values (?, ?, ?)", (project_id, e, i))
        self.markers.sync(project_id)

    @staticmethod
    def take_prefix(n_events: int, i: int) -> str:
        """How a project names event i's takes: one event keeps its ids; with several, T001 -> AT001, BT001."""
        return "" if n_events == 1 else chr(ord("A") + i % 26) * (1 + i // 26)

    def projects(self) -> list[dict]:
        return [self.project(r["id"]) for r in self.q("select id from projects order by created")]

    def project(self, project_id: str) -> dict:
        rows = self.q("select * from projects where id = ?", (project_id,))
        if not rows:
            raise KeyError(project_id)
        p = rows[0]
        events = [r["event_id"] for r in self.q(
            "select event_id from project_events where project_id = ? order by position", (project_id,))]
        states = [self.event(e)["analysis"] for e in events]
        d = self.project_dir(project_id)
        jobs = {r["kind"]: r for r in self.q(
            "select kind, id, state from jobs where target = ? order by id", (project_id,))}  # latest per kind
        return {**p, "auto": bool(p["auto"]), "events": events, "events_ready": bool(events) and all(s == "ready" for s in states),
                "has_story": (d / "story.toml").exists(), "has_plan": (d / "plan.json").exists(),
                "has_render": (d / "render" / "plan.mp4").exists(), "poster": self._project_poster(d, events),
                "undo_steps": len(list((d / "history").glob("plan-*.json"))) if (d / "history").exists() else 0,
                "jobs": {k: {"id": v["id"], "state": v["state"]} for k, v in jobs.items()}}

    def set_auto(self, project_id: str, on: bool) -> None:
        """Whether the film goes on by itself until there's a cut (engine.jobs.Runner.go_on)."""
        self.x("update projects set auto = ? where id = ?", (int(on), project_id))

    def update_project(self, project_id: str, **fields) -> dict:
        p = self.project(project_id)
        events = fields.pop("events", None)
        for k, v in fields.items():
            if v is None:
                continue
            if k not in ("title", "brief", "min_minutes", "max_minutes", "aspect") or k == "aspect" and v not in ASPECTS:
                raise LibraryError(f"cannot change {k}")
            self.x(f"update projects set {k} = ? where id = ?", (v, project_id))
        if events is not None:
            self.set_project_events(project_id, events)
        p = self.project(project_id)
        if p["min_minutes"] > p["max_minutes"]:
            self.x("update projects set min_minutes = ?, max_minutes = ? where id = ?",
                   (p["max_minutes"], p["min_minutes"], project_id))
        return self.project(project_id)

    def delete_project(self, project_id: str) -> None:
        self.project(project_id)
        if self.q("select id from jobs where target = ? and state = 'running'", (project_id,)):
            raise LibraryError("the project is busy; cancel its job first")
        self.x("delete from jobs where target = ?", (project_id,))
        self.x("delete from projects where id = ?", (project_id,))
        shutil.rmtree(self.project_dir(project_id), ignore_errors=True)

    def assemble(self, project_id: str) -> dict:
        """Write the project's workspace: its events' takes, segments, catalogue and sound as one set.
        One event keeps its ids; with several, each event's takes get a letter (T001 -> AT001, BT001).
        Proxies are not copied: takes point at each event's proxies by absolute path."""
        p = self.project(project_id)
        out = self.project_dir(project_id)
        out.mkdir(parents=True, exist_ok=True)
        files = {"takes.json": [], "shots.jsonl": [], "catalog.jsonl": [], "audio.jsonl": [], "media.jsonl": []}
        for i, eid in enumerate(p["events"]):
            d = self.event_dir(eid)
            prefix = self.take_prefix(len(p["events"]), i)

            def ren(x: str) -> str:
                return prefix + x

            for t in json.loads(read_text(d / "takes.json")) if (d / "takes.json").exists() else []:
                t["event"], t["event_take"] = eid, t["id"]  # for the source view
                t["id"] = ren(t["id"])
                t["proxy"] = str((d / t["proxy"]).resolve())
                files["takes.json"].append(t)
            names = self.people.segment_people(eid)
            for name in ("shots.jsonl", "catalog.jsonl", "audio.jsonl"):
                for r in _jsonl(d / name):
                    if name == "catalog.jsonl" and names.get(r["id"]):
                        r["names"] = names[r["id"]]  # who the faces say is in it, for the planner
                    r["id"] = ren(r["id"])
                    if "take" in r:
                        r["take"] = ren(r["take"])
                    if r.get("dup_of"):
                        r["dup_of"] = ren(r["dup_of"])
                    files[name].append(r)
            files["media.jsonl"] += _jsonl(d / "media.jsonl")
        write_text(out / "takes.json", json.dumps(files.pop("takes.json"), indent=1))
        for name, rows in files.items():
            write_text(out / name, "".join(json.dumps(r) + "\n" for r in rows))
        self.markers.sync(project_id)
        n = len(files["catalog.jsonl"])
        if not n:
            raise LibraryError("the project's events have no described segments yet")
        return {"events": len(p["events"]), "segments": n,
                "minutes": round(sum(r["end"] - r["start"] for r in files["catalog.jsonl"]) / 60, 1)}

    def story(self, project_id: str) -> dict | None:
        """The story proposal, its questions, the answers so far and the spec they make."""
        from spike.story import load_proposal
        self.project(project_id)
        d = self.project_dir(project_id)
        if not (d / "story-proposal.json").exists():
            return None
        data = load_proposal(d / "story-proposal.json")
        spec = self.project_spec(project_id)
        return {**data, "spec": asdict(spec)}

    def answer_story(self, project_id: str, answers: dict) -> dict:
        """Apply answers to the opening questions; code only, no model call."""
        from spike.story import apply_answers, load_proposal, spec_toml, worth
        d = self.project_dir(project_id)
        if not (d / "story-proposal.json").exists():
            raise LibraryError("set up the story first")
        data = load_proposal(d / "story-proposal.json")
        ids = {q["id"] for q in data["questions"]} | {"featured"}  # featured: names from the People library
        unknown = set(answers) - ids
        if unknown:
            raise LibraryError(f"unknown questions: {', '.join(sorted(unknown))}")
        merged = {**data.get("answers", {}), **answers}
        if "worth" not in data["proposal"] and (d / "catalog.jsonl").exists():  # a story from before films could be as long as they need
            data["proposal"]["worth"] = worth(d)
        spec = apply_answers(data["proposal"], data["questions"], merged, data["places_ceiling"])
        spec.featured = [str(n) for n in merged.get("featured", self.default_featured(project_id))]
        data["answers"] = merged
        write_text(d / "story-proposal.json", json.dumps(data, indent=1))
        write_text(d / "story.toml", spec_toml(spec, data["proposal"]["title"]))
        return self.story(project_id)

    def default_featured(self, project_id: str) -> list[str]:
        """Starred people who appear in the project's events: featured unless the story says otherwise."""
        starred = {p["name"] for p in self.people.people() if p["starred"]}
        here = set()
        for eid in self.project(project_id)["events"]:
            here |= {n for names in self.people.segment_people(eid).values() for n in names}
        return sorted(starred & here)

    def project_spec(self, project_id: str):
        from spike.plan import Spec
        p = self.project(project_id)
        f = self.project_dir(project_id) / "story.toml"
        spec = Spec.load(f) if f.exists() else (
            Spec(min_minutes=p["min_minutes"], max_minutes=p["max_minutes"]) if p["max_minutes"] else Spec(auto_length=True))
        return replace(spec, aspect=p["aspect"])

    def plan(self, project_id: str) -> dict | None:
        self.project(project_id)
        f = self.project_dir(project_id) / "plan.json"
        return json.loads(read_text(f)) if f.exists() else None

    def _editable(self, project_id: str) -> Path:
        p = self.project(project_id)
        busy = [k for k in ("plan", "change") if p["jobs"].get(k, {}).get("state") in ("queued", "running", "paused")]
        if busy:
            raise LibraryError("the cut is being remade; edit it when that finishes")
        return self.project_dir(project_id)

    def edit_plan(self, project_id: str, op: dict) -> dict:
        """One edit to the cut (see engine.edit); undoable."""
        from engine.edit import apply
        with self._lock:
            return apply(self._editable(project_id), self.project_spec(project_id), op)

    def project_markers(self, project_id: str) -> list[dict]:
        """The project's marked moments and where each stands in its cut (engine.edit.marker_states)."""
        from engine.edit import marker_states
        self.project(project_id)
        self.markers.sync(project_id)
        return marker_states(self.project_dir(project_id), self.project_spec(project_id),
                             self.markers.for_project(project_id))

    def add_marker(self, event_id: str, take: str, t_in: float, t_out: float | None = None, note: str = "",
                   project_id: str | None = None) -> dict:
        """Mark a moment. From a film (project_id), it goes into that film's cut at once, as one undoable change;
        other films that use the event will say it's missing."""
        m = self.markers.add(event_id, take, t_in, t_out, note)
        return {"marker": m, **self._into_film(project_id, m["id"])}

    def update_marker(self, marker_id: str, project_id: str | None = None, **changes) -> dict:
        m = self.markers.update(marker_id, **changes)
        if any(k in changes for k in ("take", "t_in", "t_out")):
            return {"marker": m, **self._into_film(project_id, marker_id)}
        return {"marker": m, "added": False, "error": None}

    def delete_marker(self, marker_id: str, project_id: str | None = None) -> dict:
        """Delete a marker. From a film (project_id), the clips made only for it leave that film's cut too, as one
        undoable change; in other films its clips stay, unlocked."""
        m = self.markers.get(marker_id)
        if project_id and self.plan(project_id) is not None:
            try:
                self.edit_plan(project_id, {"op": "unmark", "marker": marker_id})
            except LibraryError:
                pass  # the cut is being remade: its clips stay, unlocked
        self.markers.delete(marker_id)
        return m

    def _into_film(self, project_id: str | None, marker_id: str) -> dict:
        if not project_id or self.plan(project_id) is None:
            return {"added": False, "error": None}
        try:
            self.edit_plan(project_id, {"op": "add_marker", "marker": marker_id})
            return {"added": True, "error": None}
        except LibraryError as e:  # the cut is being remade, or the footage is taken by another marked clip
            return {"added": False, "error": str(e)}

    def last_change(self, project_id: str) -> dict | None:
        """The change box's last request and what came of it."""
        self.project(project_id)
        f = self.project_dir(project_id) / "change.json"
        return json.loads(read_text(f)) if f.exists() else None

    def last_titles(self, project_id: str) -> dict | None:
        """The titles the AI last thought of, and for which clip."""
        self.project(project_id)
        f = self.project_dir(project_id) / "titles.json"
        return json.loads(read_text(f)) if f.exists() else None

    def last_chapters(self, project_id: str) -> dict | None:
        """The cards the AI last made for the film's chapters, and which still wait for their picture."""
        self.project(project_id)
        f = self.project_dir(project_id) / "chapters.json"
        return json.loads(read_text(f)) if f.exists() else None

    def plan_candidates(self, project_id: str, chapter: int, index: int) -> list[dict]:
        from engine.edit import candidates
        self.project(project_id)
        return candidates(self.project_dir(project_id), self.project_spec(project_id), chapter, index)

    # --- state -----------------------------------------------------------------

    def _with_state(self, e: dict) -> dict:
        job = self.q("select id, state, not_before from jobs where target = ? and kind = 'analyze' "
                     "order by id desc limit 1", (e["id"],))
        if not job:
            state = "not_analysed"
        else:
            state = {"queued": "scheduled" if job[0]["not_before"] > time.time() else "queued",
                     "running": "analysing", "paused": "paused", "done": "ready", "failed": "failed",
                     "cancelled": "not_analysed"}[job[0]["state"]]
        copying = self.q("select id, state from jobs where target = ? and kind = 'copy' order by id desc limit 1", (e["id"],))
        copies = self.footage.copies_folder(e["id"])
        return {**e, "analysis": state, "job": job[0]["id"] if job else None,
                "copy_job": copying[0]["id"] if copying and copying[0]["state"] in ("queued", "running", "paused", "failed")
                else None, "copies": str(copies) if copies else None,
                "sources": len(self.q("select id from sources where event_id = ?", (e["id"],)))}


def _jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]


def default_library(cfg: Config) -> Path:
    return Path(os.environ.get("SIMPLECUT_LIBRARY") or getattr(cfg, "library_dir", None) or DEFAULT_LIBRARY)
