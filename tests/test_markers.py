"""Marked moments (engine/markers.py, engine/edit.py): stored with the event, anchored to source files, always in
the film. Hand-made workspaces, no media, no model."""

import json

import pytest

from engine.api import create_app
from engine.edit import EditError, place_in_new_cut
from engine.jobs import Runner
from engine.library import Library, LibraryError
from engine.markers import MarkerError, covers
from spike import logs
from spike.config import Config

DAYS = ["2026-03-01", "2026-03-02"]


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


def analysed_event(lib, name="Trip"):
    """Three 20 s recordings in two days, each two 10 s windows of one shot; T003 was split over two files and its
    second window is blurry (junk, so not in the catalogue)."""
    e = lib.create_event(name)
    d = lib.event_dir(e["id"])
    (d / "proxies").mkdir(parents=True)
    takes, shots, cat = [], [], []
    for t in range(1, 4):
        tid, day = f"T{t:03d}", DAYS[0] if t == 1 else DAYS[1]
        parts = ([{"path": f"cam/{tid}.mp4", "offset": 0.0, "duration": 20.0}] if t < 3 else
                 [{"path": "cam/T003a.mp4", "offset": 0.0, "duration": 12.0},
                  {"path": "cam/T003b.mp4", "offset": 12.0, "duration": 8.0}])
        takes.append({"id": tid, "camera": "cam", "created": f"{day}T10:0{t}:00", "duration": 20.0, "parts": parts,
                      "gps": None, "orientation": "landscape", "hdr": None, "key": f"k{t}", "proxy": f"proxies/{tid}.mp4"})
        for s in range(2):
            sid = f"{tid}.{s + 1:02d}"
            junk = "blur" if (t, s) == (3, 1) else None
            shots.append({"id": sid, "take": tid, "start": s * 10.0, "end": s * 10.0 + 10, "kind": "window",
                          "shot_index": 0, "junk": junk})
            if not junk:
                cat.append({"id": sid, "take": tid, "start": s * 10.0, "end": s * 10.0 + 10, "duration": 10.0,
                            "time": f"{day}T10:0{t}:{s}0",
                            "desc": {"summary": f"shot {sid}", "usable": True, "brief_fit": 4,
                                     "focus": "people" if s == 0 else "place", "best_span": {"start": 1.0, "end": 5.0}}})
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    (d / "shots.jsonl").write_text("".join(json.dumps(r) + "\n" for r in shots), encoding="utf-8")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")
    lib.x("insert into jobs (kind, target, state, created) values ('analyze', ?, 'done', 0)", (e["id"],))
    return lib.event(e["id"])


def film(lib, event, title="Film"):
    """A project with a hand-made cut: chapter Arrival (day 1) and Beach (day 2)."""
    p = lib.create_project(title, [event["id"]], "A trip.", 0.1, 1)
    lib.assemble(p["id"])
    d = lib.project_dir(p["id"])
    (d / "story.toml").write_text('min_minutes = 0.1\nmax_minutes = 1\n'
                                  '[[chapters]]\nname = "Arrival"\ndays = ["2026-03-01"]\n'
                                  '[[chapters]]\nname = "Beach"\ndays = ["2026-03-02"]\n', encoding="utf-8")

    def slot(shot, a, b):
        return {"role": "moment", "shot": shot, "in": a, "out": b, "reason": "r", "alternates": []}
    plan = {"title": "t", "chapters": [{"name": "Arrival", "slots": [slot("T001.01", 1, 5)]},
                                       {"name": "Beach", "slots": [slot("T002.01", 1, 5), slot("T003.01", 1, 4)]}],
            "must_include_coverage": [], "meta": {"model": "m"}}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    lib.edit_plan(p["id"], {"op": "lock", "chapter": 0, "index": 0, "locked": False})  # resolve take times
    return p


def spans(plan):
    return [[(s["shot"], s["in"], s["out"]) for s in c["slots"]] for c in plan["chapters"]]


def test_markers_are_anchored_to_source_files(lib, tmp_path):
    e = analysed_event(lib)
    m = lib.markers.add(e["id"], "T003", 14.0, 16.5, "Mia's candles")
    assert (m["source"], m["take"], m["take_in"], m["take_out"]) == ("cam/T003b.mp4", "T003", 14.0, 16.5)
    point = lib.markers.add(e["id"], "T001", 3.0)
    assert point["take_in"] == point["take_out"] == 3.0
    with pytest.raises(MarkerError):
        lib.markers.add(e["id"], "T001", 30.0)
    with pytest.raises(MarkerError):
        lib.markers.add(e["id"], "T009", 1.0)

    # re-analysis renumbers the takes: the marker follows its file
    d = lib.event_dir(e["id"])
    takes = json.loads((d / "takes.json").read_text(encoding="utf-8"))
    takes[0]["id"], takes[2]["id"] = "T003", "T001"
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    moved = lib.markers.get(m["id"])
    assert (moved["take"], moved["take_in"]) == ("T001", 14.0)
    # a file that left the event: kept, but not found
    takes[2]["parts"] = [{"path": "cam/other.mp4", "offset": 0.0, "duration": 20.0}]
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    assert not lib.markers.get(m["id"])["found"]
    assert lib.markers.delete(m["id"])["id"] == m["id"] and len(lib.markers.list(e["id"])) == 1


def test_import_a_must_have_list(lib, tmp_path):
    e = analysed_event(lib)
    f = tmp_path / "must.toml"
    f.write_text('[[must]]\nfile = "card/cam/T002.mp4"\nstart = "0:12"\nend = "0:15"\nlabel = "jump"\n'
                 '[[must]]\nfile = "T003b.mp4"\nstart = 1\nend = 3\n'
                 '[[must]]\nfile = "nowhere.mp4"\nstart = 1\nend = 3\n', encoding="utf-8")
    assert lib.markers.import_toml(e["id"], f) == {"listed": 3, "added": 2, "already": 0, "unknown_files": 1}
    assert lib.markers.import_toml(e["id"], f)["already"] == 2  # importing again adds nothing
    ms = lib.markers.list(e["id"])
    assert [(m["take"], m["take_in"], m["take_out"], m["note"]) for m in ms] == [
        ("T002", 12.0, 15.0, "jump"), ("T003", 13.0, 15.0, "")]


def test_the_coverage_rule():
    point = {"take": "T1", "take_in": 5.0, "take_out": 5.0}
    rng = {"take": "T1", "take_in": 10.0, "take_out": 16.0}
    assert covers(point, "T1", 4, 6) and not covers(point, "T1", 6, 9) and not covers(point, "T2", 4, 6)
    assert covers(rng, "T1", 14, 20) and not covers(rng, "T1", 14.5, 20)  # 2 s of a 6 s range
    short = {"take": "T1", "take_in": 10.0, "take_out": 11.0}
    assert covers(short, "T1", 10.5, 13) and not covers(short, "T1", 10.6, 13)  # half of a 1 s range


def test_marking_from_a_film_puts_it_in_and_others_must_add_or_skip(lib):
    e = analysed_event(lib)
    p, other = film(lib, e), film(lib, e, "Best of")
    runner = Runner(lib, {}, keep_awake=False)

    # marked while working in "Film": in its cut at once, locked, in the Beach chapter (day 2) in time order
    r = lib.add_marker(e["id"], "T002", 13.0, 15.5, "the jump", p["id"])
    assert r["added"] and r["error"] is None
    plan = lib.plan(p["id"])
    beach = plan["chapters"][1]["slots"]
    added = next(s for s in beach if r["marker"]["id"] in s.get("marker", []))
    assert (added["shot"], added["in"], added["out"], added["locked"], added["trimmed"]) == ("T002.02", 3.0, 5.5, True, True)
    assert [s["shot"] for s in beach] == ["T002.01", "T002.02", "T003.01"]
    assert [m["state"] for m in lib.project_markers(p["id"])] == ["in_cut"]

    # "Best of" didn't change: it says the moment is missing and won't export until it's added or skipped
    assert spans(lib.plan(other["id"])) == [[("T001.01", 1, 5)], [("T002.01", 1, 5), ("T003.01", 1, 4)]]
    assert lib.project_markers(other["id"])[0]["state"] == "missing"
    with pytest.raises(LibraryError, match="marked moments aren't in the cut: “the jump”"):
        runner.project_job("render", other["id"])
    lib.edit_plan(other["id"], {"op": "skip_marker", "marker": r["marker"]["id"]})
    assert lib.project_markers(other["id"])[0]["state"] == "skipped"
    assert runner.project_job("render", other["id"])["kind"] == "render"
    lib.x("delete from jobs where kind = 'render'")

    # undoing the add in "Film" takes it out and counts as skipping it there
    lib.edit_plan(p["id"], {"op": "undo"})
    assert [m["state"] for m in lib.project_markers(p["id"])] == ["skipped"]
    lib.edit_plan(p["id"], {"op": "unskip_marker", "marker": r["marker"]["id"]})
    assert [m["state"] for m in lib.project_markers(p["id"])] == ["in_cut"]

    # deleted from Film's recordings window: the clip made for it goes; Best of keeps its cut
    lib.delete_marker(r["marker"]["id"], p["id"])
    assert [s["shot"] for s in lib.plan(p["id"])["chapters"][1]["slots"]] == ["T002.01", "T003.01"]
    assert lib.project_markers(other["id"]) == []


def test_marked_clips_are_protected(lib):
    e = analysed_event(lib)
    p = film(lib, e)
    mid = lib.add_marker(e["id"], "T002", 3.0, None, "", p["id"])["marker"]["id"]
    # a point inside a clip already in the cut: that clip becomes the marked clip
    sl = lib.plan(p["id"])["chapters"][1]["slots"][0]
    assert (sl["shot"], sl["in"], sl["out"], sl["marker"], sl["locked"]) == ("T002.01", 1, 5, [mid], True)

    with pytest.raises(EditError, match="holds your marked moment"):
        lib.edit_plan(p["id"], {"op": "trim", "chapter": 1, "index": 0, "in": 3.5, "out": 5})
    lib.edit_plan(p["id"], {"op": "trim", "chapter": 1, "index": 0, "in": 2.5, "out": 6})  # still shows it
    with pytest.raises(EditError, match="stays locked"):
        lib.edit_plan(p["id"], {"op": "lock", "chapter": 1, "index": 0, "locked": False})
    with pytest.raises(EditError, match="is your marked moment"):
        lib.edit_plan(p["id"], {"op": "replace", "chapter": 1, "index": 0, "shot": "T002.02"})
    lib.edit_plan(p["id"], {"op": "move", "chapter": 1, "index": 0, "to_index": -1})
    assert lib.plan(p["id"])["chapters"][1]["slots"][1]["marker"] == [mid]

    # removing it skips the moment in this film; undo brings both back
    lib.edit_plan(p["id"], {"op": "remove", "chapter": 1, "index": 1})
    assert lib.project_markers(p["id"])[0]["state"] == "skipped"
    lib.edit_plan(p["id"], {"op": "undo"})
    assert lib.project_markers(p["id"])[0]["state"] == "in_cut"

    # "shorter" never drops it
    lib.edit_plan(p["id"], {"op": "length", "chapter": 1, "seconds": -6})
    assert [s["shot"] for s in lib.plan(p["id"])["chapters"][1]["slots"]] == ["T002.01"]
    assert lib.project_markers(p["id"])[0]["state"] == "in_cut"

    # deleting the marker leaves the clip, unlocked
    lib.markers.delete(mid)
    lib.edit_plan(p["id"], {"op": "lock", "chapter": 0, "index": 0})  # any edit
    sl = lib.plan(p["id"])["chapters"][1]["slots"][0]
    assert "marker" not in sl and not sl.get("locked")


def test_points_ranges_and_unusable_footage(lib):
    e = analysed_event(lib)
    p = film(lib, e)
    # a point in the AI's best span (1-5 s of window T001.02): the clip is that span
    a = lib.add_marker(e["id"], "T001", 12.0, None, "", p["id"])["marker"]["id"]
    # a point outside it: 2 s before to 3 s after
    b = lib.add_marker(e["id"], "T002", 18.0, None, "", p["id"])["marker"]["id"]
    # a range in the blurry window of T003: in anyway
    c = lib.add_marker(e["id"], "T003", 14.0, 17.0, "candles", p["id"])["marker"]["id"]
    plan = lib.plan(p["id"])
    by_marker = {m: s for ch in plan["chapters"] for s in ch["slots"] for m in s.get("marker", [])}
    assert (by_marker[a]["take_in"], by_marker[a]["take_out"]) == (11.0, 15.0)
    assert (by_marker[b]["take_in"], by_marker[b]["take_out"]) == (16.0, 20.0)  # held inside the recording
    assert (by_marker[c]["shot"], by_marker[c]["take_in"], by_marker[c]["take_out"]) == ("T003.02", 14.0, 17.0)
    assert by_marker[c]["source"] == "cam/T003b.mp4"  # the second file of the split recording
    assert all(m["state"] == "in_cut" for m in lib.project_markers(p["id"]))

    # a range that only partly overlaps a clip: the clip grows to show it
    d = lib.add_marker(e["id"], "T002", 4.0, 8.0, "", p["id"])["marker"]["id"]
    sl = next(s for s in lib.plan(p["id"])["chapters"][1]["slots"] if d in s.get("marker", []))
    assert (sl["shot"], sl["in"], sl["out"]) == ("T002.01", 1, 8)


def test_a_new_cut_keeps_marked_moments_and_skips(lib):
    e = analysed_event(lib)
    p = film(lib, e)
    m1 = lib.markers.add(e["id"], "T002", 13.0, 15.0)["id"]
    m2 = lib.markers.add(e["id"], "T001", 15.0, 17.0)["id"]
    lib.edit_plan(p["id"], {"op": "skip_marker", "marker": m2})
    d = lib.project_dir(p["id"])
    skips = lib.plan(p["id"])["marker_skips"]
    fresh = json.loads((d / "plan.json").read_text(encoding="utf-8"))  # as the planner would write it: no marked clips, no skips
    fresh.pop("marker_skips")
    (d / "plan.json").write_text(json.dumps(fresh), encoding="utf-8")
    assert place_in_new_cut(d, lib.project_spec(p["id"]), skips) == {"marked": 2, "failed": 0}
    states = {m["id"]: m["state"] for m in lib.project_markers(p["id"])}
    assert states == {m1: "in_cut", m2: "skipped"}


def test_recordings_for_the_source_view(lib):
    e = analysed_event(lib)
    p = film(lib, e)
    lib.markers.add(e["id"], "T003", 14.0, 16.0, "candles")
    recs = lib.recordings(e["id"], p["id"])
    assert [r["id"] for r in recs] == ["T001", "T002", "T003"]
    t3 = recs[2]
    assert [(s["id"], s["state"], s["chapter"], s["reason"]) for s in t3["segments"]] == [
        ("T003.01", "used", "Beach", None), ("T003.02", "unusable", None, "blur")]
    assert t3["segments"][0]["best"] == [1.0, 5.0] and t3["segments"][0]["summary"] == "shot T003.01"
    assert [m["note"] for m in t3["markers"]] == ["candles"]
    assert all(s["chapter"] is None for s in lib.recordings(e["id"])[0]["segments"])  # without a film


def test_markers_api(lib):
    from fastapi.testclient import TestClient
    e = analysed_event(lib)
    p = film(lib, e)
    c = TestClient(create_app(lib, Runner(lib, {}, keep_awake=False), "t0ken"), base_url="http://127.0.0.1:8765")
    c.headers["X-SimpleCut-Token"] = "t0ken"
    r = c.post(f"/events/{e['id']}/markers", json={"take": "T002", "t_in": 13, "t_out": 15, "note": "x",
                                                    "project": p["id"]})
    assert r.status_code == 201 and r.json()["added"]
    mid = r.json()["marker"]["id"]
    assert c.get(f"/projects/{p['id']}/markers").json()[0]["state"] == "in_cut"
    assert c.patch(f"/markers/{mid}", json={"note": "the jump"}).json()["marker"]["note"] == "the jump"
    assert c.post(f"/projects/{p['id']}/markers/{mid}/skip").status_code == 200
    assert c.get(f"/projects/{p['id']}/markers").json()[0]["state"] == "skipped"
    assert "marker" not in lib.plan(p["id"])["chapters"][1]["slots"][1]  # the clip stays, unmarked
    assert c.delete(f"/projects/{p['id']}/markers/{mid}/skip").status_code == 200
    assert c.get(f"/projects/{p['id']}/markers").json()[0]["state"] == "in_cut"
    assert c.get(f"/events/{e['id']}/recordings", params={"project": p["id"]}).json()[1]["markers"][0]["id"] == mid
    assert c.post(f"/events/{e['id']}/markers", json={"take": "T002", "t_in": 99}).status_code == 422
    assert c.delete(f"/markers/{mid}").status_code == 200 and c.get(f"/events/{e['id']}/markers").json() == []


def test_markers_command_prints_counts_only(lib, tmp_path, capsys):
    from engine.__main__ import main
    e = analysed_event(lib)
    film(lib, e)
    f = tmp_path / "must.toml"
    f.write_text('[[must]]\nfile = "cam/T002.mp4"\nstart = 12\nend = 15\nlabel = "secret label"\n', encoding="utf-8")
    assert main(["--library", str(lib.root), "markers", "import", "--event", "Trip", str(f)]) == 0
    assert main(["--library", str(lib.root), "markers", "recall", "--project", "Film"]) == 0
    out = capsys.readouterr().out
    assert "1 added" in out and "missing 1" in out and "recall 0%" in out and "secret" not in out
