from __future__ import annotations

import json
import re
from pathlib import Path
import time
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fake_llama import FakeLlama, user_text
from engine.api import create_app, host_of
from engine.jobs import Runner, stage_describe, tonight
from engine.library import Library, LibraryError
from spike import ff, links, logs
from spike.audio import TAG_NAMES, run_audio
from spike.config import Config, Endpoint


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


@pytest.fixture
def footage(tmp_path):
    d = tmp_path / "card"
    (d / "DCIM").mkdir(parents=True)
    for n in ("a.mp4", "b.MOV", "c.insv", ".hidden.mp4"):
        (d / "DCIM" / n).write_bytes(b"x" * 10)
    return d


def fake_stages(log, fail=None, pause_in=None, runner_box=None):
    def make(name):
        def run(cfg, event, lib, options=None):
            log.append(name)
            for i in range(3):
                logs.progress(name, i, 3)
                if name == pause_in and i == 1:
                    runner_box[0].pause(runner_box[0]._current["id"])
            if name == fail:
                raise RuntimeError("boom")
            return {"n": len(log)}
        return run
    return {n: make(n) for n in ("ingest", "shots", "audio", "faces", "describe")}


# --- library --------------------------------------------------------------------

def test_events_and_sources(lib, footage, tmp_path):
    e = lib.create_event("Lake trip", "trip")
    assert e["analysis"] == "not_analysed" and e["sources"] == 0
    srcs = lib.add_sources(e["id"], [str(footage), str(footage)])  # the same folder twice: once
    assert len(srcs) == 1 and links.is_link(lib.event_dir(e["id"]) / "sources" / "card")
    other = tmp_path / "other" / "card"
    (other / "x").mkdir(parents=True)
    (other / "x" / "d.mp4").write_bytes(b"y")
    assert [s["link"] for s in lib.add_sources(e["id"], [str(other)])] == ["card", "card 2"]
    assert lib.scan(e["id"]) == {"files": 3, "bytes": 21, "skipped": 1, "offline_sources": 0}
    with pytest.raises(LibraryError):
        lib.add_sources(e["id"], ["relative/path"])
    with pytest.raises(LibraryError):
        lib.add_sources(e["id"], [str(lib.root)])
    with pytest.raises(LibraryError):
        lib.create_event("x", "wedding")
    assert lib.update_event(e["id"], name="Lake Tahoe")["name"] == "Lake Tahoe"
    lib.remove_source(e["id"], srcs[0]["id"])
    assert footage.exists() and len(lib.sources(e["id"])) == 1
    lib.delete_event(e["id"])
    assert not lib.event_dir(e["id"]).exists() and (other / "x" / "d.mp4").exists()  # footage untouched
    assert lib.events() == []


def test_the_event_page_lists_files_and_recordings(lib, footage):
    e = lib.create_event("Lake trip", "trip")
    lib.add_sources(e["id"], [str(footage)])
    before = lib.event_files(e["id"])  # before analysis: every video file is new
    assert [f["name"] for f in before["new_files"]] == ["a.mp4", "b.MOV"] and before["recordings"] == []
    assert before["new_files"][0]["path"] == str(footage.resolve() / "DCIM" / "a.mp4") and before["new_files"][0]["online"]

    d = lib.event_dir(e["id"])  # as if analysed: a.mp4 is recording T001, b.MOV came later
    (d / "takes.json").write_text(json.dumps([{"id": "T001", "camera": "Cam", "created": "2026-07-01T10:00:00",
                                               "duration": 12.0, "parts": [{"path": "card/DCIM/a.mp4", "offset": 0,
                                                                            "duration": 12.0}],
                                               "gps": None, "orientation": "landscape", "hdr": None, "key": "k",
                                               "proxy": "proxies/T001.mp4"}]), encoding="utf-8")
    (d / "shots.jsonl").write_text(json.dumps({"id": "T001.01", "take": "T001", "start": 0, "end": 12}) + "\n", encoding="utf-8")
    after = lib.event_files(e["id"])
    rec = after["recordings"][0]
    assert (rec["id"], rec["camera"], rec["segments"], rec["unusable"], rec["films"]) == ("T001", "Cam", 1, 0, [])
    assert rec["steps"]["described"] == "waiting" and rec["problems"] == []  # not looked at yet isn't unusable
    assert rec["files"][0]["name"] == "a.mp4" and rec["files"][0]["source"] == lib.sources(e["id"])[0]["id"]
    assert [f["name"] for f in after["new_files"]] == ["b.MOV"] and after["offline_sources"] == []


def test_brief_comes_from_the_event(lib):
    e = lib.create_event("Mia's birthday", "party", "Grandma visits.")
    assert lib.brief(e).startswith("A film of Mia's birthday (a celebration).")
    assert lib.brief(e).endswith("Grandma visits.")


# --- runner ---------------------------------------------------------------------

def test_job_runs_every_stage_and_records_summaries(lib, footage):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(footage)])
    log = []
    runner = Runner(lib, fake_stages(log), keep_awake=False)
    with pytest.raises(LibraryError):
        runner.analyze(lib.create_event("Empty")["id"])  # no footage yet
    job = runner.analyze(e["id"])
    assert lib.event(e["id"])["analysis"] == "queued"
    with pytest.raises(LibraryError):
        runner.analyze(e["id"])  # one analysis per event at a time
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done" and log == ["ingest", "shots", "audio", "faces", "describe"]
    assert [s["summary"]["n"] for s in job["stages"]] == [1, 2, 3, 4, 5]
    assert all(s["state"] == "done" and s["done"] == 2 and s["total"] == 3 for s in job["stages"])
    assert lib.event(e["id"])["analysis"] == "ready"


def test_pause_then_resume_skips_finished_stages(lib, footage):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(footage)])
    log, box = [], []
    runner = Runner(lib, fake_stages(log, pause_in="audio", runner_box=box), keep_awake=False)
    box.append(runner)
    job = runner.analyze(e["id"])
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "paused" and lib.event(e["id"])["analysis"] == "paused"
    assert [s["state"] for s in job["stages"]] == ["done", "done", "pending", "pending", "pending"]
    runner.stages = fake_stages(log)
    runner.resume(job["id"])
    runner.run_until_idle()
    assert runner.job(job["id"])["state"] == "done"
    assert log == ["ingest", "shots", "audio", "audio", "faces", "describe"]


def test_failure_records_the_type_and_resume_retries_the_stage(lib, footage):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(footage)])
    log = []
    runner = Runner(lib, fake_stages(log, fail="shots"), keep_awake=False)
    job = runner.analyze(e["id"])
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "failed" and job["error"] == "RuntimeError: boom"
    assert [s["state"] for s in job["stages"]] == ["done", "failed", "pending", "pending", "pending"]
    runner.stages = fake_stages(log)
    runner.resume(job["id"])
    runner.run_until_idle()
    assert runner.job(job["id"])["state"] == "done" and log == ["ingest", "shots", "shots", "audio", "faces", "describe"]


def test_tonight_waits_and_a_crashed_job_resumes(lib, footage):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(footage)])
    runner = Runner(lib, fake_stages([]), keep_awake=False)
    job = runner.analyze(e["id"], "tonight")
    assert lib.event(e["id"])["analysis"] == "scheduled"
    nxt, wait = runner.next_job()
    assert nxt is None and 0 < wait <= 24 * 3600
    assert datetime.fromtimestamp(tonight(1, datetime(2026, 12, 12, 23, 0))) == datetime(2026, 12, 13, 1, 0)
    assert datetime.fromtimestamp(tonight(1, datetime(2026, 12, 12, 0, 30))) == datetime(2026, 12, 12, 1, 0)
    runner.cancel(job["id"])
    assert lib.event(e["id"])["analysis"] == "not_analysed"
    job = runner.analyze(e["id"])
    lib.x("update jobs set state = 'running' where id = ?", (job["id"],))  # the engine died mid-job
    again = Runner(lib, keep_awake=False)
    again.recover()  # as it does on starting to work
    assert again.job(job["id"])["state"] == "queued"


@pytest.mark.slow
def test_real_stages_on_the_fixtures(lib, media):
    """Ingest and shots for real; audio and describe with fake models."""
    def respond(payload, i):
        d = float(re.search(r"This shot is ([\d.]+) seconds", user_text(payload)).group(1))
        assert "A film of Fixture trip" in user_text(payload)
        return json.dumps({
            "summary": "pattern", "people": [], "setting": "studio", "place": None, "emotion": "calm",
            "focus": "people", "moment_type": "play", "best_span": {"start": 0.0, "end": round(min(d, 2.0), 2)},
            "brief_fit": 4, "fit_reason": "fixture", "usable": True, "quality_issue": None})

    def tagger(wins):
        s = np.zeros((len(wins), len(TAG_NAMES)), dtype=np.float32)
        s[:, TAG_NAMES.index("laughter")] = 0.9
        return s

    stages = {"audio": lambda cfg, ev, lb, opts=None: {"segments": len(run_audio(cfg, tagger=tagger, whisper="none"))}}
    with FakeLlama(respond) as fake:
        lib.base.endpoints = [Endpoint(name="fake", url=fake.url)]
        stages["describe"] = stage_describe
        e = lib.create_event("Fixture trip")
        lib.add_sources(e["id"], [str(media["trip"])])
        runner = Runner(lib, stages, keep_awake=False)
        job = runner.analyze(e["id"])
        runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    s = lib.summary(e["id"])
    assert sum(s["per_day"].values()) > 0 and s["used_by"] == []
    assert s["recordings"] > 0 and s["described"] == s["strong"] > 0 and s["sound_tags"]["laughter"] > 0
    rows = lib.segments(e["id"])
    assert len(rows) == s["described"] and rows[0]["sound"] == ["laughter"]
    assert all(Path(r["proxy"]).is_file() for r in rows)
    assert Path(s["poster"]["proxy"]).is_file() and s["poster"]["at"] > 0
    # a second run reuses every cache
    t0 = time.monotonic()
    lib.x("update jobs set state = 'done'")
    job2 = runner.analyze(e["id"])
    with FakeLlama(lambda p, i: pytest.fail("describe should be cached")) as fake:
        lib.base.endpoints = [Endpoint(name="fake", url=fake.url)]
        runner.run_until_idle()
    assert runner.job(job2["id"])["state"] == "done" and time.monotonic() - t0 < 30

    # then a film from it: story (fake model), a baseline plan, and a real render with the fixture music
    from spike.plan import run_plan
    from spike.story import PROPOSAL_SCHEMA
    from test_story import PROPOSAL
    proj = lib.create_project("Fixture film", [e["id"]], "A short test film.", 1, 2)

    def story_reply(payload, i):
        assert payload["response_format"]["json_schema"]["schema"] == PROPOSAL_SCHEMA
        return json.dumps(PROPOSAL)

    with FakeLlama(story_reply) as fake:
        lib.base.endpoints = [Endpoint(name="fake", url=fake.url)]
        job = runner.project_job("story", proj["id"])
        runner.run_until_idle()
    assert runner.job(job["id"])["state"] == "done", runner.job(job["id"])["error"]
    story = lib.story(proj["id"])
    assert story["questions"][0]["id"] == "balance"
    assert (story["spec"]["min_minutes"], story["spec"]["max_minutes"]) == (1, 2)  # the project's length
    run_plan(lib.project_config(proj["id"]), "A short test film.", lib.project_spec(proj["id"]), baseline=True)
    job = runner.project_job("render", proj["id"], {"music": str(media["root"] / "music.wav")})
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    assert job["stages"][-1]["summary"]["clips"] > 0 and lib.project(proj["id"])["has_render"]
    saved = Path(job["stages"][-1]["summary"]["saved"])  # a copy in the export folder, named after the project
    done = job["stages"][-1]["summary"]
    assert (done["resolution"], done["from_previews"]) == ("1080p", 0) and done["bytes"] == saved.stat().st_size
    v = next(s for s in ff.probe(saved)["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1920, 1080)
    assert saved.is_file() and saved.parent == lib.settings.export_folder() and saved.suffix == ".mp4"

    # the originals go missing: said beforehand, and only 720p can still be made
    from engine.export import info
    assert info(lib, proj["id"])["missing"] == 0 and info(lib, proj["id"])["height"] >= 720
    links = lib.event_dir(e["id"]) / "sources"
    links.rename(links.with_name("away"))
    assert info(lib, proj["id"])["missing"] == done["clips"]
    job = runner.project_job("render", proj["id"], {"music": str(media["root"] / "music.wav")})
    runner.run_until_idle()
    assert "720p" in runner.job(job["id"])["error"]
    links.with_name("away").rename(links)

    # and over the project's music from the library: a bed built from the track, its analysed beats
    lib.music.add([str(media["root"] / "music.wav")])
    runner.queue("music", "library")
    runner.run_until_idle()
    assert lib.music.tracks()[0]["bpm"] == pytest.approx(120, abs=2)
    job = runner.project_job("render", proj["id"])
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    assert job["stages"][-1]["summary"]["tracks"] == 1 and job["stages"][-1]["summary"]["snapped"] > 0
    first = Path(job["stages"][-1]["summary"]["saved"])
    assert first.name == "Fixture film 2.mp4"  # never over the first export

    # with no music at all: the film's own sound, levelled like any other
    assert not lib.music.set_project_music(proj["id"], tracks={"*": None})["ready"]
    silent = runner.project_job("render", proj["id"])
    runner.run_until_idle()
    silent = runner.job(silent["id"])
    assert silent["state"] == "done", silent["error"]
    assert silent["stages"][-1]["summary"]["tracks"] == 0
    own = Path(silent["stages"][-1]["summary"]["saved"])
    assert float(ff.loudness("-i", own, "-af", "loudnorm=print_format=json", "-f", "null", "-")["input_i"]) > -40
    own.unlink()
    lib.music.use_suggestion(proj["id"])

    # the timeline is the cut as that export made it: the same clips, snaps and length
    from engine.timeline import timeline
    tl = timeline(lib, proj["id"])
    summary = job["stages"][-1]["summary"]
    assert len(tl["clips"]) == summary["clips"] and sum(c["snapped"] for c in tl["clips"]) == summary["snapped"]
    assert tl["runtime_s"] == pytest.approx(summary["minutes"] * 60, abs=1) and tl["beats"]
    pieces = lib.music.project_music(proj["id"])["pieces"]  # the music lasts as long as the film, not as long as the plan
    assert pieces[0]["at"] == 0 and pieces[-1]["at"] + pieces[-1]["length"] == pytest.approx(tl["runtime_s"], abs=0.02)
    starts = [c["start"] for c in tl["clips"]]
    assert starts[0] == 0 and all(b > a for a, b in zip(starts, starts[1:]))
    c0 = tl["clips"][0]
    assert c0["min_in"] <= c0["in"] < c0["out"] <= c0["max_out"]
    # an opening title and words over a clip: the film is that much longer, and the export has the timeline's length
    from engine import openings
    theme = next(iter(openings.themes()))
    lib.edit_plan(proj["id"], {"op": "title", "chapter": 0, "index": 0, "text": "Fixture film", "note": "March", "place": "opening", "theme": theme})
    lib.edit_plan(proj["id"], {"op": "title", "chapter": len(json.loads((lib.project_dir(proj["id"]) / "plan.json").read_text(encoding="utf-8"))["chapters"]) - 1, "index": 0,
                               "text": "The end", "theme": theme})
    t1 = timeline(lib, proj["id"])
    opening = t1["clips"][0]["opening"]
    assert opening["start"] == 0 and 4.3 < opening["length"] < 5.7 and t1["clips"][0]["start"] == opening["length"]
    assert Path(opening["path"]).exists() and t1["clips"][1]["opening"] is None
    assert any(abs(b - opening["length"]) < 0.04 for b in t1["beats"])
    job = runner.project_job("render", proj["id"])
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    assert job["stages"][-1]["summary"]["minutes"] * 60 == pytest.approx(t1["runtime_s"], abs=0.7)
    film = Path(job["stages"][-1]["summary"]["saved"])
    shown = ff.read_frames(film, width=160, height=90)[[60, 120]].astype(int)
    drawn = ff.read_frames(Path(opening["path"]), width=160, height=90)[[60, 120]].astype(int)
    assert np.abs(shown - drawn).mean() < 3  # the export shows the opening the preview showed
    lib.edit_plan(proj["id"], {"op": "undo"})
    lib.edit_plan(proj["id"], {"op": "undo"})

    # a clip trimmed by hand keeps its edges, off the beat
    lib.edit_plan(proj["id"], {"op": "trim", "chapter": c0["chapter"], "index": c0["index"],
                               "in": c0["in"], "out": round(c0["out"] - 0.37, 2)})
    t2 = timeline(lib, proj["id"])["clips"][0]
    assert t2["trimmed"] and not t2["snapped"] and t2["length"] == pytest.approx(c0["length"] - 0.37, abs=0.04)

    # previews cleared in Settings are made again before the next export
    from engine.storage import clear_previews
    assert clear_previews(lib) > 0 and not any(Path(t["proxy"]).exists() for t in lib.takes(proj["id"]))
    job = runner.project_job("render", proj["id"])
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    assert job["stages"][0]["summary"]["events"] == 1 and all(Path(t["proxy"]).exists() for t in lib.takes(proj["id"]))


# --- API -------------------------------------------------------------------------

def client(lib, runner, host="127.0.0.1:8765", token="t0ken"):
    c = TestClient(create_app(lib, runner, "t0ken"), base_url=f"http://{host}")
    c.headers["X-SimpleCut-Token"] = token
    return c


def test_api_refuses_without_token_or_from_another_host(lib):
    runner = Runner(lib, keep_awake=False)
    assert client(lib, runner, token="wrong").get("/health").status_code == 401
    assert client(lib, runner, host="evil.example:8765").get("/health").status_code == 403
    assert client(lib, runner).get("/health").json()["ok"] is True
    assert client(lib, runner, host="localhost:8765").get("/health").status_code == 200
    assert [host_of(h) for h in ("127.0.0.1:8765", "[::1]:8765", "localhost")] == ["127.0.0.1", "[::1]", "localhost"]


def test_api_event_to_analysis(lib, footage):
    log = []
    runner = Runner(lib, fake_stages(log), keep_awake=False)
    c = client(lib, runner)
    r = c.post("/events", json={"name": "Lake trip", "kind": "trip"})
    assert r.status_code == 201
    eid = r.json()["id"]
    assert c.post("/events", json={"name": "x", "kind": "wedding"}).status_code == 422
    assert c.post(f"/events/{eid}/analyze", json={"when": "now"}).status_code == 409  # no footage yet
    assert len(c.post(f"/events/{eid}/sources", json={"paths": [str(footage)]}).json()) == 1
    assert c.get(f"/events/{eid}/scan").json()["files"] == 2  # the .insv raw 360 file is skipped
    job = c.post(f"/events/{eid}/analyze", json={"when": "now"}).json()
    assert job["state"] == "queued"
    stream = c.get("/jobs/stream", params={"once": True})
    assert stream.text.startswith("data: ") and json.loads(stream.text[6:])[0]["id"] == job["id"]
    assert c.post(f"/jobs/{job['id']}/pause").json()["state"] == "paused"
    assert c.post(f"/jobs/{job['id']}/resume").json()["state"] == "queued"
    runner.run_until_idle()
    assert c.get(f"/jobs/{job['id']}").json()["state"] == "done"
    assert c.get(f"/events/{eid}").json()["analysis"] == "ready"
    assert c.get("/jobs", params={"active": True}).json() == []
    assert c.get("/events/nope").status_code == 404
    assert c.post(f"/jobs/{job['id']}/explode").status_code == 422
    assert c.delete(f"/events/{eid}").status_code == 204 and footage.exists()


def test_describe_stage_fails_when_nothing_was_described(lib, monkeypatch):
    import spike.describe
    from engine.jobs import StageError
    monkeypatch.setattr(spike.describe, "run_describe",
                        lambda cfg, ctx: [{"desc": None, "error": "request failed: ConnectTimeout"}] * 3)
    e = lib.create_event("Trip")
    with pytest.raises(StageError, match="ConnectTimeout"):
        stage_describe(lib.event_config(e["id"]), e, lib, {})


# --- projects ---------------------------------------------------------------------

def fake_workspace(lib, name, n=2):
    """An event whose analysis files exist (written by hand), as if it had been analysed."""
    e = lib.create_event(name)
    d = lib.event_dir(e["id"])
    (d / "proxies").mkdir()
    takes, cat = [], []
    for i in range(1, n + 1):
        tid = f"T{i:03d}"
        takes.append({"id": tid, "key": f"k{i}", "proxy": f"proxies/k{i}.mp4", "duration": 10.0})
        cat.append({"id": f"{tid}.01", "take": tid, "start": 0.0, "end": 8.0, "duration": 8.0,
                    "time": f"2026-07-1{i}T10:00:00+00:00", "desc": {"brief_fit": 4, "focus": "people"}})
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")
    (d / "shots.jsonl").write_text("".join(json.dumps({"id": r["id"], "take": r["take"], "dup_of": None}) + "\n"
                                           for r in cat), encoding="utf-8")
    (d / "audio.jsonl").write_text(json.dumps({"id": cat[0]["id"], "events": []}) + "\n", encoding="utf-8")
    lib.x("insert into jobs (kind, target, state, created) values ('analyze', ?, 'done', 0)", (e["id"],))
    return lib.event(e["id"])


def test_projects_and_assembling_their_events(lib):
    a, b = fake_workspace(lib, "Trip"), fake_workspace(lib, "Party", 1)
    with pytest.raises(LibraryError):
        lib.create_project("Film", [])
    with pytest.raises(KeyError):
        lib.create_project("Film", ["nope"])
    p = lib.create_project("Film", [a["id"]], "Our trip.", 10, 7)
    assert (p["min_minutes"], p["max_minutes"]) == (7, 10) and p["events_ready"] and not p["has_story"]
    assert p["poster"] == lib.summary(a["id"])["poster"]  # the event's until there is a cut
    with pytest.raises(LibraryError):
        lib.delete_event(a["id"])  # a project uses it

    assert lib.assemble(p["id"]) == {"events": 1, "segments": 2, "minutes": 0.3}
    d = lib.project_dir(p["id"])
    takes = json.loads((d / "takes.json").read_text(encoding="utf-8"))
    assert [t["id"] for t in takes] == ["T001", "T002"]  # one event keeps its ids
    assert takes[0]["proxy"] == str((lib.event_dir(a["id"]) / "proxies/k1.mp4").resolve())

    p = lib.update_project(p["id"], events=[a["id"], b["id"]], title="Summer")
    assert p["title"] == "Summer" and p["events"] == [a["id"], b["id"]]
    assert lib.assemble(p["id"])["segments"] == 3
    ids = [json.loads(x)["id"] for x in (d / "catalog.jsonl").read_text(encoding="utf-8").splitlines()]
    assert ids == ["AT001.01", "AT002.01", "BT001.01"]
    shots = [json.loads(x) for x in (d / "shots.jsonl").read_text(encoding="utf-8").splitlines()]
    assert shots[2]["take"] == "BT001" and json.loads((d / "audio.jsonl").read_text(encoding="utf-8").splitlines()[1])["id"] == "BT001.01"
    (d / "takes.json").unlink()
    takes = lib.takes(p["id"])  # assembles when needed; paths are absolute
    assert [t["id"] for t in takes] == ["AT001", "AT002", "BT001"] and all(Path(t["proxy"]).is_absolute() for t in takes)

    lib.delete_project(p["id"])
    assert not d.exists() and lib.projects() == []
    lib.delete_event(a["id"])  # free again


def test_story_answers_apply_without_a_model(lib):
    from spike.story import check_proposal, questions
    from test_story import CAT, PROPOSAL
    e = fake_workspace(lib, "Trip")
    p = lib.create_project("Film", [e["id"]])
    assert lib.story(p["id"]) is None
    with pytest.raises(LibraryError):
        lib.answer_story(p["id"], {"tone": "calm"})
    prop, notes = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    qs = questions(prop, 0.3)
    (lib.project_dir(p["id"]) / "story-proposal.json").write_text(json.dumps(
        {"proposal": prop, "questions": qs, "answers": {}, "notes": notes, "places_ceiling": 0.3}), encoding="utf-8")
    with pytest.raises(LibraryError):
        lib.answer_story(p["id"], {"colour": "red"})
    s = lib.answer_story(p["id"], {"tone": "calm", "chapters": [0]})
    assert s["spec"]["tone"] == "calm" and [c["name"] for c in s["spec"]["chapters"]] == ["Arrival"]
    s = lib.answer_story(p["id"], {"minutes": [3, 4]})  # earlier answers are kept
    assert s["spec"]["tone"] == "calm" and (s["spec"]["min_minutes"], s["spec"]["max_minutes"]) == (3, 4)
    assert lib.project(p["id"])["has_story"]


def test_looking_at_the_jobs_leaves_a_running_one_alone(lib):
    e = lib.create_event("Trip")
    runner = Runner(lib, keep_awake=False)
    lib.x("insert into jobs (kind, target, state, not_before, created, stages, options) values "
          "('analyze', ?, 'running', 0, 0, '[]', '{}')", (e["id"],))
    assert Runner(lib, keep_awake=False).jobs()[0]["state"] == "running"  # another process, only listing
    runner.recover()
    assert runner.jobs()[0]["state"] == "queued"


def test_project_jobs_need_analysed_events_and_a_story(lib, footage):
    ready = fake_workspace(lib, "Trip")
    fresh = lib.create_event("Fresh")
    log = []
    stages = {k: (lambda k: lambda cfg, t, lb, o=None: log.append((k, t["id"], o)) or {"ok": 1})(k)
              for k in ("assemble", "story", "plan", "render")}
    runner = Runner(lib, stages, keep_awake=False)
    p_wait = lib.create_project("Not yet", [ready["id"], fresh["id"]])
    with pytest.raises(LibraryError, match="analyse"):
        runner.project_job("story", p_wait["id"])
    p = lib.create_project("Film", [ready["id"]])
    with pytest.raises(LibraryError, match="story"):
        runner.project_job("plan", p["id"])
    job = runner.project_job("story", p["id"])
    assert [s["name"] for s in job["stages"]] == ["assemble", "story"]
    runner.run_until_idle()
    assert runner.job(job["id"])["state"] == "done" and [x[0] for x in log] == ["assemble", "story"]
    (lib.project_dir(p["id"]) / "story.toml").write_text("", encoding="utf-8")
    runner.project_job("plan", p["id"])
    runner.project_job("render", p["id"], {"music": "/m.mp3", "music_level": 0.2})
    runner.run_until_idle()
    assert [x[0] for x in log][2:] == ["assemble", "plan", "render"] and log[-1][2]["music_level"] == 0.2
    assert lib.project(p["id"])["jobs"]["render"]["state"] == "done"


def steps_that_write(lib, log):
    """Fake stages that leave behind what the real ones do."""
    def stage(name):
        def run(cfg, target, lb, options=None):
            log.append(name)
            if name in ("story", "plan"):
                (lb.project_dir(target["id"]) / {"story": "story.toml", "plan": "plan.json"}[name]).write_text('' if name == "story" else '{"chapters": []}', encoding="utf-8")
            return {}
        return run
    return {k: stage(k) for k in ("ingest", "shots", "audio", "faces", "describe", "assemble", "story", "plan", "title")}


def test_a_film_with_a_description_makes_itself(lib, footage):
    e, log = lib.create_event("Trip"), []
    lib.add_sources(e["id"], [str(footage)])
    runner = Runner(lib, steps_that_write(lib, log), keep_awake=False)
    c = client(lib, runner)
    quiet = c.post("/projects", json={"title": "No words", "events": [e["id"]], "auto": True}).json()
    assert not quiet["auto"] and not runner.jobs(), "it asks what the film is about first"
    assert c.post(f"/projects/{quiet['id']}/make").status_code == 409
    p = c.post("/projects", json={"title": "Film", "events": [e["id"]], "brief": "The dogs by the lake", "auto": True}).json()
    assert p["auto"] and [j["kind"] for j in runner.jobs()] == ["analyze"] and (p["min_minutes"], p["max_minutes"]) == (0, 0)
    runner.run_until_idle()
    p = lib.project(p["id"])
    assert p["has_plan"] and not p["auto"] and [j["kind"] for j in runner.jobs()] == ["analyze", "story", "plan", "title"]
    assert not lib.project(quiet["id"])["has_story"], "the other film from this footage waits for its person"


def test_a_film_that_makes_itself_stops_when_told_or_when_a_step_fails(lib):
    e, log = fake_workspace(lib, "Trip"), []
    stages = steps_that_write(lib, log)

    def fails(cfg, t, lb, o=None):
        raise RuntimeError("no")
    runner = Runner(lib, {**stages, "story": fails}, keep_awake=False)
    p = lib.create_project("Film", [e["id"]], "The dogs", 0, 0)
    runner.make(p["id"])
    runner.run_until_idle()
    assert [j["state"] for j in runner.jobs() if j["kind"] == "story"] == ["failed"], "tried once"
    assert lib.project(p["id"])["auto"], "so the app can offer another try"
    runner.stages["story"] = stages["story"]
    runner.make(p["id"])
    runner.cancel(next(j["id"] for j in runner.jobs(active_only=True)))
    assert not lib.project(p["id"])["auto"]
    runner.run_until_idle()
    assert not lib.project(p["id"])["has_story"]
    runner.make(p["id"])
    assert not runner.stop_making(p["id"])["auto"] and not runner.jobs(active_only=True)
    runner.make(p["id"])
    runner.run_until_idle()
    assert lib.project(p["id"])["has_plan"]


def test_a_film_is_made_again_from_a_new_description(lib):
    e, log = fake_workspace(lib, "Trip"), []
    runner = Runner(lib, steps_that_write(lib, log), keep_awake=False)
    c = client(lib, runner)
    p = lib.create_project("Film", [e["id"]], "The dogs", 0, 0)
    runner.make(p["id"])
    runner.run_until_idle()
    log.clear()
    c.patch(f"/projects/{p['id']}", json={"brief": "The dogs and the lake"})
    assert c.post(f"/projects/{p['id']}/make-again").json()["has_plan"], "the cut stays until the new one is made"
    runner.run_until_idle()
    assert [x for x in log if x in ("story", "plan")] == ["story", "plan"]
    runner.project_job("story", p["id"])  # only a new story: the questions come first
    runner.run_until_idle()
    assert log[-1] == "story"
    c.patch(f"/projects/{p['id']}", json={"brief": " "})
    assert c.post(f"/projects/{p['id']}/make-again").status_code == 409


def test_an_analysis_says_how_long_it_still_takes(lib, footage):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(footage)])
    seen = []

    def describe(cfg, t, lb, o=None):
        (lb.event_dir(e["id"]) / "media.jsonl").write_text(json.dumps({"duration": 60}) + "\n", encoding="utf-8")
        for n in range(1, 7):
            time.sleep(0.02)
            logs.progress("describe", n, 6)
            seen.append(runner.job(job["id"])["stages"][-1]["left"])
        return {}
    runner = Runner(lib, {**fake_stages([]), "describe": describe}, keep_awake=False)
    job = runner.analyze(e["id"])
    runner.run_until_idle()
    assert seen[:3] == [None] * 3 and seen[3] > seen[4] > seen[5] == 0
    assert any(k.startswith("describe:") for k in json.loads((lib.root / "pace.json").read_text(encoding="utf-8")))


def test_api_projects(lib):
    e = fake_workspace(lib, "Trip")
    runner = Runner(lib, {k: (lambda cfg, t, lb, o=None: {}) for k in ("assemble", "story")}, keep_awake=False)
    c = client(lib, runner)
    r = c.post("/projects", json={"title": "Film", "events": [e["id"]], "brief": "A trip."})
    assert r.status_code == 201
    pid = r.json()["id"]
    assert c.post("/projects", json={"title": "x", "events": []}).status_code == 409
    assert c.get(f"/projects/{pid}/story").json() is None
    assert c.post(f"/projects/{pid}/plan").status_code == 409  # no story yet
    assert c.post(f"/projects/{pid}/story").json()["kind"] == "story"
    assert c.patch(f"/projects/{pid}", json={"min_minutes": 3, "max_minutes": 5}).json()["min_minutes"] == 3
    assert [p["id"] for p in c.get("/projects").json()] == [pid]
    assert c.put(f"/projects/{pid}/story/answers", json={"answers": {}}).status_code == 409
    assert [t["id"] for t in c.get(f"/projects/{pid}/takes").json()] == ["T001", "T002"]
    assert c.get("/projects/nope/takes").status_code == 404
    r = c.post(f"/projects/{pid}/plan/edit", json={"op": "remove", "chapter": 0, "index": 0})
    assert r.status_code == 409 and r.json()["detail"] == "there is no cut yet"
    assert c.post(f"/projects/{pid}/change", json={"instruction": "shorter"}).json()["detail"] == "make the cut first"
    assert c.post(f"/projects/{pid}/titles", json={}).json()["detail"] == "make the cut first" and c.get(f"/projects/{pid}/titles").json() is None
    themes = c.get("/titles/themes").json()
    assert themes and set(themes[0]) == {"key", "name", "group", "style"}
    assert c.get(f"/titles/themes/{themes[0]['key']}").content[8:12] == b"WEBP" and c.get("/titles/themes/nope").status_code == 404
    r = c.get("/titles/picture", params={"text": "Our trip", "theme": themes[0]["key"]})
    assert r.headers["x-lines"] == "0,720" and c.get("/titles/picture?text=Our%20trip").headers["x-lines"] == ""
    assert c.get(f"/projects/{pid}/change").json() is None and c.get(f"/projects/{pid}").json()["undo_steps"] == 0
    assert c.get(f"/projects/{pid}/timeline").json() is None and c.get("/projects/nope/timeline").status_code == 404
    assert c.delete(f"/projects/{pid}").status_code == 204
