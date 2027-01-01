"""The engine's local API: what the Mac app calls. Listens on 127.0.0.1 only.

Every request needs the X-SimpleCut-Token header (written, readable only by this user, to
<library>/engine.json when the engine starts) and a localhost Host header. The custom header means a
web page in a browser cannot call the API (its request would need a CORS preflight, which is never
granted); the Host check defeats DNS rebinding.

    GET    /health
    GET    /events                      POST /events {name, kind, note}
    GET    /events/{id}                 PATCH /events/{id}    DELETE /events/{id}
    GET    /events/{id}/sources         POST /events/{id}/sources {paths, copy_in?}   DELETE /events/{id}/sources/{sid}
    POST   /events/{id}/files/remove {paths}   take videos out of the event; {copies}: library copies to trash
    GET    /events/{id}/scan            quick file count before analysis
    GET    /events/{id}/summary         what the analysis found (counts)
    GET    /events/{id}/segments        the segment browser rows
    POST   /events/{id}/analyze {when}  "now" | "tonight" | an ISO time
    GET    /projects                    POST /projects {title, events, brief, min_minutes, max_minutes, auto?}
    GET    /projects/{id}               PATCH /projects/{id}  DELETE /projects/{id}
    POST   /projects/{id}/make          do everything up to the cut: analyze, story, cut. DELETE: stop, and leave it to the person
    POST   /projects/{id}/make-again    a new story and cut from a description that changed
    POST   /projects/{id}/story         queue the story proposal (the opening questions)
    GET    /projects/{id}/story         proposal, questions, answers, spec
    PUT    /projects/{id}/story/answers {answers}: applied in code, no model call
    POST   /projects/{id}/plan          queue the cut          GET /projects/{id}/plan
    GET    /projects/{id}/timeline      the cut as it exports: clips on beats, trim limits, beats
    GET    /events/{id}/files           the event page: every video, each step's status, why parts are unusable
    GET    /events/{id}/recordings      the source view: recordings, segments, AI best moments, markers [?project=]
    GET    /events/{id}/markers         marked moments      POST (take, t_in, t_out, note[, project])
    PATCH  /markers/{id}                move, resize or note   DELETE /markers/{id}
    GET    /projects/{id}/markers       each marked moment's state in the cut
    POST   /projects/{id}/markers/{m}/add | skip    DELETE .../skip  bring a skipped one back
    POST   /projects/{id}/render {music?, music_level?, resolution?, format?, bitrate?}
                                                              queue the film (no music: the project's music)
    GET    /projects/{id}/export        how sharp the film's footage is, and clips whose originals are missing
    GET    /music   POST /music {paths}   PATCH /music/{id} {title, license}   DELETE /music/{id}
    GET    /projects/{id}/music         PUT /projects/{id}/music {mode, tracks, level, end_on_music,
                                                                       natural, duck, snap}
    DELETE /projects/{id}/music         back to the suggestion
    GET    /jobs                        GET /jobs/{id}
    POST   /jobs/{id}/pause | resume | cancel
    GET    /jobs/stream                 server-sent events: the active jobs whenever anything changes
    GET    /settings   PATCH /settings  everything in Settings except machines
    GET    /apps                       Ollama and LM Studio on this computer; POST /apps/{id}?model= puts one to work
    GET    /machines [?fresh]           each machine's status, and the one work goes to
    POST   /machines {name, url, model, remote?}   PATCH /machines/{id}   DELETE /machines/{id}
    PUT    /machines/order {ids}        PUT /machines/{id}/key {key}: held in memory, never written
    POST   /machines/check {url}        for the Add machine sheet: where it is, does it answer, its models
    POST   /machines/{id}/test          answers, model, one timed call on a test pattern
    GET    /models                      the built-in AI: models to choose from, what's here, how a download is going
    POST   /models/download {vision?, painter?, film?}   get the helpers that are missing, and this vision model; then test
                                        and use it. The painter comes on its own, then paints titles for `film`
    DELETE /models/{id}                 delete a downloaded vision model
    GET    /storage                     POST /storage/clear {what: previews | models, event?}
    GET    /luts   POST /luts {paths}   DELETE /luts/{id}     camera LUTs (engine/luts.py)
    POST   /luts/cameras {paths}        which cameras some videos are from, and which are in a log profile
    GET    /events/{id}/luts            its cameras and their LUTs   PUT {cameras?, files?}: choose them
    GET    /color/table?exposure=..     a clip's color as a table: 33³ RGB float32, red fastest (engine/color.py)
    GET    /color/cube?exposure=..      the same as a .cube file: {path}
    GET    /titles/picture?text=&note=&place=   a title as a see-through 1280x720 PNG (engine/titles.py)
    GET    /abilities                   what this computer's ffmpeg can do: {steady}
    GET    /privacy                     addresses, model downloads, debug logs, faces
    DELETE /privacy/debug-logs          POST /people/forget
    POST   /projects/{id}/previews      make cleared previews again
    POST   /projects/{id}/songs         the AI picks words to search music with   GET: {searches, songs}
    GET    /music/online?q=&instrumental=   Openverse songs (only when Settings › Music › Find music online is
                                        on); the same words again within a day come from the cache
    POST   /music/online {id}           download one into the library; it's analysed like any added song
    GET    /music/online/shelves?project=&instrumental=   [{key, kind, title, songs}]: this season, three moods,
                                        up to two of the film's themes (picked here; only fixed words are sent)
    GET    /music/online/related/{id}?instrumental=       songs like this one
    GET    /music/online/thumb/{id}     the song's cover picture (cached), 404 when it has none
    GET    /music/online/status         {on, connected, searches_left, limit_reached_until, verified}
    PUT    /music/online/credentials {client_id, client_secret}: the Keychain's Openverse key (null clears);
                                        held in memory, never written
    POST   /music/online/register {email}   connect Openverse: {client_id, client_secret} for the Keychain
    GET    /music/folders               POST /music/folders/rescan {path?}   DELETE /music/folders {path}
"""

from __future__ import annotations

import hmac
import json
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from engine import __version__, apps, color, framing, openings, steady, titles
from engine.jobs import Runner
from engine.library import Library, LibraryError
from engine.music import MusicError
from engine.people import PeopleError

LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def host_of(header: str) -> str:
    """The host part of a Host header: 127.0.0.1:8765 -> 127.0.0.1, [::1]:8765 -> [::1]."""
    if header.startswith("["):
        return header.split("]")[0] + "]"
    return header.rsplit(":", 1)[0] if ":" in header else header


Aspect = Literal["wide", "tall", "classic"]  # 16:9, 9:16 or 4:3


class NewMarker(BaseModel):
    take: str
    t_in: float
    t_out: float | None = None
    note: str = ""
    project: str | None = None  # marked while working in this film: it goes into its cut at once


class MarkerChange(BaseModel):
    take: str | None = None
    t_in: float | None = None
    t_out: float | None = None
    note: str | None = None
    project: str | None = None


class NewEvent(BaseModel):
    name: str
    kind: Literal["trip", "party", "everyday", "other"] = "trip"
    note: str = ""


class EventChange(BaseModel):
    name: str | None = None
    kind: Literal["trip", "party", "everyday", "other"] | None = None
    note: str | None = None


class Sources(BaseModel):
    paths: list[str]
    copy_in: bool = False  # copy them into the library instead of using them where they are


class Files(BaseModel):
    paths: list[str]


class ChooseLuts(BaseModel):
    cameras: dict[str, str | None] | None = None  # camera -> LUT, null for none
    files: dict[str, str | None] | None = None  # one video's path -> LUT, null for none, "" as its camera


class Analyze(BaseModel):
    when: str = "now"


class NewProject(BaseModel):
    title: str
    events: list[str]
    brief: str = ""
    min_minutes: float = 0  # both 0: as long as it needs
    max_minutes: float = 0
    aspect: Aspect = "wide"
    auto: bool = False  # analyze, plan the story and cut without being asked again


class ProjectChange(BaseModel):
    title: str | None = None
    events: list[str] | None = None
    brief: str | None = None
    min_minutes: float | None = None
    max_minutes: float | None = None
    aspect: Aspect | None = None


class ClipPlace(BaseModel):
    chapter: int = 0
    index: int = 0


class Answers(BaseModel):
    answers: dict


class NameCluster(BaseModel):
    name: str | None = None
    person: str | None = None


class Ignore(BaseModel):
    ignored: bool = True


class PersonChange(BaseModel):
    name: str | None = None
    starred: bool | None = None


class AddMusic(BaseModel):
    paths: list[str]


class OnlineSong(BaseModel):
    id: str


class OnlineCredentials(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None


class Register(BaseModel):
    email: str


class TrackChange(BaseModel):
    title: str | None = None
    license: str | None = None


class ProjectMusic(BaseModel):
    mode: str | None = None
    tracks: dict[str, str | None] | None = None
    level: float | None = None
    end_on_music: bool | None = None
    natural: float | None = None
    duck: str | None = None
    snap: bool | None = None


class Merge(BaseModel):
    into: str


class Change(BaseModel):
    instruction: str


class Render(BaseModel):
    music: str | None = None
    music_level: float | None = None
    resolution: Literal["720p", "1080p", "1440p", "4k"] | None = None
    format: Literal["h264", "hevc"] | None = None
    bitrate: float | None = Field(None, ge=1, le=200)  # Mbps; null: right for the size


class NewMachine(BaseModel):
    name: str
    url: str
    model: str
    remote: bool = False
    timeout_s: float | None = None
    extra: dict | None = None


class MachineChange(BaseModel):
    name: str | None = None
    url: str | None = None
    model: str | None = None
    remote: bool | None = None
    timeout_s: float | None = None
    extra: dict | None = None


class Order(BaseModel):
    ids: list[str]


class Key(BaseModel):
    key: str | None = None


class Check(BaseModel):
    url: str
    key: str | None = None


class Download(BaseModel):
    vision: str | None = None  # null: only the helpers
    painter: bool = False  # and what paints title pictures
    film: str | None = None  # the film to paint titles for once it's here


class Clear(BaseModel):
    what: Literal["previews", "models"]
    event: str | None = None


class Folder(BaseModel):
    path: str | None = None


def create_app(lib: Library, runner: Runner, token: str) -> FastAPI:
    app = FastAPI(title="SimpleCut engine", version=__version__, docs_url=None, redoc_url=None)

    def guard(request: Request) -> None:
        if host_of(request.headers.get("host", "")) not in LOCAL_HOSTS:
            raise HTTPException(403, "local requests only")
        if not hmac.compare_digest(request.headers.get("x-simplecut-token", ""), token):
            raise HTTPException(401, "missing or wrong token")

    def call(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except KeyError:
            raise HTTPException(404, "not found") from None
        except (LibraryError, PeopleError, MusicError) as e:
            raise HTTPException(409, str(e)) from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    deps = [Depends(guard)]

    @app.get("/health", dependencies=deps)
    def health():
        return {"ok": True, "version": __version__, "running": runner._current["id"] if runner._current else None,
                "late_started": runner.late_started}

    # --- settings -------------------------------------------------------------------

    @app.get("/settings", dependencies=deps)
    def get_settings():
        return lib.settings.public()

    @app.patch("/settings", dependencies=deps)
    def change_settings(patch: dict):
        out = call(lib.settings.update, patch)
        runner.poke()  # a new tonight time or power rule applies to waiting jobs at once
        return out

    @app.get("/machines", dependencies=deps)
    def machines(fresh: bool = False):
        return lib.machines.list(fresh)

    @app.get("/apps", dependencies=deps)
    def local_apps():
        """Ollama and LM Studio on this computer, and the model of theirs that suits SimpleCut best."""
        have = {apps.at(m["url"]) for m in lib.settings.machines()}
        return [{**a, "added": a["url"] in have} for a in apps.find()]

    @app.post("/apps/{app_id}", status_code=201, dependencies=deps)
    def use_app(app_id: Literal["ollama", "lmstudio"], model: str | None = None):
        return call(apps.connect, lib.settings, app_id, model)

    @app.post("/machines", status_code=201, dependencies=deps)
    def add_machine(body: NewMachine):
        return call(lib.settings.add_machine, body.model_dump(exclude_none=True))

    @app.post("/machines/check", dependencies=deps)
    def check_machine(body: Check):
        return lib.machines.check(body.url, key=body.key)

    @app.put("/machines/order", dependencies=deps)
    def order_machines(body: Order):
        return call(lib.settings.order_machines, body.ids)

    @app.patch("/machines/{mid}", dependencies=deps)
    def change_machine(mid: str, body: MachineChange):
        out = call(lib.settings.update_machine, mid, body.model_dump())
        lib.machines.forget(mid)
        return out

    @app.delete("/machines/{mid}", status_code=204, dependencies=deps)
    def remove_machine(mid: str):
        call(lib.settings.remove_machine, mid)
        lib.machines.forget(mid)

    @app.put("/machines/{mid}/key", status_code=204, dependencies=deps)
    def machine_key(mid: str, body: Key):
        call(lib.settings.set_key, mid, body.key)
        lib.machines.forget(mid)

    @app.post("/machines/{mid}/test", dependencies=deps)
    def test_machine(mid: str):
        return call(lib.machines.test, mid)

    @app.get("/models", dependencies=deps)
    def models():
        from engine import builtin
        return builtin.status(lib, runner)

    @app.post("/models/download", status_code=201, dependencies=deps)
    def download_models(body: Download):
        return call(runner.download, ([body.vision] if body.vision else []) + (["painter"] if body.painter else []), body.film)

    @app.delete("/models/{mid}", dependencies=deps)
    def delete_model(mid: str):
        from engine import builtin
        return {"freed": call(builtin.remove, lib, mid)}

    @app.get("/storage", dependencies=deps)
    def storage():
        from engine import storage as st
        return st.usage(lib)

    @app.post("/storage/clear", dependencies=deps)
    def clear(body: Clear):
        from engine import storage as st
        if body.what == "previews":
            return {"freed": call(st.clear_previews, lib, body.event)}
        return {"freed": call(st.remove_models, lib)}

    @app.get("/privacy", dependencies=deps)
    def privacy():
        from engine import storage as st
        logs_ = st.debug_logs(lib.root)
        return {"machines": lib.settings.machines(), "models": st.models(lib.base.models_dir),
                "debug_logs": {"count": len(logs_), "bytes": sum(p.stat().st_size for p in logs_),
                               "paths": [str(p) for p in logs_]},
                "faces": lib.people.counts(), "music_online": lib.settings.get("music", "online")}

    @app.delete("/privacy/debug-logs", dependencies=deps)
    def delete_debug_logs():
        from engine import storage as st
        gone = st.debug_logs(lib.root)
        for p in gone:
            p.unlink(missing_ok=True)
        return {"deleted": len(gone)}

    @app.post("/people/forget", dependencies=deps)
    def forget_faces():
        return lib.people.forget_all()

    @app.post("/projects/{pid}/previews", status_code=201, dependencies=deps)
    def make_previews(pid: str):
        return call(runner.project_job, "previews", pid)

    @app.get("/music/folders", dependencies=deps)
    def music_folders():
        return lib.music.folders()

    @app.post("/music/folders/rescan", dependencies=deps)
    def rescan_music(body: Folder):
        added = call(lib.music.rescan, body.path)
        if lib.music.pending() and not any(j["kind"] == "music" for j in runner.jobs(active_only=True)):
            call(runner.queue, "music", "library")
        return {"added": len(added)}

    @app.delete("/music/folders", dependencies=deps)
    def unwatch_music(body: Folder):
        return {"removed": call(lib.music.unwatch, body.path or "")}

    @app.get("/events", dependencies=deps)
    def events():
        return lib.events()

    @app.post("/events", status_code=201, dependencies=deps)
    def create_event(body: NewEvent):
        return call(lib.create_event, body.name, body.kind, body.note)

    @app.get("/events/{eid}", dependencies=deps)
    def event(eid: str):
        return call(lib.event, eid)

    @app.patch("/events/{eid}", dependencies=deps)
    def change_event(eid: str, body: EventChange):
        return call(lib.update_event, eid, **body.model_dump())

    @app.delete("/events/{eid}", status_code=204, dependencies=deps)
    def delete_event(eid: str):
        call(lib.delete_event, eid)

    @app.get("/events/{eid}/sources", dependencies=deps)
    def sources(eid: str):
        call(lib.event, eid)
        return lib.sources(eid)

    @app.post("/events/{eid}/sources", dependencies=deps)
    def add_sources(eid: str, body: Sources):
        out = call(lib.add_sources, eid, body.paths, body.copy_in)
        call(runner.copy, eid)
        return out

    @app.post("/events/{eid}/files/remove", dependencies=deps)
    def remove_files(eid: str, body: Files):
        call(lib.event, eid)
        return {"copies": call(lib.footage.remove, eid, body.paths)}

    @app.delete("/events/{eid}/sources/{sid}", dependencies=deps)
    def remove_source(eid: str, sid: int):
        return call(lib.remove_source, eid, sid)

    @app.get("/events/{eid}/scan", dependencies=deps)
    def scan(eid: str):
        call(lib.event, eid)
        return lib.scan(eid)

    @app.get("/events/{eid}/summary", dependencies=deps)
    def summary(eid: str):
        call(lib.event, eid)
        return lib.summary(eid)

    @app.get("/events/{eid}/segments", dependencies=deps)
    def segments(eid: str):
        call(lib.event, eid)
        return lib.segments(eid)

    @app.post("/events/{eid}/analyze", status_code=201, dependencies=deps)
    def analyze(eid: str, body: Analyze):
        return call(runner.analyze, eid, body.when)

    @app.get("/luts", dependencies=deps)
    def luts():
        return lib.luts.list()

    @app.post("/luts", status_code=201, dependencies=deps)
    def add_luts(body: Files):
        return call(lib.luts.add, body.paths)

    @app.delete("/luts/{lut}", status_code=204, dependencies=deps)
    def remove_lut(lut: str):
        call(lib.luts.remove, lut)

    @app.post("/luts/cameras", dependencies=deps)
    def cameras_of(body: Files):
        return call(lib.luts.cameras_of, body.paths)

    @app.get("/events/{eid}/luts", dependencies=deps)
    def event_luts(eid: str):
        return call(lib.luts.cameras, eid)

    @app.put("/events/{eid}/luts", dependencies=deps)
    def choose_luts(eid: str, body: ChooseLuts):
        return call(lib.luts.choose, eid, body.cameras, body.files)

    def _color(request: Request) -> dict:
        try:
            return color.clean({k: v if k == "look" else float(v) for k, v in request.query_params.items()})
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/color/table", dependencies=deps)
    def color_table(request: Request):
        return Response(color.table(_color(request)).astype("<f4").tobytes(), media_type="application/octet-stream")

    @app.get("/color/cube", dependencies=deps)
    def color_cube(request: Request):
        return {"path": str(color.cube(_color(request), lib.color_tables))}

    @app.get("/titles/picture", dependencies=deps)
    def title_picture(text: str = "", note: str = "", place: str = "middle", theme: str = "", aspect: Aspect = "wide"):
        try:
            title = titles.clean({"text": text, "note": note, "place": place, "theme": theme})
            if not title or place in titles.ALONE:
                raise HTTPException(404)
            w, h = framing.size(aspect)
            lines = ",".join(map(str, titles.cuts(title, w, h)))
            return Response(titles.draw(title, w, h), media_type="image/png", headers={"x-lines": lines})
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.get("/titles/themes", dependencies=deps)
    def title_themes():
        return openings.offered()

    @app.get("/titles/themes/{key}", dependencies=deps)
    def title_theme(key: str):
        if key not in openings.themes():
            raise HTTPException(404)
        return FileResponse(openings.folder(key) / "thumb.webp", media_type="image/webp")

    @app.get("/titles/still", dependencies=deps)
    def title_still(theme: str, text: str = "", note: str = "", place: str = "opening", aspect: Aspect = "wide"):
        try:
            t = titles.clean({"text": text or " ", "note": note, "place": place, "theme": theme})
            if not t or place not in titles.ALONE:
                raise HTTPException(404)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return FileResponse(openings.still(theme, t["text"], t["note"], place == "card", lib.color_tables, aspect), media_type="image/jpeg")

    @app.get("/abilities", dependencies=deps)
    def abilities():
        return {"steady": steady.possible()}

    @app.get("/projects/{pid}/takes", dependencies=deps)
    def takes(pid: str):
        return call(lib.takes, pid)

    # --- people ---------------------------------------------------------------------

    @app.get("/people", dependencies=deps)
    def people():
        return lib.people.people()

    @app.patch("/people/{person}", dependencies=deps)
    def update_person(person: str, body: PersonChange):
        return call(lib.people.update, person, name=body.name, starred=body.starred)

    @app.delete("/people/{person}", status_code=204, dependencies=deps)
    def delete_person(person: str):
        call(lib.people.delete, person)

    @app.post("/people/{person}/merge", dependencies=deps)
    def merge_person(person: str, body: Merge):
        return call(lib.people.merge, person, body.into)

    @app.get("/events/{eid}/people", dependencies=deps)
    def event_people(eid: str):
        return call(lib.people.event_clusters, eid)

    @app.post("/events/{eid}/people/{cid}", dependencies=deps)
    def name_cluster(eid: str, cid: str, body: NameCluster):
        return call(lib.people.name, eid, cid, name=body.name, person_id=body.person)

    @app.post("/events/{eid}/people/{cid}/ignore", status_code=204, dependencies=deps)
    def ignore_cluster(eid: str, cid: str, body: Ignore):
        call(lib.people.ignore, eid, cid, body.ignored)

    @app.delete("/events/{eid}/people/{cid}", status_code=204, dependencies=deps)
    def unname_cluster(eid: str, cid: str):
        call(lib.people.unname, eid, cid)

    @app.get("/projects", dependencies=deps)
    def projects():
        return lib.projects()

    @app.post("/projects", status_code=201, dependencies=deps)
    def create_project(body: NewProject):
        p = call(lib.create_project, body.title, body.events, body.brief, body.min_minutes, body.max_minutes, body.aspect)
        return call(runner.make, p["id"]) if body.auto and body.brief.strip() else p

    @app.get("/projects/{pid}", dependencies=deps)
    def project(pid: str):
        return call(lib.project, pid)

    @app.patch("/projects/{pid}", dependencies=deps)
    def change_project(pid: str, body: ProjectChange):
        was = call(lib.project, pid)["aspect"]
        p = call(lib.update_project, pid, **body.model_dump())
        if p["aspect"] != was and p["aspect"] != "wide" and p["has_plan"]:
            call(runner.project_job, "frame", pid)
        return p

    @app.delete("/projects/{pid}", status_code=204, dependencies=deps)
    def delete_project(pid: str):
        call(lib.delete_project, pid)

    @app.post("/projects/{pid}/make", dependencies=deps)
    def make_film(pid: str):
        return call(runner.make, pid)

    @app.post("/projects/{pid}/make-again", dependencies=deps)
    def make_again(pid: str):
        return call(runner.make_again, pid)

    @app.delete("/projects/{pid}/make", dependencies=deps)
    def stop_making(pid: str):
        return call(runner.stop_making, pid)

    @app.post("/projects/{pid}/story", status_code=201, dependencies=deps)
    def propose_story(pid: str):
        return call(runner.project_job, "story", pid)

    @app.get("/projects/{pid}/story", dependencies=deps)
    def story(pid: str):
        return call(lib.story, pid)

    @app.put("/projects/{pid}/story/answers", dependencies=deps)
    def answer(pid: str, body: Answers):
        return call(lib.answer_story, pid, body.answers)

    @app.post("/projects/{pid}/plan", status_code=201, dependencies=deps)
    def make_plan(pid: str):
        return call(runner.project_job, "plan", pid)

    @app.get("/projects/{pid}/plan", dependencies=deps)
    def plan(pid: str):
        return call(lib.plan, pid)

    @app.post("/projects/{pid}/plan/edit", dependencies=deps)
    def edit_plan(pid: str, op: dict):
        return call(lib.edit_plan, pid, op)

    @app.post("/projects/{pid}/change", status_code=201, dependencies=deps)
    def change(pid: str, body: Change):
        return call(runner.project_job, "change", pid, {"instruction": body.instruction})

    @app.post("/projects/{pid}/titles", status_code=201, dependencies=deps)
    def suggest_titles(pid: str, body: ClipPlace):
        return call(runner.project_job, "title", pid, body.model_dump())

    @app.get("/projects/{pid}/titles", dependencies=deps)
    def last_titles(pid: str):
        return call(lib.last_titles, pid)

    @app.post("/projects/{pid}/chapters", status_code=201, dependencies=deps)
    def suggest_chapters(pid: str):
        return call(runner.project_job, "chapters", pid)

    @app.get("/projects/{pid}/chapters", dependencies=deps)
    def last_chapters(pid: str):
        return call(lib.last_chapters, pid)

    @app.post("/projects/{pid}/songs", status_code=201, dependencies=deps)
    def suggest_songs(pid: str):
        return call(runner.project_job, "songs", pid)

    @app.get("/projects/{pid}/songs", dependencies=deps)
    def suggested_songs(pid: str, instrumental: bool = False):
        return call(lib.music.suggested_songs, pid, instrumental)

    @app.get("/projects/{pid}/change", dependencies=deps)
    def last_change(pid: str):
        return call(lib.last_change, pid)

    # --- markers and the source view ---------------------------------------------------------

    @app.get("/events/{eid}/files", dependencies=deps)
    def event_files(eid: str):
        return call(lib.event_files, eid)

    @app.get("/events/{eid}/recordings", dependencies=deps)
    def recordings(eid: str, project: str | None = None):
        return call(lib.recordings, eid, project)

    @app.get("/events/{eid}/markers", dependencies=deps)
    def event_markers(eid: str):
        return call(lib.markers.list, eid)

    @app.post("/events/{eid}/markers", status_code=201, dependencies=deps)
    def add_marker(eid: str, body: NewMarker):
        return call(lib.add_marker, eid, body.take, body.t_in, body.t_out, body.note, body.project)

    @app.patch("/markers/{mid}", dependencies=deps)
    def update_marker(mid: str, body: MarkerChange):
        changes = body.model_dump(exclude_unset=True)
        project = changes.pop("project", None)
        return call(lib.update_marker, mid, project, **changes)

    @app.delete("/markers/{mid}", dependencies=deps)
    def delete_marker(mid: str, project: str | None = None):
        return call(lib.delete_marker, mid, project)

    @app.get("/projects/{pid}/markers", dependencies=deps)
    def project_markers(pid: str):
        return call(lib.project_markers, pid)

    @app.post("/projects/{pid}/markers/{mid}/add", dependencies=deps)
    def add_marked_moment(pid: str, mid: str):
        return call(lib.edit_plan, pid, {"op": "add_marker", "marker": mid})

    @app.post("/projects/{pid}/markers/{mid}/skip", dependencies=deps)
    def skip_marked_moment(pid: str, mid: str):
        return call(lib.edit_plan, pid, {"op": "skip_marker", "marker": mid})

    @app.delete("/projects/{pid}/markers/{mid}/skip", dependencies=deps)
    def unskip_marked_moment(pid: str, mid: str):
        return call(lib.edit_plan, pid, {"op": "unskip_marker", "marker": mid})

    @app.get("/projects/{pid}/timeline", dependencies=deps)
    def project_timeline(pid: str):
        from engine.timeline import timeline
        return call(timeline, lib, pid)

    @app.get("/projects/{pid}/plan/candidates", dependencies=deps)
    def plan_candidates(pid: str, chapter: int, index: int):
        return call(lib.plan_candidates, pid, chapter, index)

    @app.get("/projects/{pid}/export", dependencies=deps)
    def export_info(pid: str):
        from engine.export import info
        return call(info, lib, pid)

    @app.post("/projects/{pid}/render", status_code=201, dependencies=deps)
    def render(pid: str, body: Render):
        opts = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None or k == "bitrate"}
        return call(runner.project_job, "render", pid, opts)

    # --- music ----------------------------------------------------------------------

    @app.get("/music", dependencies=deps)
    def music():
        return lib.music.tracks()

    @app.post("/music", status_code=201, dependencies=deps)
    def add_music(body: AddMusic):
        added = call(lib.music.add, body.paths)
        for p in body.paths:  # a folder becomes a watched folder (Settings > Music)
            from pathlib import Path
            if Path(p).is_dir():
                lib.music.watch(str(Path(p).resolve()))
        if lib.music.pending() and not any(j["kind"] == "music" for j in runner.jobs(active_only=True)):
            call(runner.queue, "music", "library")
        return added

    @app.get("/music/online", dependencies=deps)
    def search_music_online(q: str = "", instrumental: bool = False):
        return call(lib.music.search_online, q, instrumental)

    @app.get("/music/online/shelves", dependencies=deps)
    def music_shelves(project: str | None = None, instrumental: bool = False):
        return call(lib.music.online_shelves, project or None, instrumental)

    @app.get("/music/online/related/{sid}", dependencies=deps)
    def related_music(sid: str, instrumental: bool = False):
        return call(lib.music.related_online, sid, instrumental)

    @app.get("/music/online/thumb/{sid}", dependencies=deps)
    def music_thumb(sid: str):
        data, kind = call(lib.music.online_thumb, sid)
        return Response(data, media_type=kind, headers={"Cache-Control": "private, max-age=604800"})

    @app.get("/music/online/status", dependencies=deps)
    def music_online_status():
        return lib.music.online_status()

    @app.put("/music/online/credentials", status_code=204, dependencies=deps)
    def music_online_credentials(body: OnlineCredentials):
        call(lib.music.set_online_credentials, body.client_id, body.client_secret)

    @app.post("/music/online/register", dependencies=deps)
    def music_online_register(body: Register):
        return call(lib.music.register_online, body.email)

    @app.post("/music/online", status_code=201, dependencies=deps)
    def add_music_online(body: OnlineSong):
        track = call(lib.music.add_online, body.id)
        if lib.music.pending() and not any(j["kind"] == "music" for j in runner.jobs(active_only=True)):
            call(runner.queue, "music", "library")
        return track

    @app.patch("/music/{tid}", dependencies=deps)
    def change_track(tid: str, body: TrackChange):
        return call(lib.music.update, tid, title=body.title, license=body.license)

    @app.delete("/music/{tid}", status_code=204, dependencies=deps)
    def delete_track(tid: str):
        call(lib.music.delete, tid)

    @app.get("/projects/{pid}/music", dependencies=deps)
    def project_music(pid: str):
        return call(lib.music.project_music, pid)

    @app.put("/projects/{pid}/music", dependencies=deps)
    def set_project_music(pid: str, body: ProjectMusic):
        return call(lib.music.set_project_music, pid, mode=body.mode, tracks=body.tracks, level=body.level,
                    end_on_music=body.end_on_music, natural=body.natural, duck=body.duck, snap=body.snap)

    @app.delete("/projects/{pid}/music", dependencies=deps)
    def suggested_music(pid: str):
        return call(lib.music.use_suggestion, pid)

    @app.get("/jobs", dependencies=deps)
    def jobs(active: bool = False):
        return runner.jobs(active_only=active)

    @app.get("/jobs/stream", dependencies=deps)
    async def stream(request: Request, once: bool = False):
        async def events():
            seen = -1
            while not await request.is_disconnected():
                if seen != runner.version:
                    seen = runner.version
                    yield f"data: {json.dumps(runner.jobs(active_only=True))}\n\n"
                    if once:
                        return
                elif await run_in_threadpool(runner.wait_for_change, seen, 15.0) == seen:
                    yield ": keep-alive\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/jobs/{jid}", dependencies=deps)
    def job(jid: int):
        return call(runner.job, jid)

    @app.post("/jobs/{jid}/{action}", dependencies=deps)
    def act(jid: int, action: Literal["pause", "resume", "cancel"]):
        return call({"pause": runner.pause, "resume": runner.resume, "cancel": runner.cancel}[action], jid)

    return app
