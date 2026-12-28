"""An event's videos: adding them (where they are, or copied into the library), taking them out, and how far each
one's analysis is.

Every source is a row in the library and a link in the event's sources folder. A folder is linked as a whole; a
video file is linked inside a folder named after the one it came from (sources/DCIM/GX010042.MP4), so files with the
same name from two cards stay apart. Copying keeps that link's place and the file's times, so nothing that was
analysed before the copy is analysed again.

Originals are never changed or deleted, and neither are library copies: the app moves those to the Trash.
File names and paths are for the local app only; never logged.
"""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import stat
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from spike import links
from spike.files import read_text, write_text
from spike.system import MAC, file_name, replace_file
from spike.describe import DESCRIBED
from spike.ingest import TAKES_PARTIAL, VIDEO_EXTS, find_media

CHUNK = 8 << 20
SPARE = 5_000_000_000  # leave this much free on the library's disk
LOOKS = 8  # files asked about at once: a card or an outside drive can take a while to answer each
STEPS = {"preview": "ingest", "shots": "shots", "sound": "audio", "faces": "faces", "described": "describe"}


class Footage:
    def __init__(self, lib):
        self.lib = lib

    # --- adding ------------------------------------------------------------------

    def add(self, event_id: str, paths: list[str], copy: bool = False) -> None:
        from engine.library import LibraryError
        rows = self.lib.sources(event_id)
        have = {p for s in rows for p in (s["path"], s["original"]) if p}
        todo: list[Path] = []
        given = [Path(raw).expanduser() for raw in paths]
        if not all(p.is_absolute() for p in given):
            raise LibraryError("source paths must be absolute")
        with ThreadPoolExecutor(LOOKS) as pool:
            looked = list(pool.map(_look, given))
        folders = {p for p, is_folder in filter(None, looked) if is_folder}
        for found in looked:
            if not found:
                raise LibraryError("a source path does not exist")
            p = found[0]
            if str(p) in have or any(str(parent) in have for parent in p.parents):
                continue  # already here, or inside a folder that is
            if p == self.lib.root or self.lib.root.resolve() in p.parents:
                raise LibraryError("a source cannot be inside the library")
            if p in folders and (copy or any(p in Path(h).parents for h in have)):
                todo += [f for f in (f.resolve() for f in find_media(p)[0]) if str(f) not in have]
            elif p in folders or p.suffix.lower() in VIDEO_EXTS:
                todo.append(p)
            else:
                raise LibraryError(f"{p.name} isn't a video SimpleCut can read")
        todo = list(dict.fromkeys(todo))
        if copy:
            root = self.lib.root.stat().st_dev
            need = sum(p.stat().st_size for p in todo if p.stat().st_dev != root or not MAC)  # a Mac's same disk: a clone, no space
            if need and need + SPARE > shutil.disk_usage(self.lib.root).free:
                raise LibraryError("there isn't enough free space to copy these videos into the library")
        for p in todo:
            link = self._link_name(event_id, p, p in folders)
            at = self._links(event_id) / link
            at.parent.mkdir(parents=True, exist_ok=True)
            links.link(at, p)
            target = str(self._copies_home(event_id) / link) if copy else None
            self.lib.x("insert into sources (event_id, path, link, added, copy_to) values (?, ?, ?, ?, ?)",
                       (event_id, str(p), link, time.time(), target))

    def _links(self, event_id: str) -> Path:
        return self.lib.event_dir(event_id) / "sources"

    def _link_name(self, event_id: str, p: Path, folder: bool) -> str:
        root = self._links(event_id)

        def free(parent: Path, stem: str, ext: str = "") -> str:
            name, n = stem + ext, 1
            while (parent / name).exists() or links.is_link(parent / name):
                n += 1
                name = f"{stem} {n}{ext}"
            return name

        if folder:
            return free(root, p.name or "source")
        # files from one folder share a folder of links (always a real folder, never a link to the user's own)
        for s in self.lib.sources(event_id):
            if "/" in s["link"] and Path(s["original"] or s["path"]).parent == p.parent:
                home = Path(s["link"]).parent.as_posix()
                break
        else:
            home = free(root, p.parent.name or "videos")
        return f"{home}/{free(root / home, p.stem, p.suffix)}"

    # --- copying -------------------------------------------------------------------

    def copies_folder(self, event_id: str) -> Path | None:
        """Where the event's copies are (or are going), if it has any."""
        home = self.lib.root / "footage"
        for s in self.lib.sources(event_id):
            p = Path(s["copy_to"] or s["path"])
            if home in p.parents:
                return home / p.relative_to(home).parts[0]
        return None

    def _copies_home(self, event_id: str) -> Path:
        if at := self.copies_folder(event_id):
            return at
        name = file_name(self.lib.event(event_id)["name"], "Event")
        out, n = self.lib.root / "footage" / name, 1
        while out.exists() or self.lib.q("select id from sources where substr(copy_to, 1, ?) = ?",
                                         (len(str(out)) + 1, f"{out}{os.sep}")):
            n += 1
            out = self.lib.root / "footage" / f"{name} {n}"
        return out

    def waiting(self, event_id: str) -> list[dict]:
        return [s for s in self.lib.sources(event_id) if s["copy_to"]]

    def keep_in_place(self, event_id: str) -> None:
        """Copying was cancelled: videos not copied yet are used where they are."""
        self.lib.x("update sources set copy_to = null where event_id = ?", (event_id,))

    def copy_waiting(self, event_id: str, tick: Callable[[int, int], None]) -> dict:
        """Copy every waiting video. tick(done bytes, total bytes) may raise to stop; finished files are kept."""
        from engine.library import LibraryError
        done = copied = 0
        gone: set[int] = set()
        while todo := [s for s in self.waiting(event_id) if s["id"] not in gone]:  # re-read: more may be added meanwhile
            s = todo[0]
            src, dst = Path(s["path"]), Path(s["copy_to"])
            sizes = [Path(x["path"]).stat().st_size if Path(x["path"]).exists() else 0 for x in todo]
            total = done + sum(sizes)
            if not src.exists():
                gone.add(s["id"])
                continue
            copy_file(src, dst, lambda n: tick(done + n, total))
            at = self._links(event_id) / s["link"]
            links.unlink(at)
            links.link(at, dst)
            self.lib.x("update sources set path = ?, original = ?, copy_to = null where id = ?",
                       (str(dst), str(src), s["id"]))
            done += sizes[0]
            copied += 1
        if gone:
            raise LibraryError(f"{len(gone)} video{'s are' if len(gone) > 1 else ' is'} not there to copy. "
                               "Reconnect the card or drive, then retry")
        return {"files": copied, "mb": done // 1_000_000}

    # --- taking out -------------------------------------------------------------------

    def unlink(self, event_id: str, source: dict) -> None:
        at = self._links(event_id) / source["link"]
        links.unlink(at)
        self.lib.x("delete from sources where id = ?", (source["id"],))

    def remove(self, event_id: str, paths: list[str]) -> list[str]:
        """Take videos out of the event, with what the analysis found in them. Returns the library copies that are
        no longer used, for the app to move to the Trash; footage used in place isn't touched."""
        from engine.library import LibraryError
        if self.lib.q("select id from jobs where target = ? and state = 'running'", (event_id,)):
            raise LibraryError("the event is being worked on; pause or cancel that first")
        d = self.lib.event_dir(event_id)
        takes = self.lib._takes(d)
        films = self.films_using(event_id)
        wanted, rels, out_takes = set(paths), set(), set()
        original = self._original(event_id)
        for t in takes:  # a recording the camera split goes as a whole
            parts = [p["path"] for p in t["parts"]]
            if any(original(p)[0] in wanted for p in parts):
                if films.get(t["id"]):
                    raise LibraryError(f"“{films[t['id']][0]}” uses {Path(parts[0]).name}; take it out of that film first")
                out_takes.add(t["id"])
                wanted |= {original(p)[0] for p in parts}
        for s in self.lib.sources(event_id):  # a linked folder that loses a video becomes links to the others
            if Path(s["path"]).is_dir() and any(Path(s["path"]) in Path(w).parents for w in wanted):
                self._open_folder(event_id, s)
        trash = []
        home = self.lib.root / "footage"
        for s in self.lib.sources(event_id):
            if s["path"] in wanted:
                rels.add(s["link"])
                self.unlink(event_id, s)
                if home in Path(s["path"]).parents:
                    trash.append(s["path"])
        self._forget(d, out_takes, rels)
        return trash

    def _open_folder(self, event_id: str, s: dict) -> None:
        home = self._links(event_id)
        folder = links.real(home / s["link"])
        found = [f.relative_to(folder) for f in find_media(folder)[0]]
        self.unlink(event_id, s)
        for rel in found:
            link = Path(s["link"]) / rel  # the same place as before, so caches and markers still fit
            (home / link).parent.mkdir(parents=True, exist_ok=True)
            links.link(home / link, Path(s["path"]) / rel)
            self.lib.x("insert into sources (event_id, path, link, added) values (?, ?, ?, ?)",
                       (event_id, str(Path(s["path"]) / rel), link.as_posix(), s["added"]))

    @staticmethod
    def _forget(d: Path, takes: set[str], rels: set[str]) -> None:
        if not takes:
            return
        kept = [t for t in json.loads(read_text(d / "takes.json")) if t["id"] not in takes]
        write_text(d / "takes.json", json.dumps(kept, indent=1))

        def take_of(r: dict) -> str:
            return r.get("take") or r.get("segment") or r["id"].split(".")[0]

        for name in ("shots.jsonl", "catalog.jsonl", "audio.jsonl", "faces.jsonl"):
            f = d / name
            if f.exists():
                rows = [ln for ln in read_text(f).splitlines() if ln.strip() and take_of(json.loads(ln)) not in takes]
                write_text(f, "".join(ln + "\n" for ln in rows))
        if (d / "media.jsonl").exists():
            rows = [ln for ln in read_text(d / "media.jsonl").splitlines()
                    if ln.strip() and json.loads(ln).get("path") not in rels]
            write_text(d / "media.jsonl", "".join(ln + "\n" for ln in rows))
        if (d / "clusters.json").exists():
            out = []
            for c in json.loads(read_text(d / "clusters.json")):
                c["faces"] = [x for x in c["faces"] if x.split(".")[0] not in takes]
                c["segments"] = [x for x in c["segments"] if x.split(".")[0] not in takes]
                if c["faces"]:
                    out.append(c)
            write_text(d / "clusters.json", json.dumps(out, indent=1))

    # --- the event page -----------------------------------------------------------------

    def films_using(self, event_id: str) -> dict[str, list[str]]:
        """Recording id -> the films whose cut uses it."""
        used: dict[str, list[str]] = {}
        for r in self.lib.q("select p.id, p.title from projects p join project_events pe on pe.project_id = p.id "
                            "where pe.event_id = ? order by p.created", (event_id,)):
            plan = self.lib.plan(r["id"])
            if not plan:
                continue
            events = self.lib.project(r["id"])["events"]
            prefix = self.lib.take_prefix(len(events), events.index(event_id))
            for ch in plan["chapters"]:
                for sl in ch["slots"]:
                    take = sl.get("take") or ""
                    if take.startswith(prefix) and r["title"] not in used.setdefault(take[len(prefix):], []):
                        used[take[len(prefix):]].append(r["title"])
        return used

    def _original(self, event_id: str) -> Callable[[str], tuple[str, dict | None]]:
        """A path under the sources folder as the user knows it, and its source."""
        srcs = {s["link"]: s for s in self.lib.sources(event_id)}

        def original(rel: str) -> tuple[str, dict | None]:
            for link in (rel, *(p.as_posix() for p in Path(rel).parents)):
                if s := srcs.get(link):
                    rest = rel[len(link):].lstrip("/")
                    return (str(Path(s["path"]) / rest) if rest else s["path"]), s
            return rel, None

        return original

    def files(self, event_id: str) -> dict:
        """Every video: the recordings the analysis knows, then the files it hasn't reached ("new_files"). Each has its
        steps ("done", "working", "waiting", "failed", "off"), and a recording says which parts can't be used and why.
        Nothing is called unusable before it has been looked at."""
        d = self.lib.event_dir(event_id)
        root = d / "sources"
        original = self._original(event_id)

        def file_row(rel: str) -> dict:
            path, s = original(rel)
            p = Path(path)
            return {"name": p.name, "path": path, "source": s["id"] if s else None, "online": p.exists(),
                    "bytes": p.stat().st_size if p.exists() else None, "copying": bool(s and s["copy_to"])}

        status = Progress(self.lib, event_id)
        films = self.films_using(event_id)
        recordings, held = [], set()
        for t in status.takes:
            parts = [p["path"] for p in t.get("parts", [])]
            held.update(parts)
            proxy = d / t["proxy"] if t.get("proxy") else None
            recordings.append({"id": t["id"], "camera": t.get("camera"), "created": t.get("created"),
                               "duration": t["duration"], "orientation": t.get("orientation"),
                               "proxy": str(proxy.resolve()) if proxy and proxy.exists() else None,
                               "files": [file_row(p) for p in parts], "films": films.get(t["id"], []),
                               **status.of(t)})
        bad = d / "unreadable.json"
        unreadable = set(json.loads(read_text(bad))) if bad.exists() else set()
        found = {f.relative_to(root).as_posix() for f in find_media(root)[0]}
        new = [{**file_row(r), "unreadable": r in unreadable} for r in sorted(found - held)]
        offline = [{"id": s["id"], "path": s["path"]} for s in self.lib.sources(event_id) if not Path(s["path"]).exists()]
        return {"recordings": recordings, "new_files": new, "offline_sources": offline}


class Progress:
    """How far each of an event's recordings is, from its latest analysis and the files each stage leaves behind."""

    def __init__(self, lib, event_id: str):
        from engine.library import _jsonl
        d = self.dir = lib.event_dir(event_id)
        job = lib.q("select state, started, stages from jobs where target = ? and kind = 'analyze' order by id desc limit 1",
                    (event_id,))
        # a run that hasn't begun leaves the last results standing
        stages = json.loads(job[0]["stages"]) if job and job[0]["started"] and job[0]["state"] != "done" else []
        self.stage = {s["name"]: s["state"] for s in stages}
        self.off = {s["name"] for s in json.loads(job[0]["stages"]) if "skipped" in (s.get("summary") or {})} if job else set()
        partial = d / TAKES_PARTIAL
        fresh = self.stage.get("ingest", "done") != "done" and partial.exists()
        self.takes = json.loads(read_text(partial)) if fresh else lib._takes(d)
        self.segs: dict[str, list[dict]] = {}
        if self._settled("shots"):
            for s in _jsonl(d / "shots.jsonl"):
                self.segs.setdefault(s["take"], []).append(s)
        self.cat = {r["id"]: r for r in _jsonl(d / "catalog.jsonl")} if self._settled("describe") else {}
        seen = d / DESCRIBED
        self.described = set(self.cat) or (
            set(read_text(seen).split()) if self.stage.get("shots") == "done" and seen.exists() else set())
        faces = d / "faces-done.json"
        self.faces = set(json.loads(read_text(faces))) if not self._settled("faces") and faces.exists() else set()
        self.first: dict[str, str] = {}  # the recording each running stage is on
        for t in self.takes:
            for step, stage in STEPS.items():
                if self.stage.get(stage) == "running" and not self._has(step, t):
                    self.first.setdefault(step, t["id"])

    def _settled(self, stage: str) -> bool:
        return self.stage.get(stage, "done") == "done"

    def _has(self, step: str, t: dict) -> bool:
        """Whether a stage that isn't finished has already done this recording."""
        kept = [s["id"] for s in self.segs.get(t["id"], []) if not s.get("junk")]
        match step:
            case "preview":
                return bool(t.get("proxy")) and (self.dir / t["proxy"]).exists()
            case "shots":
                return (self.dir / "cache" / "shots" / f"{t['key']}.json").exists()
            case "sound":
                return (self.dir / "cache" / "audio" / f"{self._sound_key(t)}.json").exists()
            case "faces":
                return t["id"] in self.segs and all(s in self.faces for s in kept)
            case _:
                return t["id"] in self.segs and all(s in self.described for s in kept)

    @staticmethod
    def _sound_key(t: dict) -> str:
        from types import SimpleNamespace

        from spike.audio import ASTTagger, take_key
        return take_key(SimpleNamespace(key=t["key"]), ASTTagger.MODEL, "faster-whisper-small-en")

    def of(self, t: dict) -> dict:
        segs = self.segs.get(t["id"], [])
        steps = {}
        for step, stage in STEPS.items():
            if stage in self.off:
                steps[step] = "off"
            elif self._settled(stage):  # cleared previews are still "done": playing the film makes them again
                looked = any(x["id"] in self.cat or x.get("junk") for x in segs) if step == "described" else segs
                steps[step] = "done" if looked or step == "preview" else "waiting"
            elif self._has(step, t):
                steps[step] = "done"
            else:
                steps[step] = "working" if self.first.get(step) == t["id"] else "waiting"
        kept = [s for s in segs if not s.get("junk")]
        problems, errors = [], Counter()
        for s in segs:
            r = self.cat.get(s["id"])
            desc = (r or {}).get("desc")
            reason = s.get("junk") or ((desc.get("quality_issue") or "other") if desc and not desc.get("usable", True) else None)
            if reason:
                problems.append({"start": s["start"], "end": s["end"], "reason": reason})
            elif self.cat and not desc:
                errors[(r or {}).get("error") or "it was skipped"] += 1
        if errors:
            steps["described"] = "failed"
        return {"segments": len(segs), "unusable": len(problems), "problems": problems, "steps": steps,
                "described": sum(s["id"] in self.described for s in kept), "to_describe": len(kept),
                "error": errors.most_common(1)[0][0] if errors else None}


def _look(p: Path) -> tuple[Path, bool] | None:
    """Where a path really is and whether it's a folder, or None when nothing is there."""
    try:
        return p.resolve(), stat.S_ISDIR(p.stat().st_mode)
    except OSError:
        return None


def copy_file(src: Path, dst: Path, tick: Callable[[int], None]) -> None:
    """Copy a file with its times. Instant on the same disk (an APFS clone); otherwise in chunks, so it can stop."""
    st = src.stat()
    tick(0)
    if dst.exists() and dst.stat().st_size == st.st_size:
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.part")
    tmp.unlink(missing_ok=True)
    try:
        if not _clone(src, tmp):
            done = 0
            with src.open("rb") as a, tmp.open("wb") as b:
                while block := a.read(CHUNK):
                    b.write(block)
                    done += len(block)
                    tick(done)
                b.flush()
                os.fsync(b.fileno())
            if tmp.stat().st_size != st.st_size:
                raise OSError("the copy is incomplete")
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        replace_file(tmp, dst)
    finally:
        tmp.unlink(missing_ok=True)


def _clone(src: Path, dst: Path) -> bool:
    if not MAC:
        return False
    try:
        return ctypes.CDLL(None).clonefile(os.fsencode(src), os.fsencode(dst), 0) == 0
    except (AttributeError, OSError):
        return False
