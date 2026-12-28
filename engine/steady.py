"""Steadying a shaky clip, with vid.stab through ffmpeg. The preview is a steadied copy of the clip's seconds, made from
its proxy when the person asks for it; the export steadies the same seconds of the original.
"""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from spike.files import read_text
from spike import ff
from spike.ingest import encoder_args
from spike.render import steady_filters, steady_span
from spike.system import replace_file


def possible() -> bool:
    return ff.has_filter("vidstabdetect")


def _file(project_dir: Path, proxy: Path, start: float, length: float) -> Path:
    key = f"1|{proxy.resolve()}|{proxy.stat().st_mtime_ns}|{start:.3f}|{length:.3f}"
    return project_dir / "steady" / f"{hashlib.sha1(key.encode()).hexdigest()[:16]}.mp4"


def _takes(project_dir: Path) -> dict[str, dict]:
    return {t["id"]: t for t in json.loads(read_text(project_dir / "takes.json"))}


def preview(project_dir: Path, slot: dict, takes: dict[str, dict]) -> dict | None:
    """The steadied copy of a clip and where in the recording it starts, when it's there."""
    try:
        t = takes[slot["take"]]
        start, length = steady_span(slot["take_in"], slot["take_out"], t["duration"])
        f = _file(project_dir, project_dir / t["proxy"], start, length)
        return {"path": str(f), "from": start} if f.exists() else None
    except (KeyError, OSError):
        return None


def previews(project_dir: Path, slots: list[dict]) -> list[dict | None]:
    if not any(s.get("steady") for s in slots):
        return [None] * len(slots)
    takes = _takes(project_dir)
    return [preview(project_dir, s, takes) if s.get("steady") else None for s in slots]


def _make(project_dir: Path, slot: dict, take: dict) -> Path | None:
    proxy = project_dir / take["proxy"]
    if not proxy.exists():
        return None  # previews were cleared: it plays as it is, and the export is steady all the same
    start, length = steady_span(slot["take_in"], slot["take_out"], take["duration"])
    out = _file(project_dir, proxy, start, length)
    if out.exists():
        return out
    out.parent.mkdir(exist_ok=True)
    trf, tmp = out.with_suffix(".trf"), out.with_suffix(".tmp.mp4")
    seen, moved = steady_filters(trf)
    source = ("-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", proxy)
    try:
        ff.ffmpeg(*source, "-an", "-vf", f"fps=30,{seen}", "-f", "null", "-")
        ff.ffmpeg(*source, "-vf", f"fps=30,{moved},format=yuv420p", *encoder_args("libx264"), "-g", "30",
                  "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", tmp)
        replace_file(tmp, out)
    finally:
        trf.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)
    return out


def fill(project_dir: Path, plan: dict) -> None:
    """Make the steadied copies the cut needs, and drop those nothing uses."""
    slots = [s for ch in plan["chapters"] for s in ch["slots"] if s.get("steady")]
    folder = project_dir / "steady"
    if slots:
        takes = _takes(project_dir)
        with ThreadPoolExecutor(2) as pool:
            keep = set(pool.map(lambda s: _make(project_dir, s, takes[s["take"]]), slots))
    else:
        keep = set()
    for f in folder.iterdir() if folder.is_dir() else ():
        if f not in keep:
            f.unlink(missing_ok=True)
