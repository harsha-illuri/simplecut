"""The job runner: one worker runs queued jobs in order, a stage at a time, and survives restarts.

An "analyze" job runs ingest -> shots -> audio -> describe for one event; a project's "story", "plan"
and "render" jobs first assemble the project's workspace from its events. After each stage the job
records it as done, so a restarted engine resumes at the next stage. Inside a stage, progress and stop
requests go through spike.logs.progress(); a paused or cancelled stage stops at its next check, and its
caches keep what was finished, so resuming repeats little work.

Job states: queued (possibly with a not_before time: "tonight"), running, paused, done, failed,
cancelled. Only aggregates go into job records: counts, timings, error types.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import threading
import time
import traceback
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from spike.files import read_text
from spike import logs
from spike.config import Config
from spike.system import MAC, WINDOWS, file_name, on_battery, replace_file, stay_awake

from engine.library import Library, LibraryError
from engine.pace import Pace

ANALYZE_STAGES = ("ingest", "shots", "audio", "faces", "describe")
ACTIVE = ("queued", "running", "paused")
SPARE = 5 * 10**9  # what a download leaves free on the disk
WRITE_EVERY_S = 1.0  # progress is written to the database at most this often

class StageError(RuntimeError):
    pass


StageFn = Callable[..., dict]

# kind -> (what it targets, its stages)
JOB_KINDS = {
    "analyze": ("event", ANALYZE_STAGES),
    "copy": ("event", ("copy",)),  # runs beside the others (Runner.aside_loop), so a card can be put away soon
    "story": ("project", ("assemble", "story")),  # with {"then": "plan"} the cut follows by itself
    "plan": ("project", ("assemble", "plan")),
    "render": ("project", ("previews", "render")),
    "previews": ("project", ("previews",)),
    "change": ("project", ("change",)),
    "frame": ("project", ("frame",)),  # the film got another shape: what has to stay in the picture
    "title": ("project", ("title",)),  # words and pictures for a title, to choose from; asked for by itself after a cut
    "chapters": ("project", ("chapters",)),  # a card with its own words and picture for each chapter
    "paint": ("project", ("paint",)),  # pictures for those titles and cards, when the painter is here. Steps aside for the person
    "songs": ("project", ("songs",)),  # words to search for music with
    "music": ("library", ("music",)),
    "download": ("library", ("download",)),  # AI models, beside the others too: they can take hours
    "runtime": ("library", ("runtime",)),  # install or update llama.cpp, test it, and put a model to work
}
PROMPT = ("story", "plan", "render", "previews", "change", "title", "chapters", "songs", "frame")  # someone is waiting for these
ASIDE = ("copy", "download")  # each has its own worker


# --- the stages ----------------------------------------------------------------------
# Each takes the target's config, the target (event or project), the library and the job's options,
# and returns aggregates for the job record.

def stage_ingest(cfg: Config, event: dict, lib: Library, options: dict | None = None) -> dict:
    from spike.ingest import ingest
    takes = ingest(cfg, cfg.footage_dir)
    lib.refresh_previews(event["id"])
    return {"recordings": len(takes), "minutes": round(sum(t.duration for t in takes) / 60, 1)}


def stage_shots(cfg: Config, event: dict, lib: Library, options: dict | None = None) -> dict:
    from spike.shots import run_shots
    segs = run_shots(cfg)
    return {"segments": len(segs), "kept": sum(not s.junk for s in segs)}


def stage_audio(cfg: Config, event: dict, lib: Library, options: dict | None = None) -> dict:
    from spike.audio import run_audio
    recs = run_audio(cfg)
    return {"segments": len(recs), "with_sound_tags": sum(bool(r["events"]) for r in recs)}


def stage_describe(cfg: Config, event: dict, lib: Library, options: dict | None = None) -> dict:
    from spike.describe import Context, run_describe
    recs = run_describe(cfg, Context(brief=lib.brief(event), earlier=lib.earlier_brief(event)))
    desc = [r["desc"] for r in recs if r.get("desc")]
    if recs and not desc:  # nothing got through: fail, so Resume retries (cached ones are kept)
        raise StageError(Counter(r.get("error") or "the AI couldn't describe any of it" for r in recs).most_common(1)[0][0])
    return {"described": len(desc), "failed": len(recs) - len(desc),
            "strong": sum(d["brief_fit"] >= 4 for d in desc)}


def heard_voices(event_dir: Path) -> bool:
    """Whether the event's sound was analysed since voices are kept (spike.audio version 3): cuts need them."""
    path = event_dir / "audio.jsonl"
    if not path.exists():
        return True  # made without sound analysis: nothing to bring up to date
    with path.open(encoding="utf-8") as f:
        first = f.readline()
    return not first.strip() or "voice" in json.loads(first)


def stage_assemble(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    for eid in project["events"]:
        if heard_voices(lib.event_dir(eid)):
            continue
        takes = lib.takes_of(eid)
        if not all(Path(t["proxy"]).exists() for t in takes):
            continue  # its previews were cleared: cut with the sound we have
        try:
            stage_audio(lib.event_config(eid), lib.event(eid), lib)
        except logs.Stopped:
            raise
        except Exception as e:  # an older analysis still makes a cut
            logs.warn("listening again failed (%s); using the earlier sound analysis", type(e).__name__)
    return lib.assemble(project["id"])


def stage_story(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from spike.story import run_story
    from engine.settings import BALANCE
    spec, out = run_story(cfg, project["brief"] or project["title"], answers=(options or {}).get("answers"),
                          minutes=(project["min_minutes"], project["max_minutes"]),
                          prefer_balance=BALANCE[lib.settings.get("film", "balance")])
    lib.answer_story(project["id"], {})  # writes story.toml again with library defaults (starred people)
    return {"chapters": len(spec.chapters), "must_haves": len(spec.must_include),
            "questions": len(out["questions"]), "fixes": len(out["notes"])}


def stage_plan(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine.edit import snapshot
    from spike.plan import run_plan
    from engine.edit import place_in_new_cut
    d = lib.project_dir(project["id"])
    snapshot(d)  # "Cut again" can be undone
    old = lib.plan(project["id"]) or {}
    skips = old.get("marker_skips", [])
    spec = lib.project_spec(project["id"])
    run_plan(cfg, project["brief"] or project["title"], spec)
    lib.markers.sync(project["id"])
    auto = old.get("auto_color", lib.settings.get("film", "auto_color"))
    marked = place_in_new_cut(d, spec, skips, auto_color=auto, recordings=old.get("recordings"),
                                must_skips=old.get("must_skips", []))  # marked moments are always in
    frame_all(cfg, project, lib)
    plan = lib.plan(project["id"])
    meta = plan["meta"]
    return {"clips": sum(len(c["slots"]) for c in plan["chapters"]), "chapters": len(plan["chapters"]),
            "minutes": round(meta["runtime_s"] / 60, 1), "places_share": meta["places_share"],
            "problems": len(meta["problems"]), "marked": marked["marked"], "marked_failed": marked["failed"]}


def stage_faces(cfg: Config, event: dict, lib: Library, options: dict | None = None) -> dict:
    if not lib.settings.get("faces", "enabled"):
        return {"skipped": "face recognition is off"}
    from spike.faces import find_faces
    s = find_faces(cfg)
    return {"faces": s["faces"], "clusters": s["clusters"], "with_faces": s["with_faces"]}


def stage_change(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine.change import run_change
    instruction = (options or {}).get("instruction", "").strip()
    if not instruction:
        raise StageError("say what to change")
    out = run_change(cfg, lib.project_dir(project["id"]), lib.project_spec(project["id"]), instruction, brief=project["brief"])
    frame_all(cfg, project, lib)
    return out


def frame_all(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    """In a film that isn't wide: find out what has to stay in each clip's picture (engine/follow.py)."""
    from engine import follow
    from spike.describe import load_catalog
    from spike.llm import LocalModel
    plan, d, aspect = lib.plan(project["id"]), lib.project_dir(project["id"]), project["aspect"]
    if aspect == "wide" or not plan:
        return {}
    tick = lambda i, n: logs.progress("frame", i, n)  # noqa: E731
    follow.fill(d, plan, aspect, models_dir=cfg.models_dir, fetch=True, tick=tick)
    try:
        model = LocalModel(cfg.endpoint(None))
    except ValueError:  # there's no AI right now: those clips show their middle
        return {}
    return {"asked": follow.ask(d, plan, aspect, model, {r["id"]: r for r in load_catalog(d)})}


def stage_title(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine import painter
    from engine.wording import run_suggest
    options = options or {}
    return run_suggest(cfg, lib.project_dir(project["id"]), project, lib.project_spec(project["id"]),
                       int(options.get("chapter", 0)), int(options.get("index", 0)), paint=painter.ready(cfg.models_dir))


def stage_chapters(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine import painter
    from engine.wording import run_chapters
    cards = run_chapters(cfg, lib.project_dir(project["id"]), project, lib.project_spec(project["id"]), paint=painter.ready(cfg.models_dir))
    lib.edit_plan(project["id"], {"op": "cards", "cards": cards})
    return {"cards": len(cards)}


def stage_paint(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine import painter
    from engine.wording import run_paint
    lib.llama.make_room(painter.models.PAINTER.memory // 2)
    out = run_paint(cfg, lib.project_dir(project["id"]), lib.root / "titles")
    if cards := out.pop("cards"):  # all at once, so the film never has half of them, and one undo takes them back
        try:
            lib.edit_plan(project["id"], {"op": "cards", "cards": cards})
        except LibraryError:
            logs.info("chapter cards: the film changed meanwhile, so it keeps the ones it has")
    painter.tidy(lib.root)
    return out


def stage_songs(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from engine.songs import run_words
    return run_words(cfg, lib.project_dir(project["id"]), lib.music.film_text(project["id"]), lib.project_spec(project["id"]).tone)


def stage_previews(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    """Make the previews (proxies) again for the project's events whose previews were cleared in Settings."""
    from pathlib import Path
    remade = 0
    for eid in project["events"]:
        if any(not Path(t["proxy"]).exists() for t in lib.takes_of(eid)):
            stage_ingest(lib.event_config(eid), lib.event(eid), lib)
            remade += 1
    if remade:
        lib.assemble(project["id"])
    return {"events": remade}


def export_copy(film: Path, folder: Path, title: str) -> Path:
    """Copy the film into the export folder, named after the project; never over an existing file."""
    import shutil
    if not folder.is_dir():
        raise StageError(f"the export folder “{folder.name}” isn't there; choose another in Settings › Library")
    stem = file_name(title, "Film")
    out, n = folder / f"{stem}.mp4", 2
    while out.exists():
        out, n = folder / f"{stem} {n}.mp4", n + 1
    tmp = folder / f".{out.name}.part"
    shutil.copyfile(film, tmp)
    replace_file(tmp, out)
    return out


def stage_render(cfg: Config, project: dict, lib: Library, options: dict | None = None) -> dict:
    from pathlib import Path

    from engine import export, follow, framing
    from spike.render import run_render
    options = options or {}
    if not (cfg.run_dir / "plan.json").exists():
        raise StageError("make the cut first")
    want, plan = export.choice(lib, options), json.loads(read_text(cfg.run_dir / "plan.json"))
    slots = [s for ch in plan["chapters"] for s in ch["slots"]]
    found = export.originals(lib, cfg.run_dir)
    from_preview = sum(s["take"] not in found for s in slots)
    if slots and from_preview == len(slots) and want["resolution"] != "720p":
        raise StageError("the original videos can't be found. Connect the drive they're on, or export at 720p")
    seconds = sum((s["take_out"] - s["take_in"]) / s.get("speed", 1) for s in slots)
    size, folder = export.size_bytes(want["mbps"], seconds), lib.settings.export_folder()
    for where, need in ((cfg.run_dir, size * 2.2), (folder, size)):  # the clips and the film they make, side by side
        if where.is_dir() and shutil.disk_usage(where).free < need:
            raise StageError(f"there isn't enough space: this film needs about {max(1, round(need / 1e9))} GB free")
    w, h = framing.size(project["aspect"], want["resolution"])
    views = lambda times: [follow.view(cfg.run_dir, s, project["aspect"], *t) for s, t in zip(slots, times)]  # noqa: E731
    extras = lambda times: export.extras(lib, slots, w, h, views(times))  # noqa: E731
    out = {"width": w, "height": h, "originals": found, "encode": export.encode_args(want["format"], want["mbps"])}
    logs.info("export: %s %s at %g Mbps, %d of %d clips from previews", want["resolution"], want["format"],
              want["mbps"], from_preview, len(slots))
    music = options.get("music")
    from engine.settings import DUCK
    duck = DUCK[lib.settings.get("film", "duck")]
    mix = {"duck": duck is not None, "duck_ratio": duck or 8}
    if music:  # one file, chosen directly
        if not Path(music).exists():
            raise StageError("the music file is missing")
        rep = run_render(cfg, cfg.run_dir / "plan.json", Path(music), extras=extras([(s["take_in"], s["take_out"]) for s in slots]),
                         music_level=float(options.get("music_level", 0.3)), **mix, **out)
        tracks = 1
    else:  # the project's music from the library
        bed = cfg.run_dir / "render" / "music-bed.wav"
        bed.parent.mkdir(parents=True, exist_ok=True)
        try:
            laid = lib.music.lay(project["id"])
            if laid["music"]["pieces"]:
                lib.music.bed(laid, bed)
            else:
                bed = None  # the film keeps its own sound
        except ValueError as e:
            raise StageError(str(e)) from None
        pm = laid["music"]
        s = pm["settings"]
        duck = DUCK[s["duck"]]
        mix = {"duck": duck is not None, "duck_ratio": duck or 8, "natural": s["natural"]}
        rep = run_render(cfg, cfg.run_dir / "plan.json", bed, fitted=laid["clips"], extras=extras([(c.take_in, c.take_out) for c in laid["clips"]]),
                         music_level=float(options.get("music_level", s["level"])), **mix, **out)
        tracks = len({p["track"] for p in pm["pieces"]})
        logs.info("music: %d track(s), %d piece(s), %.1fs crossfades", tracks, len(pm["pieces"]),
                  lib.settings.get("film", "crossfade_s"))
    saved = export_copy(cfg.run_dir / "render" / "plan.mp4", folder, project["title"])
    return {"resolution": want["resolution"], "format": want["format"], "bytes": saved.stat().st_size,
            "from_previews": from_preview, "clips": rep["clips"], "minutes": round(rep["rendered_s"] / 60, 2), "snapped": rep["snapped"],
            "tracks": tracks, "saved": str(saved)}


def stage_music(cfg: Config, target: dict, lib: Library, options: dict | None = None) -> dict:
    """Analyse tracks added to the music library: beats, tempo, loudness, mood."""
    todo = lib.music.pending()
    failed = 0
    for i, t in enumerate(todo, 1):
        try:
            lib.music.analyse(t["id"], cfg.beat_tracker)
        except Exception as e:  # one bad file doesn't stop the rest
            failed += 1
            logs.info("music: a track failed (%s)", type(e).__name__)
        logs.progress("music", i, len(todo))
    return {"analysed": len(todo) - failed, "failed": failed}


def stage_runtime(cfg: Config, target: dict, lib: Library, options: dict | None = None) -> dict:
    """Get llama.cpp's stable release if there's a new one, and check that it sees with the chosen model. With a
    `model`, that model then goes to work; without, this is only an update, and a bad one is dropped."""
    from engine.llama import LlamaError
    from engine.settings import BUILTIN
    model = (options or {}).get("model")
    updating = model is None
    if updating:
        model = lib.settings.machine(BUILTIN)["model"]
    rel, got = None, 0
    if updating or lib.llama.build is None or lib.llama.due():
        try:
            rel = lib.llama.newer()
        except LlamaError:
            if lib.llama.build is None:
                raise  # nothing to fall back on
    if rel:
        def tick(n: int) -> None:
            nonlocal got
            got += n
            logs.progress("runtime", got // 1_000_000, max(1, rel.size // 1_000_000))
        lib.llama.fetch(rel, tick)
    check = lambda: logs.progress("runtime")  # noqa: E731
    try:
        seconds = lib.llama.look(model, build=rel.build if rel else None, tick=check)
    except LlamaError:
        if rel is None:
            raise
        lib.llama.reject(rel)
        if lib.llama.build is None:
            raise
        logs.warn("llama.cpp %s didn't pass its test; keeping %s", rel.build, lib.llama.build)
        rel, seconds = None, lib.llama.look(model, tick=check)
    if rel:
        lib.llama.adopt(rel)
    if not updating:
        lib.settings.use_builtin(model)
    lib.machines.forget(BUILTIN)
    return {"build": lib.llama.build, "updated": rel is not None, "seconds": seconds}


DEFAULT_STAGES: dict[str, StageFn] = {"runtime": stage_runtime,
                                      "ingest": stage_ingest, "shots": stage_shots, "audio": stage_audio,
                                      "describe": stage_describe, "assemble": stage_assemble,
                                      "story": stage_story, "plan": stage_plan, "render": stage_render,
                                      "change": stage_change, "title": stage_title, "chapters": stage_chapters, "paint": stage_paint, "songs": stage_songs, "faces": stage_faces, "music": stage_music,
                                      "previews": stage_previews, "frame": frame_all}
MODEL_STAGES = ("describe", "story", "plan", "change", "title", "chapters", "songs", "frame")  # stages that call the AI machine


def tonight(hour: int = 1, now: datetime | None = None, minute: int = 0) -> float:
    """The next time the clock reads hour:minute (default 1:00 am), as a timestamp."""
    now = now or datetime.now()
    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if at <= now:
        at += timedelta(days=1)
    return at.timestamp()


class Runner:
    def __init__(self, lib: Library, stages: dict[str, StageFn] | None = None, *, local_debug: bool = False,
                 keep_awake: bool = True):
        self.lib = lib
        self.stages = {**DEFAULT_STAGES, **(stages or {})}
        self.local_debug = local_debug
        self.keep_awake = keep_awake
        self.version = 0  # bumped on every change, so watchers know to re-read
        self._wake = threading.Condition()
        self._stop_job: dict[int, str] = {}  # job id -> "paused" | "cancelled"
        self._current: dict | None = None
        self._last_write = 0.0
        self._pace: Pace | None = None  # how long the analysis that's running still takes
        self._thread: threading.Thread | None = None
        self._aside: list[threading.Thread] = []
        self._quit = False
        self._recovered = False
        # tonight's jobs whose time passed while SimpleCut was closed: they start now, and the app says so
        self.late_started = len(lib.q("select id from jobs where state = 'queued' and not_before > 0 "
                                      "and not_before < ?", (time.time(),)))

    # --- queue -----------------------------------------------------------------

    def analyze(self, event_id: str, when: str | float = "now", options: dict | None = None) -> dict:
        self.lib.event(event_id)
        if not self.lib.sources(event_id):
            raise LibraryError("add footage to the event first")
        return self.queue("analyze", event_id, when, options)

    def copy(self, event_id: str) -> dict | None:
        """Copy the event's waiting videos into the library. A copy already going picks new ones up itself."""
        if not self.lib.footage.waiting(event_id):
            return None
        active = self.lib.q("select id from jobs where target = ? and kind = 'copy' and state in "
                            "('queued', 'running', 'paused')", (event_id,))
        return self.job(active[0]["id"]) if active else self.queue("copy", event_id)

    def project_job(self, kind: str, project_id: str, options: dict | None = None) -> dict:
        """Queue a project's story, plan or render job; its events must be analysed first."""
        project = self.lib.project(project_id)
        if kind != "render" and not project["events_ready"]:
            raise LibraryError("analyse the project's events first")
        if kind == "plan" and not (self.lib.project_dir(project_id) / "story.toml").exists():
            raise LibraryError("set up the story first")
        if kind in ("change", "title", "chapters") and not (self.lib.project_dir(project_id) / "plan.json").exists():
            raise LibraryError("make the cut first")
        if kind == "render":
            missing = [m for m in self.lib.project_markers(project_id) if m["state"] == "missing"]
            if missing:
                from engine.markers import label
                names = ", ".join(label(m) for m in missing[:3]) + (f" and {len(missing) - 3} more" if len(missing) > 3 else "")
                raise LibraryError(f"your marked moments aren't in the cut: {names}. "
                                   "Add them or skip them in this film first")
        return self.queue(kind, project_id, "now", options)

    def make(self, project_id: str) -> dict:
        """Make the film without asking anything more: analyze its footage, plan the story with the usual answers, cut."""
        p = self.lib.project(project_id)
        if not p["brief"].strip():
            raise LibraryError("say what the film is about first")
        if not p["has_plan"]:
            self.lib.set_auto(project_id, True)
            try:
                self.go_on(project_id)
            except LibraryError:
                self.lib.set_auto(project_id, False)
                raise
        return self.lib.project(project_id)

    def make_again(self, project_id: str) -> dict:
        """A new story and a new cut, after the description changed. Undo brings the cut there was back."""
        p = self.lib.project(project_id)
        if not p["has_plan"]:
            return self.make(project_id)
        if not p["brief"].strip():
            raise LibraryError("say what the film is about first")
        self.project_job("story", project_id, {"then": "plan"})
        return self.lib.project(project_id)

    def stop_making(self, project_id: str) -> dict:
        """Leave the next step to the person. An analysis under way goes on: other films can use it."""
        self.lib.set_auto(project_id, False)
        for j in self.jobs(active_only=True):
            if j["target"] == project_id and j["kind"] in ("story", "plan"):
                self.cancel(j["id"])
        return self.lib.project(project_id)

    def go_on(self, project_id: str) -> None:
        """Queue the next thing a film that makes itself needs, unless that's on its way."""
        p = self.lib.project(project_id)
        if not p["auto"]:
            return
        if p["has_plan"]:
            self.lib.set_auto(project_id, False)
        elif not p["events_ready"]:
            busy = {j["target"] for j in self.jobs(active_only=True) if j["kind"] == "analyze"}
            for e in p["events"]:
                if e not in busy and self.lib.event(e)["analysis"] != "ready":
                    self.analyze(e)
        else:
            kind = "plan" if p["has_story"] else "story"
            if p["jobs"].get(kind, {}).get("state") not in ("queued", "running", "paused"):
                self.project_job(kind, project_id, {"auto": True})

    def _leave_it(self, job: dict) -> None:
        """Someone cancelled a step: the films it was for don't go on by themselves."""
        if job["kind"] in ("story", "plan"):
            self.lib.set_auto(job["target"], False)
        elif job["kind"] == "analyze":
            for p in self.lib.projects():
                if p["auto"] and job["target"] in p["events"]:
                    self.lib.set_auto(p["id"], False)

    def queue(self, kind: str, target: str, when: str | float = "now", options: dict | None = None, *,
              again: bool = False) -> dict:
        """Add a job. One of each kind per target at a time, unless `again`."""
        if kind not in JOB_KINDS:
            raise LibraryError(f"unknown job kind {kind}")
        if not again and self.lib.q("select id from jobs where target = ? and kind = ? and state in "
                      "('queued', 'running', 'paused')", (target, kind)):
            raise LibraryError(f"there is already a {kind} job for this")
        if when == "now":
            not_before = 0.0
        elif when == "tonight":
            h, m = self.lib.settings.tonight()
            not_before = tonight(h, minute=m)
        elif isinstance(when, (int, float)):
            not_before = float(when)
        else:
            not_before = datetime.fromisoformat(when).timestamp()
        stages = [{"name": s, "state": "pending", "done": None, "total": None, "started": None,
                   "finished": None, "summary": {}} for s in JOB_KINDS[kind][1]]
        jid = self.lib.x("insert into jobs (kind, target, state, not_before, created, stages, options) values "
                         "(?, ?, 'queued', ?, ?, ?, ?)",
                         (kind, target, not_before, time.time(), json.dumps(stages), json.dumps(options or {})))
        self._changed()
        return self.job(jid)

    def download(self, ids: list[str], film: str | None = None) -> dict | None:
        """Download models: the ones named and any helper that's missing. A vision model goes to work once it's here
        and passes its test. The painter comes after it, on its own, so nobody waits for it; it then paints titles for
        `film`. None when everything is here already and nothing needs setting up."""
        from spike import models
        from engine import llama, painter
        if unknown := set(ids) - {m.id for m in (*models.VISION, models.PAINTER)}:
            raise KeyError(unknown.pop())
        paints = [m for m in (models.PAINTER,) if m.id in ids]
        if paints and not painter.fits():
            raise LibraryError(f"painting titles needs macOS {painter.OLDEST_MACOS} or later" if MAC and llama.supported() and not painter.supported()
                               else f"painting titles needs {llama.needs(models.PAINTER)}")
        vision = [m for m in models.VISION if m.id in ids]
        if len(vision) > 1:
            raise LibraryError("download one model at a time")
        for m in vision:
            if not llama.supported():
                raise LibraryError("the built-in AI needs a Mac with Apple silicon" if MAC else "the built-in AI needs a PC with an Intel or AMD processor")
            if llama.memory() < m.memory:
                raise LibraryError(f"{m.name} needs {llama.needs(m)}")
        if not self.lib.settings.get("allow_downloads"):
            raise LibraryError("downloads are turned off in Settings › Privacy")
        d, active = self.lib.base.models_dir, self.jobs(active_only=True)
        coming = {i for j in active if j["kind"] == "download" for i in j["options"]["models"]}
        paints = [m for m in paints if not models.folder(d, m)]
        only_paints = paints and not vision
        if coming & {m.id for m in paints} or not only_paints and any(
                j["kind"] == "runtime" or j["kind"] == "download" and j["options"]["models"] != [models.PAINTER.id] for j in active):
            raise LibraryError("a download is already under way")
        want = [m for m in (*models.HELPERS, *vision) if not models.folder(d, m) and m.id not in coming]
        waiting = sum(m.size - models.here(d, m) for m in map(models.by_id, coming))
        need = waiting + sum(m.size - models.here(d, m) for m in (*want, *paints))
        d.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(d).free < need + SPARE:
            raise LibraryError(f"there isn't enough space: this needs {round((need + SPARE) / 1e9)} GB free")
        if MAC and not d.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
            # no backups of what can be downloaded again; it can take ten seconds, so nobody waits for it
            threading.Thread(target=subprocess.run, args=(["tmutil", "addexclusion", str(d)],), kwargs={"capture_output": True}, daemon=True).start()
        first = None
        if want:
            first = self.queue("download", "library", "now", {"models": [m.id for m in want], "vision": vision[0].id if vision else None}, again=True)
        elif vision:
            first = self.queue("runtime", "library", "now", {"model": vision[0].id})
        if paints:
            job = self.queue("download", "library", "now", {"models": [models.PAINTER.id], "vision": None, "film": film}, again=True)
        return first or (job if paints else None)

    def model_coming(self) -> bool:
        """Whether the first AI for this library is still being downloaded or set up."""
        return any((j["kind"] == "download" and j["options"].get("vision")) or
                   (j["kind"] == "runtime" and j["options"].get("model")) for j in self.jobs(active_only=True))

    def must_wait(self, stage: str) -> bool:
        """A stage that needs an AI, while none answers but one is on its way."""
        return (stage in MODEL_STAGES and not self.lib.pinned_machine and self.model_coming()
                and self.lib.machines.active() is None)

    def job(self, job_id: int) -> dict:
        rows = self.lib.q("select * from jobs where id = ?", (job_id,))
        if not rows:
            raise KeyError(job_id)
        j = rows[0]
        j["stages"] = json.loads(j["stages"])
        j["options"] = json.loads(j["options"])
        if self._current and self._current["id"] == job_id:  # fresher than the database
            j["stages"] = self._current["stages"]
        return j

    def jobs(self, active_only: bool = False) -> list[dict]:
        sql = "select id from jobs" + (" where state in ('queued', 'running', 'paused')" if active_only else "")
        return [self.job(r["id"]) for r in self.lib.q(sql + " order by id")]

    def pause(self, job_id: int) -> dict:
        return self._stop(job_id, "paused")

    def cancel(self, job_id: int) -> dict:
        return self._stop(job_id, "cancelled")

    def resume(self, job_id: int) -> dict:
        j = self.job(job_id)
        if j["state"] != "paused" and j["state"] != "failed":
            raise LibraryError(f"cannot resume a {j['state']} job")
        self.lib.x("update jobs set state = 'queued', not_before = 0, error = null where id = ?", (job_id,))
        self._changed()
        return self.job(job_id)

    def _stop(self, job_id: int, to: str) -> dict:
        j = self.job(job_id)
        if j["kind"] in ASIDE and to == "cancelled" and j["state"] != "running":
            self._give_up(j)
        if to == "cancelled":
            self._leave_it(j)
        if j["state"] == "running":
            self._stop_job[job_id] = to  # the stage stops at its next progress check
        elif j["state"] in ("queued", "paused") or (to == "cancelled" and j["state"] == "failed"):
            self.lib.x("update jobs set state = ? where id = ?", (to, job_id))
            self._changed()
        else:
            raise LibraryError(f"cannot {'pause' if to == 'paused' else 'cancel'} a {j['state']} job")
        return self.job(job_id)

    def _changed(self) -> None:
        with self._wake:
            self.version += 1
            self._wake.notify_all()

    def poke(self) -> None:
        """Wake the worker to look at the queue again (a setting changed)."""
        self._changed()

    def wait_for_change(self, version: int, timeout: float) -> int:
        with self._wake:
            self._wake.wait_for(lambda: self.version != version, timeout)
            return self.version

    # --- worker ----------------------------------------------------------------

    def recover(self) -> None:
        """An engine that died mid-job resumes it. Only for a runner about to work: listing the jobs from the command
        line must not touch one the app is running."""
        if not self._recovered:
            self._recovered = True
            self.lib.x("update jobs set state = 'queued' where state = 'running'")

    def start(self) -> None:
        self.recover()
        self.lib.llama.sweep()  # one left by a crash gives its memory back now, not when an AI is next needed
        self._thread = threading.Thread(target=self.loop, name="simplecut-jobs", daemon=True)
        self._thread.start()
        self._aside = [threading.Thread(target=self.aside_loop, args=(kind,), name=f"simplecut-{kind}", daemon=True)
                       for kind in ASIDE]
        for t in self._aside:
            t.start()

    def stop(self) -> None:
        self._quit = True
        if self._current:
            self._stop_job[self._current["id"]] = "paused"
        self._changed()
        self.lib.llama.stop()
        for t in (self._thread, *self._aside):
            if t:
                t.join(timeout=30)

    def next_job(self) -> tuple[dict | None, float]:
        """The next runnable job, or None and how long until a scheduled one is due."""
        # an event's analysis waits until its videos are copied
        rows = self.lib.q("select id, kind, not_before from jobs j where state = 'queued' and kind not in ('copy', 'download') and not exists "
                          "(select 1 from jobs c where c.target = j.target and c.kind = 'copy' and "
                          "c.state in ('queued', 'running', 'paused')) order by id")
        now = time.time()
        if rows and self.lib.settings.get("power_only") and on_battery():
            return None, 60.0  # Settings > Overnight: only on power
        due = [r for r in rows if r["not_before"] <= now]
        first = next((r for r in due if r["kind"] != "paint"), None)
        due.sort(key=lambda r: (r["kind"] == "paint") == (first is not None and first["kind"] in PROMPT))
        for r in due:
            job = self.job(r["id"])
            if self.must_wait(next((s["name"] for s in job["stages"] if s["state"] != "done"), "")):
                continue  # finishing the download wakes this up
            return job, 0.0
        return None, min((r["not_before"] - now for r in rows), default=3600.0)

    def loop(self) -> None:
        while not self._quit:
            job, wait = self.next_job()
            if job is None:
                if not self.look_for_update():
                    with self._wake:
                        self._wake.wait(timeout=max(1.0, min(wait, 60.0)))
                continue
            self.run(job)

    def look_for_update(self) -> bool:
        """Once a day, when there's nothing else to do and the built-in AI is in use: a newer llama.cpp?"""
        from engine.llama import LlamaError
        from engine.settings import BUILTIN
        s = self.lib.settings
        if not (s.get("allow_downloads") and self.lib.llama.build and self.lib.llama.due()
                and any(m["id"] == BUILTIN for m in s.machines())):
            return False
        try:
            newer = self.lib.llama.newer()
        except LlamaError:
            self.lib.llama.looked()  # offline: tomorrow is soon enough
            return False
        if newer is None:
            return False
        self.queue("runtime", "library")
        return True

    def run_until_idle(self) -> None:
        """Run every runnable job now, in this thread (the command line and the tests)."""
        self.recover()
        while True:
            aside = next((j for j in map(self.next_aside, ASIDE) if j), None)
            if aside is not None:
                self.run_aside(aside)
                continue
            job, _ = self.next_job()
            if job is None:
                return
            self.run(job)

    # --- copies and downloads ---------------------------------------------------

    def next_aside(self, kind: str) -> dict | None:
        rows = self.lib.q("select id from jobs where state = 'queued' and kind = ? order by id limit 1", (kind,))
        return self.job(rows[0]["id"]) if rows else None

    def aside_loop(self, kind: str) -> None:
        while not self._quit:
            job = self.next_aside(kind)
            if job is None:
                with self._wake:
                    self._wake.wait(timeout=60.0)
                continue
            self.run_aside(job)

    def _give_up(self, job: dict) -> None:
        """What a cancelled job leaves behind: videos stay where they are; half a model is deleted."""
        if job["kind"] == "copy":
            self.lib.footage.keep_in_place(job["target"])
        else:
            from spike import models
            for i in job["options"]["models"]:
                models.forget_parts(self.lib.base.models_dir, models.by_id(i))

    def _download(self, job: dict, tick: Callable[[int, int], None]) -> dict:
        from spike import models
        d = self.lib.base.models_dir
        want = [models.by_id(i) for i in job["options"]["models"]]
        done, total = sum(models.here(d, m) for m in want), sum(m.size for m in want)
        tick(done, total)

        def more(n: int) -> None:
            nonlocal done
            done += n
            tick(done, total)
        for m in want:
            if not models.folder(d, m):
                models.fetch(m, d, more)
        return {"models": len(want), "megabytes": total // 1_000_000}

    def run_aside(self, job: dict) -> dict:
        """One event's copies, or one download. Its progress (in MB) is written straight to the database: the main
        worker may be busy with something else at the same time."""
        jid, stage, last = job["id"], job["stages"][0], 0.0

        def save() -> None:
            self.lib.x("update jobs set stages = ? where id = ?", (json.dumps(job["stages"]), jid))
            self._changed()

        def tick(done: int, total: int) -> None:
            nonlocal last
            if self._quit or jid in self._stop_job:
                raise logs.Stopped()
            stage.update(done=done // 1_000_000, total=max(1, total // 1_000_000))
            if time.monotonic() - last >= WRITE_EVERY_S:
                last = time.monotonic()
                save()

        self.lib.x("update jobs set state = 'running', started = coalesce(started, ?), error = null where id = ?",
                   (time.time(), jid))
        stage.update(state="running", started=time.time())
        save()
        awake = self._stay_awake()
        state, error = "done", None
        try:
            stage["summary"] = (self.lib.footage.copy_waiting(job["target"], tick) if job["kind"] == "copy"
                                else self._download(job, tick))
            stage.update(state="done", finished=time.time())
        except logs.Stopped:
            state = self._stop_job.get(jid, "queued")  # queued: the engine is quitting; it goes on next time
            stage["state"] = "pending"
            if state == "cancelled":
                self._give_up(job)
        except Exception as e:  # noqa: BLE001
            state, error = "failed", f"{type(e).__name__}: {str(e)[:200]}"
            stage["state"] = "failed"
        finally:
            if awake:
                awake.terminate()
            self._stop_job.pop(jid, None)
            if state == "done" and job["options"].get("vision"):  # before this job ends, so a waiting analysis still waits
                self.queue("runtime", "library", "now", {"model": job["options"]["vision"]}, again=True)
            self.lib.x("update jobs set stages = ?, state = ?, error = ?, finished = ? where id = ?",
                       (json.dumps(job["stages"]), state, error,
                        time.time() if state in ("done", "failed", "cancelled") else None, jid))
            self._changed()
        logs.info("job %d: %s %s", jid, job["kind"], state)
        if state == "done" and job["kind"] == "copy":
            self.copy(job["target"])  # videos added while the last one was finishing
        if state == "done" and job["options"].get("film"):  # the painter came for this film
            try:
                self.project_job("title", job["options"]["film"], {"chapter": 0, "index": 0})
            except (LibraryError, KeyError):
                pass
        return self.job(jid)

    @contextmanager
    def _with_machine(self, cfg: Config, stage: str):
        """The config for one stage: when it needs an AI, the first machine that answers (unless the command line
        named one), with the built-in one running for as long as the stage does."""
        if stage not in MODEL_STAGES:
            yield cfg
            return
        from engine.llama import LlamaError
        from engine.settings import BUILTIN
        pick = self.lib.pinned_machine or self.lib.machines.active()
        if pick:
            cfg = replace(cfg, default_endpoint=pick)
        if cfg.default_endpoint != BUILTIN:
            yield cfg
            return
        running = False
        try:
            with self.lib.llama.lease(self.lib.settings.machine(BUILTIN)["model"], tick=lambda: logs.progress(stage)) as run:
                running = True
                yield replace(cfg, endpoints=[replace(e, url=run.url, api_key=run.key) if e.name == BUILTIN else e
                                              for e in cfg.endpoints])
        except LlamaError as e:
            if stage == "frame" and not running:  # most of it needs no AI
                yield replace(cfg, endpoints=[], default_endpoint="")
                return
            raise StageError(str(e)) from None

    def run(self, job: dict) -> dict:
        jid = job["id"]
        if JOB_KINDS[job["kind"]][0] == "event":
            target, cfg = self.lib.event(job["target"]), self.lib.event_config(job["target"])
        elif JOB_KINDS[job["kind"]][0] == "library":
            target, cfg = {"id": "library"}, self.lib.library_config()
        else:
            target, cfg = self.lib.project(job["target"]), self.lib.project_config(job["target"])
        self.lib.x("update jobs set state = 'running', started = coalesce(started, ?), error = null where id = ?",
                   (time.time(), jid))
        self._current = job
        self._pace = Pace(self.lib.root, cfg.run_dir, self._model(cfg)) if job["kind"] == "analyze" else None
        self._changed()
        logs.setup(cfg.run_dir, self.local_debug or self.lib.settings.get("debug_log"))
        logs.set_progress_hook(self._hook)
        awake = self._stay_awake()
        state, error = "done", None
        try:
            for st in job["stages"]:
                if st["state"] == "done":
                    continue
                if self.must_wait(st["name"]):  # the AI is still downloading: let other work go first
                    state = "queued"
                    break
                st.update(state="running", started=time.time(), done=None, total=None, since=None)
                self._time_left(job)
                self._save(force=True)
                logs.info("job %d: %s", jid, st["name"])
                with self._with_machine(cfg, st["name"]) as ready:
                    st["summary"] = self.stages[st["name"]](ready, target, self.lib, job["options"]) or {}
                st.update(state="done", finished=time.time())
                if self._pace:
                    self._pace.learn(st)
                self._save(force=True)
        except logs.Stopped:
            state = self._stop_job.get(jid, "paused")
            self._mark_running(job, "pending")
        except Exception as e:  # a failed stage fails the job; the type and a short message only
            if jid in self._stop_job:  # stopping it is what broke it (the AI goes away when the app quits)
                state = self._stop_job[jid]
                self._mark_running(job, "pending")
            else:
                state = "failed"
                error = f"{type(e).__name__}: {str(e)[:200]}"
                self._mark_running(job, "failed")
            logs.content("job %d failed:\n%s", jid, traceback.format_exc())
        finally:
            logs.set_progress_hook(None)
            if awake:
                awake.terminate()
            self._stop_job.pop(jid, None)
            self._save(force=True)
            self.lib.x("update jobs set state = ?, error = ?, finished = ? where id = ?",
                       (state, error, time.time() if state in ("done", "failed", "cancelled") else None, jid))
            self._current = None
            if state == "done":
                self._then(job)
            self._changed()
        logs.info("job %d: %s", jid, state)
        return self.job(jid)

    @staticmethod
    def _model(cfg: Config) -> str:
        try:
            return cfg.endpoint(None).model
        except Exception:  # no machine chosen yet: describing will say so
            return ""

    def _time_left(self, job: dict) -> None:
        running = next((s for s in job["stages"] if s["state"] == "running"), None)
        if self._pace and running is not None:
            try:
                running["left"] = self._pace.left(job["stages"])
            except (OSError, ValueError, KeyError, TypeError):  # a guess is never worth stopping an analysis for
                running["left"] = None

    def _mark_running(self, job: dict, to: str) -> None:
        for st in job["stages"]:
            if st["state"] == "running":
                st["state"] = to

    def _someone_waits(self) -> bool:
        """Whether the job after this painting is one that somebody asked for (next_job's order). Painting takes minutes: it
        goes ahead of an analysis, and after what someone waits for."""
        rows = self.lib.q("select kind from jobs where state = 'queued' and kind not in ('copy', 'download', 'paint') and not_before <= ? "
                          "order by id limit 1", (time.time(),))
        return bool(rows) and rows[0]["kind"] in PROMPT

    def _then(self, job: dict) -> None:
        """What follows by itself: the next step of a film that makes itself, titles for a new cut, and their pictures."""
        from engine import painter
        d = self.lib.base.models_dir
        if job["kind"] in ("analyze", "story", "plan"):
            for p in self.lib.projects():
                if p["auto"] and job["target"] in (p["id"], *p["events"]):
                    try:
                        self.go_on(p["id"])
                    except (LibraryError, KeyError) as e:
                        logs.warn("a film couldn't go on by itself (%s)", type(e).__name__)
        try:
            if job["kind"] == "story" and job["options"].get("then") == "plan":
                self.project_job("plan", job["target"], {"auto": True})
            if job["kind"] == "plan" and self.lib.settings.get("film", "titles") and (self.lib.project_dir(job["target"]) / "plan.json").exists():
                self.queue("title", job["target"], options={"chapter": 0, "index": 0})
            elif job["kind"] == "chapters" and painter.ready(d):
                self.queue("paint", job["target"])  # one that stepped aside for this finds the new cards too
            elif job["kind"] == "title" and painter.ready(d):
                for old in self.jobs(active_only=True):  # pictures for titles that were replaced
                    if old["kind"] == "paint" and old["target"] == job["target"]:
                        self.cancel(old["id"])
                self.queue("paint", job["target"])
        except (LibraryError, KeyError):
            pass  # one is on its way already, or the film is gone

    def _hook(self, stage: str, done: int | None, total: int | None) -> None:
        job = self._current
        if job is None:
            return
        if job["id"] in self._stop_job:
            raise logs.Stopped()
        if job["kind"] == "paint" and self._someone_waits():
            self._stop_job[job["id"]] = "queued"  # it goes on with this picture afterwards
            raise logs.Stopped()
        running = next((s for s in job["stages"] if s["state"] == "running"), None)
        if done is None:
            if job["kind"] == "paint" and running is not None and running.get("step") != stage:  # painting, or waiting for the graphics card
                running["step"] = stage
                self._save(force=True)
            return
        if running is not None:
            if not running.get("since") or running.get("step") != stage:  # what was done before counts for nothing: it was there already
                running.update({"from": done, "since": time.time()})
            running.update(done=done, total=total, step=stage, last=time.time())
            self._time_left(job)
        self._save()

    def _save(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_write < WRITE_EVERY_S:
            return
        self._last_write = now
        if self._current:
            self.lib.x("update jobs set stages = ? where id = ?",
                       (json.dumps(self._current["stages"]), self._current["id"]))
        self._changed()

    def _stay_awake(self):
        """Keep the computer awake while a job runs (the display may still sleep)."""
        return stay_awake() if self.keep_awake and self.lib.settings.get("keep_awake") else None
