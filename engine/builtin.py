"""The built-in AI as Settings and the start screen show it: which models there are, which suits this computer, what
is downloaded, and what went wrong last time."""

from __future__ import annotations

from spike import models
from spike.system import WINDOWS

from engine import llama, painter
from engine.settings import BUILTIN


def status(lib, runner) -> dict:
    d, mem = lib.base.models_dir, llama.memory()
    using = next((m["model"] for m in lib.settings.machines() if m["id"] == BUILTIN), None)
    best = llama.suggested(mem) if llama.supported() else None
    every = [j for j in runner.jobs() if j["kind"] in ("download", "runtime")]
    jobs = [j for j in every if j["options"].get("models") != [models.PAINTER.id]]
    paints = next((j for j in reversed(every) if j not in jobs), None)
    last = jobs[-1] if jobs else None
    active = next((j for j in jobs if j["state"] in ("queued", "running", "paused")), None)
    state = lib.llama.state()
    helpers = [{"id": m.id, "bytes": m.size, "here": models.here(d, m), "downloaded": models.folder(d, m) is not None}
               for m in models.HELPERS]
    return {
        "supported": llama.supported(), "graphics": WINDOWS, "memory": mem // 2 if WINDOWS else mem,  # on a PC, its graphics card's
         "suggested": best.id if best else None, "using": using,
        "vision": [{"id": m.id, "name": m.name, "note": m.note, "bytes": m.size, "here": models.here(d, m),
                    "downloaded": models.folder(d, m) is not None, "memory": m.memory // 2 if WINDOWS else m.memory, "fits": llama.supported() and mem >= m.memory,
                    "license": m.license} for m in models.VISION],
        "helpers": helpers,
        # the painter: optional, with a download of its own
        "painter": {"bytes": models.PAINTER.size, "here": models.here(d, models.PAINTER), "downloaded": models.folder(d, models.PAINTER) is not None,
                    "supported": painter.supported(), "fits": painter.fits(), "job": paints["id"] if paints and paints["state"] in ("queued", "running", "paused") else None,
                    "problem": paints["error"].split(": ", 1)[-1] if paints and paints["state"] == "failed" and paints["error"] else None,
                    "failed_job": paints["id"] if paints and paints["state"] == "failed" else None},
        "runtime": {"release": state.get("release"), "build": lib.llama.build, "looked": state.get("looked")},
        "job": active["id"] if active else None,
        # An update that failed changes nothing for the user, so only a download or first setup is worth telling.
        "problem": last["error"].split(": ", 1)[-1] if last and last["state"] == "failed" and last["error"]
        and (last["kind"] == "download" or last["options"].get("model")) else None,
        "failed_job": last["id"] if last and last["state"] == "failed" else None,
    }


def remove(lib, model_id: str) -> int:
    m = next((m for m in (*models.VISION, models.PAINTER) if m.id == model_id), None)
    if m is None:
        raise KeyError(model_id)
    lib.free_to_remove()
    if m is models.PAINTER:
        return models.remove(lib.base.models_dir, m)
    if any(x["id"] == BUILTIN and x["model"] == model_id for x in lib.settings.machines()):
        lib.settings.remove_machine(BUILTIN)
        lib.machines.forget(BUILTIN)
    lib.llama.stop()
    return models.remove(lib.base.models_dir, m)
