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
    # longer than the track: it plays again, the second time to its own ending
    assert [(x["at"], x["length"], x["offset"]) for x in p] == [(0, 198, 0), (198, 72, 128)]
    p = m.pieces(chapters[:2], {"mode": "one", "tracks": {"*": "b"}}, tracks, end_on_music=True)
    assert p[0]["offset"] == 50  # starts 50 s in, so the track's ending is the film's


def test_bed_beats_follow_the_pieces():
    pieces = [{"track": "a", "at": 0, "length": 10, "offset": 0}, {"track": "b", "at": 10, "length": 10, "offset": 5}]
    beats = m.bed_beats(pieces, {"a": list(np.arange(0, 30, 0.5)), "b": list(np.arange(0.25, 30, 1.0))},
                        beyond=0)
    assert beats[0] == 0 and beats[19] == 9.5 and beats[20] == pytest.approx(10.25) and beats[-1] == pytest.approx(19.25)
    assert list(m.bed_beats([{"track": "a", "at": 0, "length": 5, "offset": 0}], {"a": [0.0, 4.0, 8.0, 80.0]}, beyond=5)) == [0, 4, 8]


def tone(seconds: float, sr: int = 8000) -> np.ndarray:
    return 0.3 * np.sin(2 * np.pi * 220 * np.arange(int(seconds * sr)) / sr).astype(np.float32)


def test_where_a_track_fades_and_where_it_is_over():
    song = np.concatenate([tone(60), tone(10) * np.linspace(1, 0, 80000) ** 2, np.zeros(8000 * 6, np.float32)])
    fades, over = m.extent(song, 8000)
    assert 62 < fades < 69 and 67 < over < 71.5  # and never the 6 s of silence after it
    assert m.extent(tone(30), 8000) == (30, 30)
    quiet = np.concatenate([tone(20), tone(40) * 0.1])  # a long quiet part isn't an ending
    assert m.extent(quiet, 8000) == (60, 60)


def test_music_covers_the_whole_film_whatever_its_length():
    for length in (3, 19, 60, 171, 180, 181, 184, 200, 363, 1000):
        for end in (False, True):
            p = m.passes(length, 170, 180, True, end)
            assert sum(n for _, n in p) == pytest.approx(length)
            assert all(offset >= 0 and offset + n <= 180.03 for offset, n in p)
            assert all(offset + n + m.XFADE_S <= 170.01 for offset, n in p[:-1])  # the next one is in before it fades
            assert len(p) == 1 or p[-1][1] >= m.LAST_S  # never a few seconds of the song again at the very end
            assert not end or sum(p[-1]) == pytest.approx(180)  # the song's ending is the film's


def test_the_music_file_has_no_holes_and_ends_with_the_film(tmp_path):
    a = tmp_path / "a.wav"
    ff.ffmpeg("-f", "lavfi", "-i", "anoisesrc=r=44100:d=40:a=0.3:c=pink:seed=3", "-af", "afade=t=out:st=32:d=6,apad=pad_dur=4", a)
    t = {"a": {"id": "a", "duration": 44.0}}
    fades, over = m.extent(ff.read_audio(a, sr=11025), 11025)
    t["a"] |= {"fades": fades, "over": over}
    p = m.pieces([("One", 50), ("Quiet", 10), ("Two", 47)], {"mode": "chapters", "tracks": {"One": "a", "Quiet": None, "Two": "a"}}, t)
    assert p[0]["at"] == 0 and sum(x["length"] for x in p) == pytest.approx(97) and p[-1]["at"] + p[-1]["length"] == pytest.approx(107)
    m.build_bed(p, {"a": a}, tmp_path / "bed.wav", 107)
    bed = ff.read_audio(tmp_path / "bed.wav", sr=8000)
    assert len(bed) / 8000 == pytest.approx(107, abs=0.05)
    level = lambda x, y: float(np.sqrt(np.mean(bed[int(x * 8000):int(y * 8000)] ** 2)))
    full = level(5, 10)
    assert min(level(s, s + 1) for s in range(0, 49)) > full * 0.5 and level(53, 59) < full * 0.01  # the chapter without music
    assert min(level(s, s + 1) for s in range(63, 100)) > full * 0.5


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
    assert {x["track"] for x in pm["pieces"]} == {ids["b"]} and len(pm["pieces"]) == 3  # 25 s of music, three times
    assert pm["pieces"][-1]["at"] + pm["pieces"][-1]["length"] == 60
    pm = lib.music.use_suggestion(p["id"])
    assert pm["settings"]["chosen"] == "suggested" and pm["settings"]["level"] == 0.5

    # the bed: exactly as long as the film
    lib.music.bed(lib.music.lay(p["id"]), tmp_path / "bed.wav")
    length = float(ff.probe(tmp_path / "bed.wav")["format"]["duration"])
    assert length == pytest.approx(60, abs=0.05)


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


def test_the_beds_padding_has_an_end(tmp_path, monkeypatch):
    """An endless apad sometimes ran past atrim on a busy PC, and the bed filled the disk."""
    seen = []
    monkeypatch.setattr(m.ff, "ffmpeg", lambda *args: seen.append(args[args.index("-filter_complex") + 1]))
    m.build_bed([{"track": "a", "at": 0.0, "length": 10.0, "offset": 0.0}], {"a": tmp_path / "a.wav"}, tmp_path / "bed.wav", 12.0)
    assert "apad=whole_dur=12.000," in seen[0]
