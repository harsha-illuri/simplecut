"""The music library and each project's music.

Tracks are the user's own files (or royalty-free downloads they add); the library keeps where they are, their
tags, license, length, tempo, mood and beats. A project's music is `music.json` in its workspace:
    {"mode": "one" | "chapters", "tracks": {"*" | chapter name: track id}, "level": 0.3, "end_on_music": bool,
     "chosen": "suggested" | "you"}
Until the user picks, the project follows the suggestion (spike.music.suggest), so a new track in the library
or a longer cut can change it.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from spike.files import read_text, write_text
from engine import titles
from spike import music as m
from spike.plan import film_seconds
from spike.system import replace

SCHEMA = """
create table if not exists music (
    id text primary key, path text not null unique, title text not null, artist text not null default '',
    license text, duration real not null, bpm real, loudness real, mood text, beats text,
    state text not null default 'new', added real not null);
"""
FIELDS = ("id", "path", "title", "artist", "license", "duration", "bpm", "loudness", "mood", "state", "added")


SEARCH_DAYS = 1  # a typed search is kept this long, so asking again costs no Openverse quota
SHELF_DAYS = 7  # shelves, related songs and missing pictures

# settings that belong to the mix, not to the choice of music
MIX_KEYS = ("level", "end_on_music", "natural", "duck", "snap")

class MusicError(ValueError):
    pass


class Music:
    def __init__(self, lib):
        self.lib = lib
        self._openverse = None
        lib.db.executescript(SCHEMA)

    # --- the library ------------------------------------------------------------

    def tracks(self, ready_only: bool = False) -> list[dict]:
        rows = self.lib.q("select * from music order by title collate nocase")
        out = [{k: r[k] for k in FIELDS} | {"missing": not Path(r["path"]).exists()} for r in rows]
        return [t for t in out if t["state"] == "ready" and not t["missing"]] if ready_only else out

    def track(self, track_id: str) -> dict:
        rows = self.lib.q("select * from music where id = ?", (track_id,))
        if not rows:
            raise KeyError(track_id)
        return {k: rows[0][k] for k in FIELDS} | {"missing": not Path(rows[0]["path"]).exists()}

    def add(self, paths: list[str]) -> list[dict]:
        """Add audio files, or every audio file in a folder. Returns the tracks added (new ones need analysing)."""
        files = []
        for raw in paths:
            p = Path(raw).expanduser()
            if not p.is_absolute() or not p.exists():
                raise MusicError("music paths must be absolute and exist")
            files += m.find_tracks([p.resolve()])
        if not files:
            raise MusicError("no audio files there")
        have = {r["path"] for r in self.lib.q("select path from music")}
        added = []
        for f in files:
            if str(f) in have:
                continue
            try:
                tags = m.read_tags(f)
            except Exception:  # unreadable: skip it
                continue
            tid = uuid.uuid4().hex[:10]
            self.lib.x("insert into music (id, path, title, artist, license, duration, added) values (?, ?, ?, ?, ?, ?, ?)",
                       (tid, str(f), tags["title"], tags["artist"], tags["license"], tags["duration"], time.time()))
            added.append(self.track(tid))
        return added

    # --- found online (engine/openverse.py) ---------------------------------------------

    @property
    def openverse(self):
        """This library's Openverse connection: credentials and token in memory only."""
        if self._openverse is None:
            import os

            from engine.openverse import Openverse
            fake = None
            if os.environ.get("SIMPLECUT_OPENVERSE_FAKE") == "1":  # the app's UI tests: never the real service
                from engine import openverse_fake
                fake = openverse_fake.transport()
            self._openverse = Openverse(fake)
        return self._openverse

    def online_folder(self) -> Path:
        return self.lib.root / "music" / "online"

    def _online_on(self) -> None:
        if not self.lib.settings.get("music", "online"):
            raise MusicError("Finding music online is off. Turn it on in Settings › Music.")

    def online_status(self, transport=None) -> dict:
        """{on, connected, searches_left, limit_reached_until, verified}. Asks Openverse nothing while off."""
        on = bool(self.lib.settings.get("music", "online"))
        return {"on": on, **self.openverse.status(transport, ask=on)}

    def set_online_credentials(self, client_id: str | None, client_secret: str | None) -> None:
        """The app hands over the Keychain's Openverse key at start (None clears it). Kept in memory only."""
        from engine.openverse import OnlineError
        try:
            self.openverse.set_credentials(client_id, client_secret)
        except OnlineError as e:
            raise MusicError(str(e)) from None

    def register_online(self, email: str, transport=None) -> dict:
        """Connect Openverse: register SimpleCut with the user's email (sent only here). Returns the client id
        and secret for the app's Keychain; the engine starts using them at once."""
        from engine.openverse import OnlineError
        self._online_on()
        try:
            return self.openverse.register(email, transport=transport)
        except OnlineError as e:
            raise MusicError(str(e)) from None

    def _cached(self, kind: str, key: str, ttl_days: float, fetch) -> list[dict]:
        """Openverse results kept on disk (search results only: never a key), so asking again costs no quota.
        When Openverse can't answer, an expired copy is better than nothing."""
        import hashlib
        from engine.openverse import OnlineError
        folder = self.online_folder() / "cache"
        f = folder / f"{kind}-{hashlib.sha256(key.encode()).hexdigest()[:20]}.json"
        saved = None
        if f.exists():
            try:
                saved = json.loads(read_text(f))
            except ValueError:
                saved = None
        if saved and time.time() - saved.get("at", 0) < ttl_days * 86400:
            return saved["results"]
        try:
            results = fetch()
        except OnlineError as e:
            if saved:
                return saved["results"]
            raise MusicError(str(e)) from None
        results = [{k: v for k, v in r.items() if k != "track"} for r in results]
        folder.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f"{f.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_text(json.dumps({"at": time.time(), "results": results}), encoding="utf-8")
        replace(tmp, f)
        return results

    def _marked(self, found: list[dict], instrumental: bool = False) -> list[dict]:
        """Each song with the library track it already is (or None); without songs that have singing when
        `instrumental` asks for that."""
        have = {Path(r["path"]).name: r["id"] for r in self.lib.q("select id, path from music")}
        out = []
        for f in found:
            if instrumental and f.get("instrumental") is False:
                continue
            f = dict(f)
            f.setdefault("thumbnail", None)
            f.setdefault("instrumental", None)
            f.setdefault("tags", [])
            f["track"] = next((tid for name, tid in have.items() if f"({f['id'][:8]})" in name), None)
            out.append(f)
        return out

    def search_online(self, query: str, instrumental: bool = False, transport=None) -> list[dict]:
        """Openverse songs for these words, each with the library track it already is (or None). The same
        words again within a day come from the cache."""
        self._online_on()
        q = " ".join(query.split())[:200]
        if not q:
            return []
        found = self._cached("search", q.lower(), SEARCH_DAYS, lambda: self.openverse.search(q, transport=transport))
        return self._marked(found, instrumental)

    def related_online(self, openverse_id: str, instrumental: bool = False, transport=None) -> list[dict]:
        """Songs like this one (Openverse doesn't count these as searches), kept for a week."""
        from engine.openverse import ID_RE
        if not ID_RE.match(openverse_id):
            raise KeyError(openverse_id)
        self._online_on()
        found = self._cached("related", openverse_id, SHELF_DAYS,
                             lambda: self.openverse.related(openverse_id, transport=transport))
        return self._marked(found, instrumental)

    def film_text(self, project_id: str) -> str:
        """A project's own words, for picking its shelves here on the Mac: title, brief, story, events' names
        and notes. Never sent anywhere."""
        p = self.lib.project(project_id)
        parts = [p.get("title") or "", p.get("brief") or ""]
        for eid in p["events"]:
            try:
                e = self.lib.event(eid)
            except KeyError:
                continue
            parts += [e.get("name") or "", e.get("note") or ""]
        try:
            spec = self.lib.project_spec(project_id)
            parts += [spec.tone, spec.notes, *spec.must_include]
            parts += [f"{c.get('name', '')} {c.get('hint', '')}" for c in spec.chapters]
        except (OSError, ValueError, TypeError):
            pass
        return "\n".join(str(x) for x in parts if x)

    def online_shelves(self, project_id: str | None = None, instrumental: bool = False, today=None,
                       transport=None) -> list[dict]:
        """The browser's shelves: this season, three moods and, for a film, up to two of its themes. Each is one
        fixed search kept for a week; empty shelves are left out. [{key, kind, title, songs}]"""
        from datetime import date
        from engine import shelves as sh
        self._online_on()
        text = self.film_text(project_id) if project_id else ""
        s_title, s_query = sh.season(today or date.today())
        plan = [("season", "season", s_title, s_query)] + [(k, "mood", t, q) for k, t, q in sh.MOODS]
        plan += [(f"film_{k}", "film", t, q) for k, t, q in sh.themes(text)]
        out, seen, queries, error = [], set(), set(), None
        for key, kind, title, query in plan:
            if query in queries:
                continue
            queries.add(query)
            try:
                found = self._cached("shelf", query, SHELF_DAYS,
                                     lambda q=query: self.openverse.search(q, transport=transport))
            except MusicError as e:
                error = error or e
                continue
            songs = [s for s in self._marked(found, instrumental) if s["id"] not in seen]
            seen |= {s["id"] for s in songs}
            if songs:
                out.append({"key": key, "kind": kind, "title": title, "songs": songs})
        if not out and error:
            raise error
        return out

    def online_thumb(self, openverse_id: str, transport=None) -> tuple[bytes, str]:
        """A song's cover picture and its media type: fetched from Openverse once, then from disk."""
        from engine.openverse import ID_RE, OnlineError, image_type
        if not ID_RE.match(openverse_id):
            raise KeyError(openverse_id)
        self._online_on()
        folder = self.online_folder() / "thumbs"
        f, none = folder / openverse_id, folder / f"{openverse_id}.none"
        if f.exists():
            data = f.read_bytes()
            if image_type(data):
                return data, image_type(data)
        if none.exists() and time.time() - none.stat().st_mtime < SHELF_DAYS * 86400:
            raise KeyError(openverse_id)
        try:
            data = self.openverse.thumb(openverse_id, transport=transport)
        except OnlineError as e:
            raise MusicError(str(e)) from None
        folder.mkdir(parents=True, exist_ok=True)
        if data is None:
            none.touch()
            raise KeyError(openverse_id)
        tmp = f.with_name(f"{f.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp.write_bytes(data)
        replace(tmp, f)
        none.unlink(missing_ok=True)
        return data, image_type(data)

    def add_online(self, openverse_id: str, transport=None) -> dict:
        """Download an Openverse song into the library, with its title, artist and license from Openverse."""
        from engine import openverse

        self._online_on()
        try:
            path, song = self.openverse.download(openverse_id, self.online_folder(), transport=transport)
        except openverse.OnlineError as e:
            raise MusicError(str(e)) from None
        rows = self.lib.q("select id from music where path = ?", (str(path.resolve()),))
        if rows:
            return self.track(rows[0]["id"])
        added = self.add([str(path)])
        if not added:
            path.unlink(missing_ok=True)
            raise MusicError("The downloaded file isn't audio SimpleCut can read.")
        tid = added[0]["id"]
        self.lib.x("update music set title = ?, artist = ?, license = ? where id = ?",
                   (song["title"], song["artist"], song["license"], tid))
        return self.track(tid)

    def update(self, track_id: str, title: str | None = None, license: str | None = None) -> dict:
        self.track(track_id)
        if title is not None and title.strip():
            self.lib.x("update music set title = ? where id = ?", (title.strip(), track_id))
        if license is not None:
            self.lib.x("update music set license = ? where id = ?", (license.strip() or None, track_id))
        return self.track(track_id)

    def delete(self, track_id: str) -> None:
        self.track(track_id)
        self.lib.x("delete from music where id = ?", (track_id,))

    # --- watched folders (Settings > Music) -----------------------------------------

    def folders(self) -> list[dict]:
        tracks = self.tracks()
        out = []
        for f in self.lib.settings.get("music", "folders"):
            inside = [t for t in tracks if Path(f) in Path(t["path"]).parents]
            out.append({"path": f, "connected": Path(f).is_dir(), "tracks": len(inside)})
        return out

    def watch(self, folder: str) -> None:
        folders = self.lib.settings.get("music", "folders")
        if folder not in folders:
            self.lib.settings.update({"music": {"folders": folders + [folder]}})

    def rescan(self, folder: str | None = None) -> list[dict]:
        """Add songs that appeared in the watched folders (or one of them) since they were last read."""
        added = []
        for f in [folder] if folder else self.lib.settings.get("music", "folders"):
            if Path(f).is_dir():
                try:
                    added += self.add([f])
                except MusicError:  # no audio files there (any more)
                    pass
        return added

    def used(self) -> set[str]:
        """Track ids any project's music uses."""
        out: set[str] = set()
        for f in (self.lib.root / "projects").glob("*/music.json"):
            try:
                out |= {t for t in json.loads(read_text(f)).get("tracks", {}).values() if t}
            except (ValueError, AttributeError):
                pass
        return out

    def unwatch(self, folder: str) -> int:
        """Stop watching a folder; its songs go too, except those a film uses. Returns how many went."""
        folders = self.lib.settings.get("music", "folders")
        if folder not in folders:
            raise KeyError(folder)
        self.lib.settings.update({"music": {"folders": [f for f in folders if f != folder]}})
        used = self.used()
        gone = 0
        for t in self.tracks():
            if Path(folder) in Path(t["path"]).parents and t["id"] not in used:
                self.lib.x("delete from music where id = ?", (t["id"],))
                gone += 1
        return gone

    def pending(self) -> list[dict]:
        return [t for t in self.tracks() if t["state"] == "new" and not t["missing"]]

    def analyse(self, track_id: str, tracker: str) -> dict:
        t = self.track(track_id)
        try:
            a = m.analyse(Path(t["path"]), tracker, self.lib.base.models_dir)
        except Exception:
            self.lib.x("update music set state = 'failed' where id = ?", (track_id,))
            raise
        self.lib.x("update music set bpm = ?, loudness = ?, mood = ?, beats = ?, state = 'ready' where id = ?",
                   (a["bpm"], a["loudness"], a["mood"], json.dumps(a["beats"]), track_id))
        return self.track(track_id)

    def beats(self, track_id: str) -> list[float]:
        rows = self.lib.q("select beats from music where id = ?", (track_id,))
        return json.loads(rows[0]["beats"]) if rows and rows[0]["beats"] else []

    # --- a project's music ------------------------------------------------------

    def chapters(self, project_id: str) -> list[tuple[str, float]]:
        """(chapter, seconds): from the cut if there is one, else the story's targets."""
        plan = self.lib.plan(project_id)
        if plan:
            out: list[tuple[str, float]] = []
            for c in plan["chapters"]:
                secs = sum(film_seconds(s) + titles.before(s) for s in c["slots"])
                if out and out[-1][0] == c["name"]:  # a chapter split by days is still one chapter here
                    out[-1] = (c["name"], out[-1][1] + secs)
                else:
                    out.append((c["name"], secs))
            return out
        spec = self.lib.project_spec(project_id)
        runtime = (spec.min_minutes + spec.max_minutes) * 30
        if not spec.chapters:
            return [("Film", runtime)]
        even = runtime / len(spec.chapters)
        return [(c["name"], float(c.get("seconds") or even)) for c in spec.chapters]

    def _file(self, project_id: str) -> Path:
        return self.lib.project_dir(project_id) / "music.json"

    def project_music(self, project_id: str) -> dict:
        """What plays under the film: the settings (saved, or the suggestion), why, and where each track plays."""
        chapters = self.chapters(project_id)
        tracks = {t["id"]: t for t in self.tracks(ready_only=True)}
        tone = self.lib.project_spec(project_id).tone
        pool = list(tracks.values())
        if self.lib.settings.get("music", "licensed_only"):
            pool = [t for t in pool if t["license"]]
        suggested, why = m.suggest(chapters, pool, tone)
        f = self._file(project_id)
        saved = json.loads(read_text(f)) if f.exists() else None
        film = self.lib.settings.get("film")
        # the mix is the user's whether or not the music is: it survives "use my suggestion"
        mix = {"level": film["music_level"], "end_on_music": film["end_on_music"], "natural": 1.0,
               "duck": film["duck"], "snap": True}
        mix = mix | {k: v for k, v in (saved or {}).items() if k in MIX_KEYS}
        if saved and saved.get("chosen") == "you":
            settings = saved | mix
            why = "Your choice."
        else:
            settings = suggested | mix | {"chosen": "suggested"}
        settings = {"mode": "one", "tracks": {}} | settings
        pieces = m.pieces(chapters, settings, tracks, settings["end_on_music"])
        # chapter -> track as a list too: dictionary keys are chapter names, which clients may not keep verbatim
        assignments = ([{"chapter": n, "track": settings["tracks"].get("*")} for n, _ in chapters]
                       if settings["mode"] == "one" else
                       [{"chapter": n, "track": settings["tracks"].get(n)} for n, _ in chapters])
        return {"settings": settings, "why": why, "assignments": assignments, "chapters": [{"name": n, "seconds": round(s, 1)} for n, s in chapters],
                "pieces": pieces, "runtime": round(sum(s for _, s in chapters), 1),
                "ready": bool(pieces), "analysing": len(self.pending())}

    def set_project_music(self, project_id: str, mode: str | None = None, tracks: dict | None = None,
                          level: float | None = None, end_on_music: bool | None = None,
                          natural: float | None = None, duck: str | None = None, snap: bool | None = None) -> dict:
        """Save the user's choices. Picking a track or mode makes the music theirs; level and ending alone don't."""
        now = self.project_music(project_id)["settings"]
        out = dict(now)
        if mode is not None:
            if mode not in ("one", "chapters"):
                raise MusicError("mode is one or chapters")
            out["mode"] = mode
            out["chosen"] = "you"
            if mode == "chapters" and now["mode"] == "one":  # start from the one track everywhere
                one = now["tracks"].get("*")
                out["tracks"] = {n: one for n, _ in self.chapters(project_id)} if one else {}
            if mode == "one" and now["mode"] == "chapters":
                first = next(iter(now["tracks"].values()), None)
                out["tracks"] = {"*": first} if first else {}
        if tracks is not None:
            for tid in tracks.values():
                if tid is not None:
                    self.track(tid)
            out["tracks"] = {**out["tracks"], **{k: v for k, v in tracks.items() if v}}
            out["tracks"] = {k: v for k, v in out["tracks"].items() if tracks.get(k, v)}
            out["chosen"] = "you"
        if level is not None:
            out["level"] = max(0.0, min(1.0, float(level)))
        if end_on_music is not None:
            out["end_on_music"] = bool(end_on_music)
        if natural is not None:
            out["natural"] = max(0.0, min(1.0, float(natural)))
        if duck is not None:
            from engine.settings import DUCK
            if duck not in DUCK:
                raise MusicError("duck is off, a_little or a_lot")
            out["duck"] = duck
        if snap is not None:
            out["snap"] = bool(snap)
        write_text(self._file(project_id), json.dumps(out, indent=1))
        return self.project_music(project_id)

    def use_suggestion(self, project_id: str) -> dict:
        f = self._file(project_id)
        if f.exists():
            saved = json.loads(read_text(f))
            write_text(f, json.dumps({k: v for k, v in saved.items() if k in MIX_KEYS} | {"chosen": "suggested"}))
        return self.project_music(project_id)

    def _bed_pieces(self, project_id: str, extra: float):
        pm = self.project_music(project_id)
        if not pm["ready"]:
            raise MusicError("choose music for the film first")
        pieces = pm["pieces"]
        pieces[-1]["length"] += extra
        if pm["settings"]["end_on_music"]:
            pieces[-1]["offset"] = max(0.0, pieces[-1]["offset"] - extra)
        tracks = {i: self.track(i) for i in {p["track"] for p in pieces}}
        return pm, pieces, tracks

    def bed(self, project_id: str, out: Path, extra: float = 15.0):
        """Build the project's music bed (a WAV as long as the film plus `extra`) and its beats."""
        pm, pieces, tracks = self._bed_pieces(project_id, extra)
        m.build_bed(pieces, {i: Path(t["path"]) for i, t in tracks.items()}, out,
                    xfade=self.lib.settings.get("film", "crossfade_s"))
        beats = m.bed_beats(pieces, {i: self.beats(i) for i in tracks}, {i: t["duration"] for i, t in tracks.items()})
        return beats, pm

    def bed_beats(self, project_id: str, extra: float = 15.0):
        """The beats `bed` would give, and the bed's length, without building it."""
        pm, pieces, tracks = self._bed_pieces(project_id, extra)
        beats = m.bed_beats(pieces, {i: self.beats(i) for i in tracks}, {i: t["duration"] for i, t in tracks.items()})
        return beats, max(p["at"] + p["length"] for p in pieces)
