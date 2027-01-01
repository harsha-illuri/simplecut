"""Editing a cut (engine.edit) on a hand-made project workspace; no media, no model."""

import json

import pytest

from engine import edit
from engine.edit import EditError
from spike.plan import Spec

DAYS = ["2026-03-01", "2026-03-02"]


def workspace(tmp_path):
    """Two days, three takes of 20 s each, two 10 s segments per take; a cut of two chapters."""
    d = tmp_path / "proj"
    d.mkdir()
    takes, cat = [], []
    for t in range(1, 4):
        tid = f"T{t:03d}"
        day = DAYS[0] if t == 1 else DAYS[1]
        takes.append({"id": tid, "camera": "cam", "created": f"{day}T10:00:00", "duration": 20.0,
                      "parts": [{"path": f"cam/{tid}.mp4", "offset": 0.0, "duration": 20.0}], "gps": None,
                      "orientation": "landscape", "hdr": None, "key": tid, "proxy": f"proxies/{tid}.mp4"})
        for s in range(2):
            cat.append({"id": f"{tid}.{s + 1:02d}", "take": tid, "start": s * 10.0, "end": s * 10.0 + 10,
                        "duration": 10.0, "time": f"{day}T10:0{t}:{s}0",
                        "stats": {"sharpness": 100.0 + t + s},
                        "desc": {"summary": f"shot {tid}.{s + 1:02d}", "usable": True,
                                 "brief_fit": 5 if (t, s) == (2, 0) else 4, "focus": "place" if s else "people",
                                 "best_span": {"start": 1.0, "end": 5.0}}})
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")

    def slot(shot, a, b, alts=()):
        return {"role": "moment", "shot": shot, "in": a, "out": b, "reason": "r",
                "alternates": [{"shot": s, "in": x, "out": y} for s, x, y in alts]}

    plan = {"title": "t", "chapters": [
        {"name": "Arrival", "slots": [slot("T001.01", 1, 5, [("T001.02", 0, 4)])]},
        {"name": "Beach", "slots": [slot("T002.01", 0, 6), slot("T003.01", 2, 6)]}],
        "must_include_coverage": [{"item": 1, "shot": "T002.01"}], "meta": {"model": "m"}}
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    spec = Spec(min_minutes=0.1, max_minutes=1, chapters=[{"name": "Arrival", "days": [DAYS[0]]},
                                                          {"name": "Beach", "days": [DAYS[1]]}],
                must_include=["the big wave (shots T002.01)", "the reef (shots T003.02, T002.02)"])
    return d, spec


def clips(plan):
    return [[(s["shot"], s["in"], s["out"]) for s in c["slots"]] for c in plan["chapters"]]


def test_swap_trim_and_undo(tmp_path):
    d, spec = workspace(tmp_path)
    p = edit.apply(d, spec, {"op": "swap", "chapter": 0, "index": 0, "alternate": 0})
    s = p["chapters"][0]["slots"][0]
    assert (s["shot"], s["in"], s["out"]) == ("T001.02", 0, 4) and s["alternates"][0]["shot"] == "T001.01"
    assert s["take_in"] == 10.0 and s["take_out"] == 14.0 and s["source"] == "cam/T001.mp4"  # resolved for render
    assert p["meta"]["edited"] and p["meta"]["model"] == "m"

    p = edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 1, "in": 0.5, "out": 9.0})
    assert clips(p)[1][1] == ("T003.01", 0.5, 9.0)
    with pytest.raises(EditError, match="at least"):
        edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 1, "in": 3, "out": 3.5})
    assert edit.undo_steps(d) == 2
    p = edit.apply(d, spec, {"op": "undo"})
    assert clips(p)[1][1] == ("T003.01", 2, 6)
    p = edit.apply(d, spec, {"op": "undo"})
    assert clips(p)[0][0] == ("T001.01", 1, 5)
    with pytest.raises(EditError, match="nothing to undo"):
        edit.apply(d, spec, {"op": "undo"})


def test_footage_is_never_used_twice(tmp_path):
    d, spec = workspace(tmp_path)
    with pytest.raises(EditError, match="already in Beach"):
        edit.apply(d, spec, {"op": "replace", "chapter": 0, "index": 0, "shot": "T002.01"})
    with pytest.raises(EditError, match="not in this project"):
        edit.apply(d, spec, {"op": "replace", "chapter": 0, "index": 0, "shot": "T999.01"})
    p = edit.apply(d, spec, {"op": "replace", "chapter": 0, "index": 0, "shot": "T003.02"})
    assert clips(p)[0][0] == ("T003.02", 1.0, 5.0)  # its best span
    assert p["chapters"][0]["slots"][0]["alternates"][0]["shot"] == "T001.01"


def test_remove_move_lock_and_must_haves(tmp_path):
    d, spec = workspace(tmp_path)
    with pytest.raises(EditError, match="at least one clip"):
        edit.apply(d, spec, {"op": "remove", "chapter": 0, "index": 0})
    p = edit.apply(d, spec, {"op": "remove", "chapter": 1, "index": 0})
    assert [s for s, *_ in clips(p)[1]] == ["T003.01"]
    assert p["must_include_coverage"] == []  # its must-have went with it...
    assert not any("must-include item 1" in x for x in p["meta"]["problems"])  # ...on purpose, so nobody is told it's missing
    assert p["must_skips"] == ["the big wave"]
    p = edit.apply(d, spec, {"op": "add_must_have", "item": 1})
    assert [s for s, *_ in clips(p)[1]] == ["T002.01", "T003.01"]  # back, in shooting order
    assert {"item": 1, "shot": "T002.01"} in p["must_include_coverage"] and p["must_skips"] == []
    p = edit.apply(d, spec, {"op": "add_must_have", "item": 2})  # T003.02 is free: day 2 -> Beach
    assert "T003.02" in [s for s, *_ in clips(p)[1]]

    p = edit.apply(d, spec, {"op": "move", "chapter": 1, "index": 0, "to_chapter": 0, "to_index": 1})
    assert [s for s, *_ in clips(p)[0]] == ["T001.01", "T002.01"]
    p = edit.apply(d, spec, {"op": "lock", "chapter": 0, "index": 0, "locked": True})
    assert p["chapters"][0]["slots"][0]["locked"]
    p = edit.apply(d, spec, {"op": "lock", "chapter": 0, "index": 0, "locked": False})
    assert "locked" not in p["chapters"][0]["slots"][0]
    with pytest.raises(EditError, match="needs"):
        edit.apply(d, spec, {"op": "trim", "chapter": 0})
    with pytest.raises(EditError, match="unknown"):
        edit.apply(d, spec, {"op": "explode"})


def test_chapter_longer_and_shorter(tmp_path):
    d, spec = workspace(tmp_path)
    p = edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": 8})
    beach = clips(p)[1]
    assert len(beach) > 2 and all(s.startswith(("T002", "T003")) for s, *_ in beach)  # only the chapter's day
    before = sum(b - a for _, a, b in beach)
    p = edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": -(before - 6)})
    beach = clips(p)[1]
    assert "T002.01" in [s for s, *_ in beach]  # the must-have stays
    assert sum(b - a for _, a, b in beach) < before
    p = edit.apply(d, spec, {"op": "length", "chapter": 0, "seconds": 60})
    assert [s for s, *_ in clips(p)[0]] == ["T001.01", "T001.02"]  # day 1's one free shot
    with pytest.raises(EditError, match="no more strong"):
        edit.apply(d, spec, {"op": "length", "chapter": 0, "seconds": 60})  # and now nothing is left


def test_shorter_spares_locked_clips(tmp_path):
    d, spec = workspace(tmp_path)
    edit.apply(d, spec, {"op": "lock", "chapter": 1, "index": 1})
    with pytest.raises(EditError, match="locked, must-haves"):
        edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": -5})


def test_apply_many_is_one_undo_step_and_skips_bad_ops(tmp_path):
    d, spec = workspace(tmp_path)
    edit.apply(d, spec, {"op": "lock", "chapter": 1, "index": 1})
    p, skipped = edit.apply_many(d, spec, [{"op": "remove", "chapter": 1, "index": 1},
                                           {"op": "trim", "chapter": 1, "index": 0, "in": 0, "out": 8, "seconds": 0},
                                           {"op": "fly"}, {"op": "remove", "chapter": 7, "index": 0}])
    assert clips(p)[1][0] == ("T002.01", 0, 8) and len(clips(p)[1]) == 2
    assert skipped == ["remove: that clip is locked", "fly: unknown edit 'fly'", "remove: that clip is not in the cut"]
    assert edit.undo_steps(d) == 2


def test_candidates_prefer_the_same_day_and_skip_used_footage(tmp_path):
    d, spec = workspace(tmp_path)
    got = edit.candidates(d, spec, 1, 0)
    shots = [c["shot"] for c in got]
    assert "T003.01" not in shots and "T002.01" not in shots  # in the cut
    assert shots[:2] == ["T002.02", "T003.02"] and shots[-1].startswith("T001")
    assert got[0]["take_in"] == 11.0 and got[0]["summary"] == "shot T002.02"


class StubModel:
    """Answers the change box with fixed replies, one after another, and keeps the prompts."""

    def __init__(self, *data):
        self.data, self.asked, self.messages = list(data), [], None

    def chat_json(self, messages, schema, **kw):
        from types import SimpleNamespace
        self.messages = messages
        self.asked.append(messages)
        return SimpleNamespace(data=self.data.pop(0) if len(self.data) > 1 else self.data[0])


def test_change_box_applies_the_models_edits(tmp_path):
    from engine.change import run_change
    from spike.config import Config
    d, spec = workspace(tmp_path)
    model = StubModel({"message": "Moved the reef to the end and dropped the wave.",
                       "ops": [{"op": "move", "chapter": 1, "index": 0, "to_index": 5},
                               {"op": "replace", "chapter": 1, "index": 0, "shot": "T001.01"}]},
                      {"message": "I can't", "ops": []})
    out = run_change(Config(), d, spec, "end on the reef", model=model)
    assert out == {"ops": 2, "applied": 1, "skipped": 1}
    assert "These didn't work:\n- replace: that footage is already in Arrival" in model.asked[1][1]["content"]
    prompt = model.asked[0][1]["content"]
    assert "Chapter 1: Beach" in prompt and "T002.02" in prompt and "end on the reef" in prompt
    assert "2. the reef (shots T003.02, T002.02) (MISSING)" in prompt
    rec = json.loads((d / "change.json").read_text(encoding="utf-8"))
    assert rec["message"] == "Clips changed places." and rec["skipped"] == ["replace: that footage is already in Arrival"]
    assert [s["shot"] for s in json.loads((d / "plan.json").read_text(encoding="utf-8"))["chapters"][1]["slots"]] == ["T003.01", "T002.01"]
    assert edit.undo_steps(d) == 1


def test_apply_many_indexes_mean_the_cut_as_listed(tmp_path):
    d, spec = workspace(tmp_path)
    edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": 8})  # Beach: 4 clips
    before = [s for s, *_ in clips(json.loads((d / "plan.json").read_text(encoding="utf-8")))[1]]
    p, skipped = edit.apply_many(d, spec, [{"op": "remove", "chapter": 1, "index": 1},
                                           {"op": "remove", "chapter": 1, "index": 2},
                                           {"op": "move", "chapter": 1, "index": 0, "to_index": -1}])
    assert skipped == []
    assert [s for s, *_ in clips(p)[1]] == [before[3], before[0]]  # clips 1 and 2 of the listing, then 0 to the end


def with_shots(d):
    """Each take is one continuous shot cut into two 10 s windows, so windows run on into each other."""
    rows = [{"id": f"T{t:03d}.{s + 1:02d}", "take": f"T{t:03d}", "start": s * 10.0, "end": s * 10.0 + 10,
             "kind": "window", "shot_index": 0} for t in range(1, 4) for s in range(2)]
    (d / "shots.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def test_trim_limits_and_reaching_into_earlier_footage(tmp_path):
    d, spec = workspace(tmp_path)
    with_shots(d)
    plan = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    plan["chapters"][0]["slots"][0].update(shot="T001.02", **{"in": 2, "out": 6})
    (d / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    cut = edit.Cut.load(d, spec)
    # T001.01 runs on into T001.02: the start can go back 10 s; the end stops where the take does
    assert cut.limits(cut.slot(0, 0)) == (-10.0, 10.0)
    # T002.01 is followed by T002.02 (unused) but nothing comes before it
    assert cut.limits(cut.slot(1, 0)) == (0.0, 20.0)

    p = edit.apply(d, spec, {"op": "trim", "chapter": 0, "index": 0, "in": -3, "out": 6})
    s = p["chapters"][0]["slots"][0]
    assert (s["shot"], s["in"], s["out"], s["trimmed"]) == ("T001.01", 7.0, 16.0, True)
    assert (s["take_in"], s["take_out"]) == (7.0, 16.0)  # the same footage, anchored in the earlier window
    with pytest.raises(EditError, match="no earlier footage"):
        edit.apply(d, spec, {"op": "trim", "chapter": 0, "index": 0, "in": -8, "out": 16})

    # moving the start past the end of its window anchors it in the next one again; must-have coverage follows
    p = edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 0, "in": 0, "out": 14})
    p = edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 0, "in": 11, "out": 14})
    s = p["chapters"][1]["slots"][0]
    assert (s["shot"], s["in"], s["out"]) == ("T002.02", 1.0, 4.0)
    assert p["must_include_coverage"] == [{"item": 1, "shot": "T002.02"}, {"item": 2, "shot": "T002.02"}]  # it shows the reef too

    # a swap is a new clip: it snaps to the beat again
    p = edit.apply(d, spec, {"op": "replace", "chapter": 1, "index": 1, "shot": "T003.02"})
    assert "trimmed" not in p["chapters"][1]["slots"][1]


def test_trimmed_clips_keep_their_edges_on_beats():
    import numpy as np

    from spike.render import Clip, fit_to_beats
    beats = np.arange(0, 60, 0.5) + 0.2  # a beat every 0.5 s, none on a whole second
    clips = [Clip("a", "T", 0, 4, 0, 20), Clip("b", "T", 10, 13, 0, 20, keep=True), Clip("c", "T", 5, 8, 0, 20)]
    fit_to_beats(clips, beats)
    assert clips[0].snapped and clips[0].length != 4
    assert not clips[1].snapped and (clips[1].take_in, clips[1].take_out) == (10, 13)
    end_b = clips[0].length + clips[1].length
    assert clips[2].snapped and any(abs(end_b + clips[2].length - b) < 0.04 for b in beats)


def chapter_shots(plan, i):
    return [s["shot"] for s in plan["chapters"][i]["slots"]]


def test_a_must_have_swapped_for_the_same_moment_is_not_missing(tmp_path):
    d, spec = workspace(tmp_path)
    spec.must_include = ["the big wave (shots T002.01)"]
    p, _ = edit.apply_many(d, spec, [{"op": "replace", "chapter": 1, "index": 0, "shot": "T002.02"}])
    assert p["must_include_coverage"] == [{"item": 1, "shot": "T002.02"}]  # the next ten seconds of the same recording
    p, _ = edit.apply_many(d, spec, [{"op": "replace", "chapter": 1, "index": 0, "shot": "T003.02"}])
    assert any("must-include item 1" in x for x in p["meta"]["problems"])  # the AI lost it, and nobody asked for that
    p = edit.apply(d, spec, {"op": "skip_must_have", "item": 1})
    assert not any("must-include" in x for x in p["meta"]["problems"])
    with pytest.raises(EditError, match="not in the story"):
        edit.apply(d, spec, {"op": "skip_must_have", "item": 9})


def test_what_someone_left_out_stays_left_out_in_the_next_cut(tmp_path):
    d, spec = workspace(tmp_path)
    p = edit.apply(d, spec, {"op": "remove", "chapter": 1, "index": 0})
    edit.place_in_new_cut(d, spec, [], must_skips=[*p["must_skips"], "gone from the story"])
    p = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    assert p["must_skips"] == ["the big wave"] and not any("must-include item 1" in x for x in p["meta"]["problems"])


def test_an_unused_shot_can_be_added_where_it_belongs(tmp_path):
    d, spec = workspace(tmp_path)
    p = edit.apply(d, spec, {"op": "add", "chapter": 1, "shot": "T002.02"})
    assert chapter_shots(p, 1) == ["T002.01", "T002.02", "T003.01"]
    p = edit.apply(d, spec, {"op": "add", "chapter": 1, "shot": "T003.02", "index": 0})
    assert chapter_shots(p, 1)[0] == "T003.02"
    with pytest.raises(EditError, match="already in"):
        edit.apply(d, spec, {"op": "add", "chapter": 0, "shot": "T003.02"})


def leave_out(d, shots, what="surfing"):
    (d / "wishes.json").write_text(json.dumps({"wishes": {"leave_out": {"what": [what], "shots": shots}}}), encoding="utf-8")


def test_a_change_never_brings_back_what_the_description_leaves_out(tmp_path):
    from engine.change import run_change
    from spike.config import Config
    d, spec = workspace(tmp_path)
    spec.must_include = []
    leave_out(d, ["T002.02"])
    p = edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": 20})
    assert "T003.02" in chapter_shots(p, 1) and "T002.02" not in chapter_shots(p, 1)
    assert "T002.02" not in [c["shot"] for c in edit.candidates(d, spec, 1, 0)]
    before = (d / "plan.json").read_text(encoding="utf-8")
    model = StubModel({"message": "Added the surfer.", "ops": [{"op": "add", "chapter": 1, "shot": "T002.02"}]}, {"message": "", "ops": []})
    run_change(Config(), d, spec, "a longer beach", model=model, brief="Our week. Leave out the surfing.")
    asked = model.asked[0][1]["content"]
    assert "T002.02" not in asked.split("Unused good shots:")[1].split("Must-haves:")[0] and "Leave out the surfing" in asked
    assert (d / "plan.json").read_text(encoding="utf-8") == before
    assert json.loads((d / "change.json").read_text(encoding="utf-8"))["message"] == "Nothing changed."
    # unless that's what they ask for
    model = StubModel({"message": "", "ops": [{"op": "add", "chapter": 1, "shot": "T002.02"}]})
    run_change(Config(), d, spec, "put the surfer back", model=model)
    assert "They changed their mind" in model.asked[0][1]["content"] and "changed their mind" not in asked
    assert "T002.02" in chapter_shots(json.loads((d / "plan.json").read_text(encoding="utf-8")), 1)


def test_people_are_told_what_changed_not_what_the_ai_says(tmp_path):
    from engine.change import run_change
    from spike.config import Config
    d, spec = workspace(tmp_path)
    told = lambda: json.loads((d / "change.json").read_text(encoding="utf-8"))
    model = StubModel({"message": "Made the arrival shorter and added lots of reef.",
                       "ops": [{"op": "trim", "chapter": 0, "index": 0, "in": 1, "out": 4}, {"op": "add", "chapter": 5, "shot": "T002.02"}]},
                      {"message": "", "ops": [{"op": "add", "chapter": 1, "shot": "T002.02"}]})
    assert run_change(Config(), d, spec, "shorter arrival, more reef", model=model) == {"ops": 3, "applied": 2, "skipped": 0}
    assert "“Arrival” is 1 s shorter." in told()["message"] and "1 clip was added: “shot T002.02”." in told()["message"] and "lots" not in told()["message"]
    assert edit.undo_steps(d) == 1  # both tries are one step
    run_change(Config(), d, spec, "add a whale", model=StubModel({"message": "There is no whale in your footage.", "ops": []}))
    assert told()["message"] == "Nothing changed. There is no whale in your footage." and told()["changed"] is False


def test_shorter_is_not_gone(tmp_path):
    from engine.change import still_there
    d, spec = workspace(tmp_path)
    cat = [json.loads(x) for x in (d / "catalog.jsonl").read_text(encoding="utf-8").splitlines()]
    says = {"T002.01": "A campfire burning at night", "T003.01": "A dog by the campfire", "T001.01": "A dog in a campervan"}
    for r in cat:
        r["desc"]["summary"] = says.get(r["id"], "The sea")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")
    cut = edit.Cut.load(d, spec)
    gone = lambda i: {"op": "remove", "chapter": 1, "index": i}
    made = lambda ops, asked: [(o["op"], o.get("out")) for o in still_there(ops, asked, cut)]
    assert made([gone(0)], "Shorter campfire, more of the dogs") == [("remove", None)]  # another clip still shows it
    assert made([gone(0), gone(1)], "Shorter campfire, more of the dogs") == [("trim", 3.0), ("remove", None)]
    assert made([gone(0), gone(1), {"op": "replace", "chapter": 1, "index": 0, "shot": "T002.02"}], "Less campfire") == [("trim", 3.0), ("remove", None)]
    assert made([gone(0), gone(1)], "Remove the campfire and make the van shorter") == [("remove", None)] * 2
