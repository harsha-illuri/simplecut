"""Space the library uses, what can be cleared, and the model files SimpleCut downloads.

Sizes walk the library's own folders (never the footage, which sources only link to). Previews are the
proxies: clearing them is safe because ingest makes them again from the originals, and preview and export
do that first. Analysis is never cleared here.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from spike.links import ENDING

LOW_SPACE = 20e9


def size(path: Path) -> int:
    """Bytes under path, not following links (sources are links to footage)."""
    if not path.exists() or path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        for f in files:
            p = os.path.join(root, f)
            if not os.path.islink(p) and not p.endswith(ENDING):
                try:
                    total += os.lstat(p).st_size
                except OSError:
                    pass
    return total


def models(models_dir: Path) -> list[dict]:
    """The AI models SimpleCut downloads, where they come from, and whether they're here."""
    from spike import models as md
    vision = [m for m in (*md.VISION, md.PAINTER) if md.here(models_dir, m)]  # the others are offered in Machines, not listed here
    out = [{"id": m.id, "name": m.name, "host": m.host, "downloaded": md.folder(models_dir, m) is not None,
            "bytes": md.here(models_dir, m), "vision": m in md.VISION} for m in (*md.HELPERS, *vision)]
    runtime = size(models_dir / "llama")
    if runtime:
        out.append({"id": "llama", "name": "llama.cpp", "host": "github.com", "downloaded": True, "bytes": runtime})
    out.append({"id": "shots", "name": "Shot detection (TransNetV2)", "host": None, "downloaded": True,
                "bytes": 0, "bundled": True})
    return out


def remove_models(lib) -> int:
    """Delete every downloaded model and llama.cpp. The built-in AI leaves the list of machines with them."""
    from engine.settings import BUILTIN
    from spike import models as md
    lib.free_to_remove()
    freed = lib.llama.remove() + sum(md.remove(lib.base.models_dir, m) for m in (*md.HELPERS, *md.VISION, md.PAINTER))
    if any(m["id"] == BUILTIN for m in lib.settings.machines()):
        lib.settings.remove_machine(BUILTIN)
    return freed


def usage(lib) -> dict:
    root = lib.root
    events = []
    previews = faces = analysis = 0
    for e in lib.events():
        d = lib.event_dir(e["id"])
        total, prev, fac = size(d), size(d / "proxies"), size(d / "faces")
        previews, faces, analysis = previews + prev, faces + fac, analysis + total - prev - fac
        missing = [s["path"] for s in lib.sources(e["id"]) if not os.path.exists(s["path"])]
        events.append({"id": e["id"], "name": e["name"], "bytes": total, "previews": prev,
                       "missing_sources": missing})
    films = 0
    for p in (root / "projects").glob("*") if (root / "projects").exists() else []:
        r = size(p / "render")
        films += r
        analysis += size(p) - r
    model_bytes = sum(m["bytes"] for m in models(lib.base.models_dir))
    disk = shutil.disk_usage(root)
    kinds = {"footage": size(root / "footage"), "previews": previews, "analysis": analysis, "films": films, "models": model_bytes, "faces": faces}
    return {"total": sum(kinds.values()), "kinds": kinds, "events": events, "free": disk.free,
            "disk_total": disk.total, "low": disk.free < LOW_SPACE, "library": str(root)}


def clear_previews(lib, event_id: str | None = None) -> int:
    """Delete proxies (all events, or one). Returns bytes freed."""
    ids = [event_id] if event_id else [e["id"] for e in lib.events()]
    freed = 0
    for eid in ids:
        lib.event(eid)
        busy = lib.q("select id from jobs where target = ? and state = 'running'", (eid,))
        if busy:
            continue  # its analysis is reading them
        d = lib.event_dir(eid) / "proxies"
        freed += size(d)
        shutil.rmtree(d, ignore_errors=True)
    return freed


def debug_logs(root: Path) -> list[Path]:
    """The --local-debug logs: per event, per project and the library's own."""
    return [p for p in (*root.glob("events/*/debug.log"), *root.glob("projects/*/debug.log"),
                        root / "library" / "debug.log") if p.exists()]
