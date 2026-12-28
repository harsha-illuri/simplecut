"""Adding videos (in place or copied), taking them out, and each one's status on the event page."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from engine import footage as footage_mod
from engine.api import create_app
from engine.jobs import Runner
from engine.library import Library, LibraryError
from spike import logs
from spike.config import Config
from spike.ingest import Take, TakePart, keep_ids

from test_engine import fake_stages


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


@pytest.fixture
def cards(tmp_path):
    """Two cards with a file of the same name on each."""
    for card, size in (("A", 10), ("B", 20)):
        (tmp_path / card / "DCIM").mkdir(parents=True)
        (tmp_path / card / "DCIM" / "GX010001.MP4").write_bytes(b"x" * size)
    (tmp_path / "A" / "DCIM" / "GX010002.MP4").write_bytes(b"y" * 30)
    return tmp_path


def take(tid, path, **kw):
    return {"id": tid, "camera": "Cam", "created": "2026-07-01T10:00:00", "duration": 12.0, "gps": None, "hdr": None,
            "parts": [{"path": path, "offset": 0, "duration": 12.0}], "orientation": "landscape", "key": f"k{tid}",
            "proxy": f"proxies/k{tid}.mp4", **kw}


def jsonl(f, rows):
    f.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def links(lib, e):
    return [s["link"] for s in lib.sources(e["id"])]


# --- adding -------------------------------------------------------------------------

def test_files_keep_their_folder_and_never_clash(lib, cards):
    e = lib.create_event("Trip")
    files = [cards / c / "DCIM" / "GX010001.MP4" for c in "AB"]
    lib.add_sources(e["id"], [str(f) for f in files])
    lib.add_sources(e["id"], [str(cards / "A" / "DCIM" / "GX010002.MP4"), str(files[0])])  # one again: skipped
    assert links(lib, e) == ["DCIM/GX010001.MP4", "DCIM 2/GX010001.MP4", "DCIM/GX010002.MP4"]
    assert lib.scan(e["id"])["files"] == 3
    with pytest.raises(LibraryError):
        (cards / "notes.txt").write_text("x", encoding="utf-8")
        lib.add_sources(e["id"], [str(cards / "notes.txt")])


def test_a_file_from_a_linked_folder_is_already_there(lib, cards):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(cards / "A")])
    lib.add_sources(e["id"], [str(cards / "A" / "DCIM" / "GX010001.MP4")])
    assert links(lib, e) == ["A"]
    # a file from a folder whose name is taken by a linked folder never lands inside the user's own folder
    (cards / "other" / "A").mkdir(parents=True)
    (cards / "other" / "A" / "c.mp4").write_bytes(b"z")
    lib.add_sources(e["id"], [str(cards / "other" / "A" / "c.mp4")])
    assert links(lib, e) == ["A", "A 2/c.mp4"] and not (cards / "A" / "c.mp4").exists()


# --- copying --------------------------------------------------------------------------

@pytest.mark.parametrize("clone", [True, False])
def test_copying_then_analysing(lib, cards, monkeypatch, clone):
    if not clone:
        monkeypatch.setattr(footage_mod, "_clone", lambda a, b: False)
    log = []
    runner = Runner(lib, fake_stages(log), keep_awake=False)
    c = TestClient(create_app(lib, runner, "t"), base_url="http://127.0.0.1", headers={"X-SimpleCut-Token": "t"})
    eid = c.post("/events", json={"name": "Lake: day/1"}).json()["id"]
    src = cards / "A" / "DCIM" / "GX010001.MP4"
    before = src.stat()
    c.post(f"/events/{eid}/sources", json={"paths": [str(cards / "A")], "copy_in": True})
    assert c.post(f"/events/{eid}/analyze", json={"when": "now"}).status_code == 201
    ev = c.get(f"/events/{eid}").json()
    assert c.get(f"/jobs/{ev['copy_job']}").json()["kind"] == "copy"
    assert runner.next_job()[0] is None  # the analysis waits for the copies
    assert all(f["copying"] for f in c.get(f"/events/{eid}/files").json()["new_files"])
    runner.run_until_idle()

    files = c.get(f"/events/{eid}/files").json()["new_files"]
    home = lib.root / "footage" / "Lake- day-1"
    assert [f["path"] for f in files] == [str(home / "DCIM" / n) for n in ("GX010001.MP4", "GX010002.MP4")]
    assert not any(f["copying"] for f in files) and log[0] == "ingest"
    copy = home / "DCIM" / "GX010001.MP4"
    assert copy.read_bytes() == src.read_bytes() and copy.stat().st_mtime_ns == before.st_mtime_ns
    assert src.stat().st_mtime_ns == before.st_mtime_ns  # the original is as it was
    ev = c.get(f"/events/{eid}").json()
    assert ev["copy_job"] is None and ev["copies"] == str(home)
    c.post(f"/events/{eid}/sources", json={"paths": [str(src)], "copy_in": True})  # already copied: nothing to do
    assert len(lib.sources(eid)) == 2
    c.delete(f"/events/{eid}")
    assert copy.exists()  # the app moves copies to the Trash; the engine never deletes footage


def test_a_missing_card_fails_the_copy_and_retry_finishes_it(lib, cards):
    e = lib.create_event("Trip")
    runner = Runner(lib, fake_stages([]), keep_awake=False)
    a, b = (cards / c / "DCIM" / "GX010001.MP4" for c in "AB")
    lib.add_sources(e["id"], [str(a), str(b)], copy=True)
    job = runner.copy(e["id"])
    away = a.rename(cards / "away.mp4")
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "failed" and "1 video is not there to copy" in job["error"]
    assert len(lib.footage.waiting(e["id"])) == 1  # the other one was copied
    away.rename(a)
    runner.resume(job["id"])
    runner.run_until_idle()
    assert runner.job(job["id"])["state"] == "done" and lib.footage.waiting(e["id"]) == []


def test_cancelling_a_copy_uses_the_rest_in_place(lib, cards):
    e = lib.create_event("Trip")
    runner = Runner(lib, fake_stages([]), keep_awake=False)
    lib.add_sources(e["id"], [str(cards / "A")], copy=True)
    runner.cancel(runner.copy(e["id"])["id"])
    assert lib.footage.waiting(e["id"]) == [] and lib.scan(e["id"])["files"] == 2


# --- taking out ---------------------------------------------------------------------------

def test_removing_one_video_from_a_linked_folder(lib, cards):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(cards / "A")])
    d = lib.event_dir(e["id"])
    rel = ["A/DCIM/GX010001.MP4", "A/DCIM/GX010002.MP4"]
    (d / "takes.json").write_text(json.dumps([take("T001", rel[0]), take("T002", rel[1])]), encoding="utf-8")
    jsonl(d / "shots.jsonl", [{"id": f"T00{i}.01", "take": f"T00{i}", "start": 0, "end": 12} for i in (1, 2)])
    jsonl(d / "catalog.jsonl", [{"id": f"T00{i}.01", "take": f"T00{i}", "desc": {"usable": True}} for i in (1, 2)])
    jsonl(d / "media.jsonl", [{"path": r} for r in rel])
    gone = cards / "A" / "DCIM" / "GX010001.MP4"
    assert lib.footage.remove(e["id"], [str(gone)]) == []
    assert gone.exists() and links(lib, e) == [rel[1]]  # links keep their places, so caches and markers still fit
    files = lib.event_files(e["id"])
    assert [r["id"] for r in files["recordings"]] == ["T002"] and files["new_files"] == []
    assert files["recordings"][0]["files"][0]["path"] == str(cards / "A" / "DCIM" / "GX010002.MP4")
    assert (d / "media.jsonl").read_text(encoding="utf-8").count("\n") == 1 and (d / "catalog.jsonl").read_text(encoding="utf-8").count("\n") == 1


def test_a_video_in_a_film_stays(lib, cards):
    e = lib.create_event("Trip")
    f = cards / "A" / "DCIM" / "GX010001.MP4"
    lib.add_sources(e["id"], [str(f)])
    (lib.event_dir(e["id"]) / "takes.json").write_text(json.dumps([take("T001", "DCIM/GX010001.MP4")]), encoding="utf-8")
    p = lib.create_project("Film", [e["id"]])
    (lib.project_dir(p["id"]) / "plan.json").write_text(json.dumps({"chapters": [{"name": "1", "slots": [{"take": "T001"}]}]}), encoding="utf-8")
    with pytest.raises(LibraryError, match="“Film” uses GX010001.MP4"):
        lib.footage.remove(e["id"], [str(f)])


def test_recordings_keep_their_ids():
    def t(key, path):
        return Take("T999", "Cam", None, 12.0, [TakePart(path, 0, 12.0)], None, "landscape", None, key)
    before = [take("T001", "a"), take("T002", "b"), take("T004", "d")]
    now = [t("new", "z"), t("kT002", "b"), t("changed", "d")]  # one added first in time, one the same, one re-proxied
    keep_ids(now, before)
    assert [x.id for x in now] == ["T005", "T002", "T004"]


# --- each video's status ----------------------------------------------------------------------

def steps(lib, e):
    return {r["id"]: "".join(v[0] for v in r["steps"].values()) for r in lib.event_files(e["id"])["recordings"]}


def test_status_while_analysing_and_why_parts_are_unusable(lib, cards):
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(cards / "A")])
    d = lib.event_dir(e["id"])
    two = [take("T001", "A/DCIM/GX010001.MP4"), take("T002", "A/DCIM/GX010002.MP4")]
    runner = Runner(lib, fake_stages([]), keep_awake=False)
    job = runner.analyze(e["id"])

    def at(stage, state="running"):
        names = [s["name"] for s in job["stages"]]
        st = [{**s, "state": "done" if i < names.index(stage) else state if s["name"] == stage else "pending"}
              for i, s in enumerate(job["stages"])]
        lib.x("update jobs set state = ?, started = 1, stages = ? where id = ?",
              ("running" if state == "running" else state, json.dumps(st), job["id"]))

    at("ingest")  # the first preview is made; takes.json isn't there yet
    (d / "takes.partial.json").write_text(json.dumps(two), encoding="utf-8")
    (d / "proxies").mkdir()
    (d / "proxies" / "kT001.mp4").write_bytes(b"p")
    assert steps(lib, e) == {"T001": "dwwww", "T002": "wwwww"}
    r1, r2 = lib.event_files(e["id"])["recordings"]
    assert r1["proxy"] and not r2["proxy"] and r2["steps"]["preview"] == "working" and r2["steps"]["shots"] == "waiting"

    (d / "takes.partial.json").rename(d / "takes.json")
    (d / "proxies" / "kT002.mp4").write_bytes(b"p")
    jsonl(d / "shots.jsonl", [{"id": "T001.01", "take": "T001", "start": 0, "end": 6, "junk": None},
                              {"id": "T001.02", "take": "T001", "start": 6, "end": 12, "junk": "black"},
                              {"id": "T002.01", "take": "T002", "start": 0, "end": 12, "junk": None}])
    at("describe")
    (d / "described.txt").write_text("T001.01\n", encoding="utf-8")
    r1, r2 = lib.event_files(e["id"])["recordings"]
    assert r1["steps"]["described"] == "done" and r2["steps"]["described"] == "working"
    assert r1["unusable"] == 1 and r2["unusable"] == 0  # not described yet is not unusable
    assert r1["problems"] == [{"start": 6, "end": 12, "reason": "black"}]

    jsonl(d / "catalog.jsonl", [{"id": "T001.01", "take": "T001", "desc": {"usable": False, "quality_issue": "shaky"}},
                                {"id": "T002.01", "take": "T002", "desc": None, "error": "no answer"}])
    lib.x("update jobs set state = 'done', stages = replace(stages, 'running', 'done') where id = ?", (job["id"],))
    r1, r2 = lib.event_files(e["id"])["recordings"]
    assert [p["reason"] for p in r1["problems"]] == ["shaky", "black"] and r1["unusable"] == r1["segments"] == 2
    assert r2["steps"]["described"] == "failed" and r2["error"] == "no answer" and r2["unusable"] == 0

    runner.analyze(e["id"], "tonight")  # waiting to run again: the last results stand
    assert steps(lib, e) == {"T001": "ddddd", "T002": "ddddf"}


def test_unreadable_files_say_so(lib, cards):
    from engine.jobs import stage_ingest
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(cards / "A")])  # not really videos
    stage_ingest(lib.event_config(e["id"]), e, lib)
    assert [f["unreadable"] for f in lib.event_files(e["id"])["new_files"]] == [True, True]
