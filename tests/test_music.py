"""The music library, suggestions, the music bed and rendering over it. Synthetic click tracks only."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from engine.jobs import Runner
from engine.library import Library
from engine.music import MusicError
from spike import ff, logs
from spike import music as m
from spike.config import Config


def click_track(path: Path, bpm: float, seconds: float, **tags) -> Path:
    period = 60 / bpm
    meta = [x for k, v in tags.items() for x in ("-metadata", f"{k}={v}")]
    ff.ffmpeg("-f", "lavfi", "-i", f"aevalsrc=0.6*sin(2*PI*1000*t)*lt(mod(t\\,{period:.5f})\\,0.03):s=44100:d={seconds}",
              *meta, "-c:a", "aac", "-b:a", "96k", path)
    return path


def T(id, dur, mood="warm", title=None):
    return {"id": id, "duration": dur, "mood": mood, "title": title or id}


def test_mood_from_tempo_and_level():
    assert m.mood(128, -12) == "upbeat"
    assert m.mood(70, -12) == "calm" and m.mood(100, -30) == "calm"
    assert m.mood(100, -14) == "warm"


def test_one_long_track_plays_throughout():
    chapters = [("Arrival", 100), ("Beach", 200), ("Home", 100)]
    settings, why = m.suggest(chapters, [T("a", 410), T("b", 600), T("c", 120)], "sentimental")
    assert settings == {"mode": "one", "tracks": {"*": "a"}}  # the shortest that covers the film
    assert "plays throughout" in why


def test_short_tracks_go_by_chapter_and_tone_picks_the_mood():
    chapters = [("Arrival", 100), ("Beach", 200), ("Home", 100)]
    tracks = [T("calm1", 180, "calm"), T("up1", 210, "upbeat"), T("up2", 200, "upbeat"), T("up3", 120, "upbeat")]
    settings, why = m.suggest(chapters, tracks, "upbeat, warm")
    assert settings["mode"] == "chapters"
    assert set(settings["tracks"]) == {"Arrival", "Beach", "Home"}
    assert "calm1" not in settings["tracks"].values()  # upbeat tracks first while they last
    assert "crossfades" in why
    assert m.suggest(chapters, [], "")[0] == {"mode": "one", "tracks": {}}


def test_pieces_join_chapters_on_one_track_and_can_end_on_the_music():
    tracks = {"a": T("a", 300), "b": T("b", 200)}
    chapters = [("One", 60), ("Two", 90), ("Three", 120)]
    p = m.pieces(chapters, {"mode": "chapters", "tracks": {"One": "a", "Two": "a", "Three": "b"}}, tracks)
    assert [(x["track"], x["chapters"], x["at"], x["length"]) for x in p] == \
        [("a", ["One", "Two"], 0, 150), ("b", ["Three"], 150, 120)]
    p = m.pieces(chapters, {"mode": "one", "tracks": {"*": "b"}}, tracks, end_on_music=True)
    assert len(p) == 1 and p[0]["length"] == 270 and p[0]["offset"] == 0  # longer than the track: it loops
    p = m.pieces(chapters[:2], {"mode": "one", "tracks": {"*": "b"}}, tracks, end_on_music=True)
    assert p[0]["offset"] == 50  # starts 50 s in, so the track's ending is the film's


def test_bed_beats_follow_the_pieces():
    pieces = [{"track": "a", "at": 0, "length": 10, "offset": 0}, {"track": "b", "at": 10, "length": 10, "offset": 5}]
    beats = m.bed_beats(pieces, {"a": list(np.arange(0, 30, 0.5)), "b": list(np.arange(0.25, 30, 1.0))},
                        {"a": 30, "b": 30})
    assert beats[0] == 0 and beats[19] == 9.5 and beats[20] == pytest.approx(10.25) and beats[-1] == pytest.approx(19.25)
    looped = m.bed_beats([{"track": "a", "at": 0, "length": 50, "offset": 0}], {"a": [0.0, 10.0]}, {"a": 20})
    assert list(looped) == [0, 10, 20, 30, 40]


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


def test_library_reads_tags_licenses_and_analyses(lib, tmp_path):
    folder = tmp_path / "Music"
    (folder / "sunny").mkdir(parents=True)
    click_track(folder / "fast.m4a", 120, 40, title="Fast one", artist="Fixture band", comment="License: CC0")
    click_track(folder / "sunny" / "slow.m4a", 80, 30)
    (folder / "sunny" / "LICENSE.txt").write_text("This track is licensed under CC BY 4.0.", encoding="utf-8")
    (folder / "notes.pdf").write_text("not music", encoding="utf-8")
    added = lib.music.add([str(folder)])
    assert sorted(t["title"] for t in added) == ["Fast one", "slow"]
    by = {t["title"]: t for t in added}
    assert by["Fast one"]["license"] == "CC0" and by["Fast one"]["artist"] == "Fixture band"
    assert by["slow"]["license"] == "CC BY 4.0"
    assert by["Fast one"]["duration"] == pytest.approx(40, abs=0.2) and all(t["state"] == "new" for t in added)
    assert lib.music.add([str(folder)]) == []  # already there

    runner = Runner(lib, keep_awake=False)
    job = runner.queue("music", "library")
    runner.run_until_idle()
    job = runner.job(job["id"])
    assert job["state"] == "done", job["error"]
    assert job["stages"][0]["summary"] == {"analysed": 2, "failed": 0}
    by = {t["title"]: t for t in lib.music.tracks()}
    assert by["Fast one"]["bpm"] == pytest.approx(120, abs=3) and by["slow"]["bpm"] == pytest.approx(80, abs=3)
    assert by["Fast one"]["state"] == "ready" and len(lib.music.beats(by["Fast one"]["id"])) > 70
    lib.music.update(by["slow"]["id"], license="")
    assert lib.music.track(by["slow"]["id"])["license"] is None
    with pytest.raises(ValueError):
        lib.music.add([str(tmp_path / "nothing-here")])


def project_with_plan(lib, chapters: list[tuple[str, int]]):
    from test_engine import fake_workspace
    e = fake_workspace(lib, "Trip")
    p = lib.create_project("Film", [e["id"]], "", 1, 2)
    plan = {"title": "Film", "chapters": [
        {"name": n, "slots": [{"shot": "T001.01", "in": 0.0, "out": float(s)}]} for n, s in chapters],
        "must_include_coverage": [], "meta": {}}
    (lib.project_dir(p["id"]) / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return p


def test_project_music_follows_the_suggestion_until_chosen(lib, tmp_path):
    folder = tmp_path / "Music"
    folder.mkdir()
    for name, secs in (("a", 30), ("b", 25)):
        click_track(folder / f"{name}.m4a", 100, secs)
    lib.music.add([str(folder)])
    runner = Runner(lib, keep_awake=False)
    runner.queue("music", "library")
    runner.run_until_idle()
    ids = {t["title"]: t["id"] for t in lib.music.tracks()}
    p = project_with_plan(lib, [("One", 20), ("Two", 20), ("Two", 5), ("Three", 15)])

    pm = lib.music.project_music(p["id"])
    assert [c["name"] for c in pm["chapters"]] == ["One", "Two", "Three"] and pm["runtime"] == 60
    assert pm["settings"]["mode"] == "chapters" and pm["settings"]["chosen"] == "suggested" and pm["ready"]

    pm = lib.music.set_project_music(p["id"], mode="one")
    assert pm["settings"]["chosen"] == "you" and len(pm["settings"]["tracks"]) == 1
    pm = lib.music.set_project_music(p["id"], tracks={"*": ids["b"]}, level=0.5, end_on_music=True)
    assert pm["settings"]["tracks"] == {"*": ids["b"]} and pm["settings"]["level"] == 0.5
    assert pm["pieces"] == [{"track": ids["b"], "chapters": ["One", "Two", "Three"], "at": 0, "length": 60,
                             "offset": 0}]
    pm = lib.music.use_suggestion(p["id"])
    assert pm["settings"]["chosen"] == "suggested" and pm["settings"]["level"] == 0.5

    # the bed: as long as the film plus a tail, beats where the pieces put them
    beats, pm = lib.music.bed(p["id"], tmp_path / "bed.wav")
    length = float(ff.probe(tmp_path / "bed.wav")["format"]["duration"])
    assert length == pytest.approx(75, abs=0.5)
    assert np.all(np.diff(beats) > 0.3) and beats[-1] > 60


def test_api_music(lib, tmp_path):
    from test_engine import client
    folder = tmp_path / "Music"
    folder.mkdir()
    click_track(folder / "a.m4a", 100, 20)
    runner = Runner(lib, keep_awake=False)
    c = client(lib, runner)
    r = c.post("/music", json={"paths": [str(folder)]})
    assert r.status_code == 201 and len(r.json()) == 1
    assert [j["kind"] for j in runner.jobs(active_only=True)] == ["music"]
    assert c.post("/music", json={"paths": ["relative/path"]}).status_code == 409
    runner.run_until_idle()
    tid = c.get("/music").json()[0]["id"]
    assert c.patch(f"/music/{tid}", json={"license": "CC0"}).json()["license"] == "CC0"
    p = project_with_plan(lib, [("One", 30)])
    assert c.get(f"/projects/{p['id']}/music").json()["settings"]["tracks"] == {"*": tid}
    assert c.put(f"/projects/{p['id']}/music", json={"tracks": {"*": "nope"}}).status_code == 404
    assert c.put(f"/projects/{p['id']}/music", json={"level": 0.2}).json()["settings"]["level"] == 0.2
    assert c.delete(f"/music/{tid}").status_code == 204
    assert c.get(f"/projects/{p['id']}/music").json()["ready"] is False


def test_the_mix_is_the_films_own_and_survives_using_the_suggestion(lib, tmp_path):
    folder = tmp_path / "Music"
    folder.mkdir()
    click_track(folder / "a.m4a", 100, 30)
    lib.music.add([str(folder)])
    runner = Runner(lib, keep_awake=False)
    runner.queue("music", "library")
    runner.run_until_idle()
    pid = project_with_plan(lib, [("One", 20)])["id"]
    m = lib.music.project_music(pid)["settings"]
    assert (m["natural"], m["duck"], m["snap"]) == (1.0, "a_lot", True)
    lib.music.set_project_music(pid, natural=0.4, duck="a_little", snap=False)
    lib.music.set_project_music(pid, mode="chapters")
    lib.music.use_suggestion(pid)
    s = lib.music.project_music(pid)["settings"]
    assert (s["natural"], s["duck"], s["snap"], s["chosen"]) == (0.4, "a_little", False, "suggested")
    with pytest.raises(MusicError):
        lib.music.set_project_music(pid, duck="loud")
