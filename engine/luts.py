"""Camera LUTs: the tables that turn a camera's flat "log" picture into normal color.

The person adds .cube (or .3dl) files once; they're copied to <library>/luts/. Each event says which LUT each of its
cameras uses, or a single video. Ingest bakes it into the preview, so the AI, face matching and the player all see real
color, and the export applies the same file to the originals. A changed choice redoes only the videos it touches.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from spike import ff
from spike.files import read_text, write_text
from spike.links import real
from spike.ingest import MediaFile, assign_luts, find_media, lut_filter, probe_file

KINDS = (".cube", ".3dl")
MOST = 30 << 20
LOOK_AT = 80  # videos read to find out which cameras they're from; a card can hold thousands


class Luts:
    def __init__(self, lib):
        self.lib = lib
        self.dir = lib.root / "luts"

    # --- the files --------------------------------------------------------------------

    def _index(self) -> dict:
        f = self.dir / "index.json"
        return json.loads(read_text(f)) if f.exists() else {}

    def list(self) -> list[dict]:
        used = self._used()
        return sorted(({"id": k, "name": v["name"], "path": str(self.dir / k), "events": used.get(k, 0)}
                       for k, v in self._index().items() if (self.dir / k).exists()), key=lambda x: x["name"].lower())

    def path(self, lut: str) -> Path:
        if lut not in self._index() or not (self.dir / lut).exists():
            raise KeyError(lut)
        return self.dir / lut

    def add(self, paths: list[str]) -> list[dict]:
        from engine.library import LibraryError
        index, out = self._index(), []
        self.dir.mkdir(exist_ok=True)
        for p in map(Path, paths):
            if p.suffix.lower() not in KINDS:
                raise LibraryError(f"{p.name} isn't a LUT SimpleCut can read. It needs a .cube or .3dl file")
            if not p.is_file() or p.stat().st_size > MOST:
                raise LibraryError(f"{p.name} can't be read")
            sha = hashlib.sha256(p.read_bytes()).hexdigest()[:10]
            have = next((k for k in index if k.startswith(sha)), None)
            if not have:
                have = f"{sha}{p.suffix.lower()}"
                shutil.copyfile(p, self.dir / have)
                try:  # ffmpeg is what will use it
                    ff.ffmpeg("-f", "lavfi", "-i", "color=gray:s=16x16", "-frames:v", "1", "-vf",
                              lut_filter(self.dir / have), "-f", "null", "-")
                except ff.FFmpegError:
                    (self.dir / have).unlink()
                    raise LibraryError(f"{p.name} isn't a 3D LUT, or it's damaged") from None
                index[have] = {"name": p.stem, "added": time.time()}
            out.append({"id": have, "name": index[have]["name"], "path": str(self.dir / have)})
        write_text(self.dir / "index.json", json.dumps(index, indent=1))
        return out

    def remove(self, lut: str) -> None:
        from engine.library import LibraryError
        self.path(lut)
        if self._used().get(lut):
            raise LibraryError("an event uses this LUT; choose another one there first")
        index = self._index()
        index.pop(lut)
        write_text(self.dir / "index.json", json.dumps(index, indent=1))
        (self.dir / lut).unlink(missing_ok=True)

    def _used(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.lib.q("select id from events"):
            c = self.choice(e["id"])
            for lut in {*c["cameras"].values(), *c["files"].values()} - {None}:
                out[lut] = out.get(lut, 0) + 1
        return out

    # --- which event uses what -----------------------------------------------------------

    def choice(self, event_id: str) -> dict:
        f = self.lib.event_dir(event_id) / "luts.json"
        return {"cameras": {}, "files": {}, **(json.loads(read_text(f)) if f.exists() else {})}

    def choose(self, event_id: str, cameras: dict[str, str | None] | None = None,
               files: dict[str, str | None] | None = None) -> dict:
        """Say which LUT a camera's videos use, or single videos (by their path): null is none. For a single video,
        "" goes back to what its camera uses."""
        self.lib.event(event_id)
        now = self.choice(event_id)
        for lut in {*(cameras or {}).values(), *(files or {}).values()} - {None, ""}:
            self.path(lut)
        for cam, lut in (cameras or {}).items():
            now["cameras"][cam] = lut
        if files:
            original = self.lib.footage._original(event_id)
            links = self.lib.event_dir(event_id) / "sources"
            inside = {original(r)[0]: r for r in (f.relative_to(links).as_posix() for f in find_media(links)[0])}
            for path, lut in files.items():
                rel = inside.get(path)
                if rel is None:
                    raise KeyError(path)
                if lut == "":
                    now["files"].pop(rel, None)
                else:
                    now["files"][rel] = lut
        write_text(self.lib.event_dir(event_id) / "luts.json", json.dumps(now, indent=1))
        return self.cameras(event_id)

    def for_config(self, event_id: str) -> dict:
        """The event's choice with real paths, for the spike config."""
        c = self.choice(event_id)
        at = lambda lut: str(self.dir / lut) if lut else ""  # noqa: E731
        return {"cameras": {k: at(v) for k, v in c["cameras"].items()}, "files": {k: at(v) for k, v in c["files"].items()}}

    # --- what's in the footage -----------------------------------------------------------

    def look_at(self, paths: list[Path], root: Path | None = None, known: dict[str, MediaFile] | None = None) -> list[MediaFile]:
        """Which camera made each video, read from the files (some of them, when there are very many)."""
        def one(p: Path) -> MediaFile | None:
            base = root or p.parent
            have = (known or {}).get(p.relative_to(base).as_posix())
            if have:
                return have
            try:
                return probe_file(base, p, {}, quick=True)
            except (ff.FFmpegError, OSError):
                return None
        if len(paths) > LOOK_AT:
            paths = [paths[i * len(paths) // LOOK_AT] for i in range(LOOK_AT)]
        with ThreadPoolExecutor(8) as pool:
            return [m for m in pool.map(one, paths) if m and m.duration > 0]

    @staticmethod
    def _rows(files: list[MediaFile], where) -> list[dict]:
        rows = []
        for cam in sorted({m.camera for m in files}):
            mine = [m for m in files if m.camera == cam]
            log = [m for m in mine if m.is_log]
            show = max(log or [m for m in mine if not m.hdr] or mine, key=lambda m: m.duration)
            rows.append({"camera": cam, "videos": len(mine), "log": len(log), "hdr": all(m.hdr for m in mine),
                         "sample": {"path": where(show), "at": round(show.duration / 2, 2)}})
        return rows

    def cameras_of(self, paths: list[str]) -> list[dict]:
        """For videos about to be added: their cameras, and which of them recorded in a log profile."""
        some = [Path(p) for p in paths]
        if len(some) > LOOK_AT:
            some = [some[i * len(some) // LOOK_AT] for i in range(LOOK_AT)]
        with ThreadPoolExecutor(8) as pool:
            found = [(m, str(p)) for p, got in zip(some, pool.map(lambda p: self.look_at([p]), some)) for m in got]
        at = {id(m): p for m, p in found}
        return self._rows([m for m, _ in found], lambda m: at[id(m)])

    def cameras(self, event_id: str) -> dict:
        """The event's cameras and their LUTs, and whether the previews were made with something else."""
        from engine.export import _media
        self.lib.event(event_id)
        d = self.lib.event_dir(event_id)
        links, done = d / "sources", _media(d / "media.jsonl")
        c, original = self.choice(event_id), self.lib.footage._original(event_id)
        files = self.look_at([p for p in find_media(links)[0] if real(p).exists()], links, done)
        rows = self._rows(files, lambda m: original(m.path)[0])
        for r in rows:
            r["lut"] = c["cameras"].get(r["camera"])
            r["chosen"] = r["camera"] in c["cameras"]  # "none" can be a choice too
        want = [MediaFile(**vars(m)) for m in files if m.path in done]
        was = {m.path: m.lut for m in want}
        assign_luts(want, self.for_config(event_id))
        return {"cameras": rows, "videos": {original(r)[0]: lut for r, lut in c["files"].items()},
                "stale": sum(Path(m.lut).name != Path(was[m.path]).name for m in want)}
