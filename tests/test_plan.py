from __future__ import annotations

import json

import pytest

from fake_llama import FakeLlama
from spike import moments as mo
from spike.config import Endpoint
from spike.plan import (CHAPTER_SCHEMA, OUTLINE_SCHEMA, Spec, budgets, check_chapter, compact_catalog, covered,
                        link_windows, merge_close, plan_baseline, plan_with_model, run_plan, validate)
from spike.llm import LocalModel


def rec(id, dur=6.0, focus="people", fit=3, time="2026-03-01T10:00:00+00:00", take="T001", start=0.0):
    return {"id": id, "take": take, "start": start, "end": start + dur, "duration": dur, "time": time,
            "stats": {"sharpness": 100.0},
            "desc": {"summary": f"shot {id}", "people": [{"who": "toddler", "doing": "playing"}], "setting": "beach",
                     "place": None, "emotion": "joyful", "focus": focus, "moment_type": "play",
                     "best_span": {"start": 1.0, "end": 4.0}, "brief_fit": fit, "fit_reason": "x",
                     "usable": True, "quality_issue": None}}


def slot(shot, a=0.0, b=4.0, alts=()):
    return {"role": "interaction", "shot": shot, "in": a, "out": b, "reason": "r",
            "alternates": [{"shot": s, "in": 0, "out": 2} for s in alts]}


def pick(moment, alts=()):
    """A slot as the model gives it: a whole moment, no times."""
    return {"role": "interaction", "moment": moment, "reason": "r", "alternates": list(alts)}


CAT = {r["id"]: r for r in [rec("T001.01"), rec("T001.02", focus="place", start=6.0), rec("T002.01", take="T002"),
                             rec("T002.02", focus="place", take="T002", start=6.0)]}
SPEC = Spec(min_minutes=0.2, max_minutes=0.3, places_share_min=0.3, places_share_max=0.7,
            chapters=[{"name": "Arrival"}, {"name": "Beach"}], must_include=["first sand"])


def good_plan():
    return {"title": "t", "chapters": [
        {"name": "Arrival", "slots": [slot("T001.01", 0, 4, ["T002.01"]), slot("T001.02", 0, 4)]},
        {"name": "Beach", "slots": [slot("T002.01", 0, 4), slot("T002.02", 0, 3)]},
    ], "must_include_coverage": [{"item": 1, "shot": "T002.01"}]}


def test_valid_plan_has_no_problems():
    c = validate(good_plan(), CAT, SPEC)
    assert c.problems == [] and c.runtime_s == 15 and c.places_share == pytest.approx(7 / 15)


@pytest.mark.parametrize("mutate,kind", [
    (lambda p: p["chapters"][0]["slots"][0].update(shot="T999.01"), "unknown_shot"),
    (lambda p: p["chapters"][0]["slots"][0].update({"in": 3.0, "out": 9.0}), "bad_time"),
    (lambda p: p["chapters"][0]["slots"][0].update({"in": 2.0, "out": 1.0}), "bad_time"),
    (lambda p: p["chapters"][0]["slots"][0].update({"in": 2.0, "out": 2.5}), "too_short"),
    (lambda p: p["chapters"][0]["slots"][0]["alternates"][0].update(shot="T404.01"), "unknown_shot"),
    (lambda p: p["chapters"][1]["slots"][0].update(shot="T001.01"), "reused"),
    (lambda p: p["chapters"].reverse(), "chapters"),
    (lambda p: p.update(must_include_coverage=[]), "must_include"),
    (lambda p: p.update(must_include_coverage=[{"item": 1, "shot": "T009.09"}]), "coverage"),
    (lambda p: [s.update(shot=s["shot"]) for s in p["chapters"][0]["slots"]] and
               p["chapters"][0]["slots"].append(slot("T001.02", 3, 6)) or None, "reused"),
])
def test_validation_catches(mutate, kind):
    p = good_plan()
    mutate(p)
    assert kind in validate(p, CAT, SPEC).kinds


def test_places_share_and_runtime_checked():
    p = good_plan()
    p["chapters"][0]["slots"].pop(1)
    p["chapters"][1]["slots"].pop(1)  # no place shots left
    kinds = validate(p, CAT, SPEC).kinds
    assert "places_share" in kinds and "runtime" in kinds


def test_spec_loads_and_renders(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text('min_minutes = 7\nmax_minutes = 10\nplaces_share_min = 0.33\n'
                 'must_include = ["first touch of sand", "candles"]\n'
                 '[[chapters]]\nname = "Arrival"\nhint = "airport"\n[[chapters]]\nname = "Birthday"\n', encoding="utf-8")
    s = Spec.load(f)
    text = s.render()
    assert "33%" in text and "1. first touch of sand" in text and "- Arrival: airport" in text


def test_example_story_spec_loads():
    from pathlib import Path
    s = Spec.load(Path(__file__).resolve().parents[1] / "story-spec.example.toml")
    assert s.chapters and s.must_include and 0 < s.places_share_min < 1


def test_compact_catalog_one_line_per_shot():
    lines = compact_catalog(list(CAT.values())).splitlines()
    assert len(lines) == len(CAT) + 1 and lines[1].startswith("T001.01 | 2026-03-01 10:00 | 6.0s | people/play")


def test_baseline_plan_is_valid_against_catalog():
    cat = {f"T{i:03d}.01": rec(f"T{i:03d}.01", focus="place" if i % 3 == 0 else "people", fit=1 + i % 5,
                                time=f"2026-03-0{1 + i % 3}T10:{i:02d}:00+00:00", take=f"T{i:03d}")
           for i in range(1, 40)}
    spec = Spec(min_minutes=1, max_minutes=2, places_share_min=0.3, places_share_max=0.6)
    p = plan_baseline(spec, list(cat.values()))
    c = validate(p, cat, spec)
    assert c.problems == [], c.problems
    assert [ch["name"] for ch in p["chapters"]] == ["Day 1", "Day 2", "Day 3"]


def strong_cat():
    """CAT with every shot scored 4: strong enough for code to add, and for chapter budgets."""
    return {k: {**v, "desc": {**v["desc"], "brief_fit": 4}} for k, v in CAT.items()}


def schema_name(payload):
    return payload["response_format"]["json_schema"]["name"]


OUTLINE = {"title": "t", "chapters": [{"name": "Arrival", "days": ["2026-03-01"], "seconds": 8, "place_seconds": 3, "idea": "i"},
                                      {"name": "Beach", "days": ["2026-03-01"], "seconds": 8, "place_seconds": 3, "idea": "i"}]}


def test_model_plans_outline_then_each_chapter():
    chapters = [{"slots": [pick("T001.01a", ["T002.01a"]), pick("T001.02a")], "must_include_coverage": []},
                {"slots": [pick("T002.01a"), pick("T002.02a")],
                 "must_include_coverage": [{"item": 1, "shot": "T002.01a"}]}]
    seen = []

    def respond(payload, i):
        seen.append(payload)
        if schema_name(payload) == "outline":
            assert payload["response_format"]["json_schema"]["schema"] == OUTLINE_SCHEMA
            return json.dumps(OUTLINE)
        assert payload["response_format"]["json_schema"]["schema"] == CHAPTER_SCHEMA
        return json.dumps(chapters[i - 1])

    with FakeLlama(respond) as fake:
        plan, check, calls = plan_with_model(LocalModel(Endpoint(name="f", url=fake.url)), "brief", SPEC,
                                             list(CAT.values()))
    assert calls == 3 and check.problems == [], check.problems
    assert [c["name"] for c in plan["chapters"]] == ["Arrival", "Beach"]
    assert plan["must_include_coverage"] == [{"item": 1, "shot": "T002.01"}]
    first = plan["chapters"][0]["slots"][0]
    assert (first["shot"], first["in"], first["out"]) == ("T001.01", 0.5, 4.5)  # the moment, whole
    assert first["alternates"] == [{"shot": "T002.01", "in": 0.5, "out": 4.5}]
    # every request starts with the same system + catalogue messages, so the prompt cache is reused
    assert all(p["messages"][:2] == seen[0]["messages"][:2] for p in seen)
    second = seen[2]["messages"][-1]["content"]
    assert "T001.01a" in second and "1. first sand" in second and "last chapter" in second


@pytest.mark.parametrize("answer, covered_by", [("T002.01", [{"item": 1, "shot": "T002.01"}]), (None, []), ("T009.09", [])])
def test_a_wanted_moment_the_model_forgot_to_name_is_looked_for_once(answer, covered_by):
    seen = []

    def respond(payload, i):
        name = schema_name(payload)
        if name == "outline":
            return json.dumps(OUTLINE)
        if name == "found":
            seen.append(payload["messages"][-1]["content"])
            return json.dumps({"found": [{"item": 1, "clip": answer}, {"item": 7, "clip": "T002.01"}]})
        return json.dumps({"slots": [[pick("T001.01a"), pick("T001.02a")], [pick("T002.01a"), pick("T002.02a")]][i - 1],
                           "must_include_coverage": []})

    with FakeLlama(respond) as fake:
        plan, check, _ = plan_with_model(LocalModel(Endpoint(name="f", url=fake.url)), "b", SPEC, list(CAT.values()))
    assert len(seen) == 1 and "T002.01: " in seen[0] and "1. first sand" in seen[0]
    assert plan["must_include_coverage"] == covered_by
    assert ("must_include" in check.kinds) == (not covered_by)  # only a clip that's in the film counts


def test_short_chapter_gets_feedback_then_code_tops_it_up():
    spec = Spec(min_minutes=0.1, max_minutes=0.2, chapters=[{"name": "Arrival"}])
    seen = []

    def respond(payload, i):
        seen.append(payload)
        if schema_name(payload) == "outline":
            return json.dumps({"title": "t", "chapters": [{"name": "Arrival", "days": ["2026-03-01"], "seconds": 9, "place_seconds": 0,
                                                           "idea": "i"}]})
        return json.dumps({"slots": [pick("T001.01a")], "must_include_coverage": []})

    with FakeLlama(respond) as fake:
        plan, check, calls = plan_with_model(LocalModel(Endpoint(name="f", url=fake.url)), "b", spec,
                                             list(strong_cat().values()), rounds=2)
    assert calls == 3
    assert "add up to" in seen[2]["messages"][-1]["content"]  # the shortfall went back to the model
    slots = plan["chapters"][0]["slots"]
    added = [s for s in slots if s["reason"].startswith("added by code")]
    assert added and {s["shot"] for s in slots} - {"T001.01"} == {s["shot"] for s in added}
    assert check.problems == [], check.problems


def test_check_chapter_flags_shots_used_in_earlier_chapters():
    c = check_chapter([slot("T001.01", 0, 4)], CAT, [("T001", 3.0, 6.0)], 4, 0)
    assert "reused" in c.kinds and "runtime" not in c.kinds


def test_budgets_follow_outline_and_scale_to_spec():
    spec = Spec(min_minutes=7, max_minutes=10, places_share_min=0.15, places_share_max=0.4,
                chapters=[{"name": "A"}, {"name": "B"}])
    even = budgets(spec, spec.chapters, None)
    assert even[0] == even[1] and sum(s for s, _ in even) == pytest.approx(510, abs=0.2)
    out = budgets(spec, spec.chapters, {"chapters": [{"name": "A", "seconds": 100, "place_seconds": 0},
                                                     {"name": "B", "seconds": 300, "place_seconds": 50}]})
    assert out[1][0] == pytest.approx(3 * out[0][0], abs=0.2)
    assert out[0][1] == 0 and out[1][1] == pytest.approx(0.18 * 510, abs=0.2)


def windowed():
    """T005 is one long shot cut into three 8 s windows, then a real cut to a second shot (T005.04)."""
    recs = [rec(f"T005.0{i}", dur=8.0, take="T005", start=8.0 * (i - 1)) for i in (1, 2, 3, 4)]
    link_windows(recs, {"T005.01": 0, "T005.02": 0, "T005.03": 0, "T005.04": 1})
    return {r["id"]: r for r in recs}


def test_link_windows_follows_one_shot_only():
    cat = windowed()
    assert cat["T005.01"]["next"] == "T005.02" and cat["T005.02"]["next"] == "T005.03"
    assert "next" not in cat["T005.03"]  # the real cut is never joined across
    assert "8.0s+" in compact_catalog(list(cat.values())).splitlines()[1]


def test_clip_may_run_on_into_the_next_window():
    cat = windowed()
    spec = Spec(min_minutes=0, max_minutes=1)
    ok = {"title": "t", "chapters": [{"name": "c", "slots": [slot("T005.01", 6.0, 11.0)]}],
          "must_include_coverage": []}
    assert validate(ok, cat, spec).problems == []
    assert covered("T005.01", 6.0, 11.0, cat) == ["T005.01", "T005.02"]
    # the window it ran into is used up
    ok["chapters"][0]["slots"].append(slot("T005.02", 1.0, 4.0))
    assert "reused" in validate(ok, cat, spec).kinds
    past_cut = {"title": "t", "chapters": [{"name": "c", "slots": [slot("T005.03", 6.0, 10.0)]}],
                "must_include_coverage": []}
    assert "bad_time" in validate(past_cut, cat, spec).kinds
    late_start = {"title": "t", "chapters": [{"name": "c", "slots": [slot("T005.01", 8.5, 10.0)]}],
                  "must_include_coverage": []}
    assert "bad_time" in validate(late_start, cat, spec).kinds  # must start inside its own window


@pytest.mark.slow
def test_run_plan_on_fixture_catalog(fixture_catalog):
    cfg = fixture_catalog
    spec = Spec(min_minutes=0.1, max_minutes=1.0, places_share_min=0.2, places_share_max=0.8)
    plan = run_plan(cfg, "brief", spec, baseline=True)
    assert plan["meta"]["problems"] == []
    s = plan["chapters"][0]["slots"][0]
    assert {"take", "take_in", "take_out", "source", "source_in", "source_out"} <= set(s)
    assert (cfg.run_dir / "plan.json").exists()


def test_short_chapter_asks_the_model_for_more_clips_in_batches():
    spec = Spec(min_minutes=0.1, max_minutes=0.2, chapters=[{"name": "Arrival"}])
    replies = [{"slots": [pick("T001.01a")], "must_include_coverage": []},
               {"slots": [pick("T002.01a"), pick("T001.01a")], "must_include_coverage": []},
               {"slots": [pick("T001.02a")], "must_include_coverage": []}]
    seen = []

    def respond(payload, i):
        seen.append(payload)
        if schema_name(payload) == "outline":
            return json.dumps({"title": "t", "chapters": [{"name": "Arrival", "days": ["2026-03-01"], "seconds": 9, "place_seconds": 0,
                                                           "idea": "i"}]})
        return json.dumps(replies[i - 1])

    with FakeLlama(respond) as fake:
        plan, check, calls = plan_with_model(LocalModel(Endpoint(name="f", url=fake.url)), "b", spec,
                                             list(strong_cat().values()))
    assert calls == 4  # outline, first pass, two batches; full at 9 s
    batch = seen[2]["messages"][-1]["content"]
    assert "Kept so far: 1 clips, 4s (T001.01a)" in batch and "add up to" in batch
    assert "1 of your clips were dropped" in seen[3]["messages"][-1]["content"]  # the reused T001.01
    slots = plan["chapters"][0]["slots"]
    assert [s["shot"] for s in slots] == ["T001.01", "T002.01", "T001.02"]  # shooting order, then place in the take
    assert not any(s["reason"].startswith("added by code") for s in slots)


def test_end_time_rounded_up_to_two_decimals_is_accepted():
    cat = {"T009.01": rec("T009.01", dur=6.8999)}
    p = {"title": "t", "chapters": [{"name": "c", "slots": [slot("T009.01", 2.0, 6.9)]}], "must_include_coverage": []}
    assert "bad_time" not in validate(p, cat, Spec(min_minutes=0, max_minutes=1)).kinds


def test_close_clips_from_one_shot_merge_and_play_through_the_gap():
    cat = windowed()  # T005.01-.03: one shot in 8 s windows; T005.04 after a real cut
    slots = [slot("T005.01", 1.0, 4.0), slot("T005.01", 6.0, 7.5), slot("T005.02", 2.0, 5.0),
             slot("T005.03", 7.0, 8.0), slot("T005.04", 0.0, 3.0)]
    slots[2]["role"] = "peak"
    out, renamed = merge_close(slots, cat, blocked=[])
    # 1-4 and 6-7.5 (gap 2 s) and T005.02 2-5 (= 10-13, gap 2.5 s) become one 1-13 clip;
    # T005.03 7-8 (= 23-24) is 10 s later, and T005.04 is past a real cut
    assert [(s["shot"], s["in"], s["out"]) for s in out] == [("T005.01", 1.0, 13.0), ("T005.03", 7.0, 8.0),
                                                            ("T005.04", 0.0, 3.0)]
    assert out[0]["role"] == "peak" and renamed == {"T005.02": "T005.01"}
    # footage used elsewhere is never played through
    out, _ = merge_close([slot("T005.01", 6.0, 7.5), slot("T005.02", 2.0, 5.0)], cat, blocked=[("T005", 7.6, 8.4)])
    assert len(out) == 2


def test_budgets_cap_chapters_by_their_footage_and_honour_fixed_seconds():
    spec = Spec(min_minutes=7, max_minutes=10, chapters=[{"name": "Home"}, {"name": "Beach"}, {"name": "Party",
                                                                                                  "seconds": 120}])
    outline = {"chapters": [{"name": "Home", "days": ["d1"], "seconds": 200},
                            {"name": "Beach", "days": ["d2"], "seconds": 200},
                            {"name": "Party", "days": ["d3"], "seconds": 50}]}
    b = budgets(spec, spec.chapters, outline, {"d1": 60.0, "d2": 2000.0, "d3": 600.0})
    assert b[2][0] == 120  # fixed by the spec
    assert b[0][0] == pytest.approx(0.35 * 60, abs=0.2)  # capped by its one minute of footage
    assert b[1][0] == pytest.approx(510 - 120 - 21, abs=0.3)  # takes what Home couldn't use


def test_code_never_adds_weak_filler_or_too_much_from_one_recording():
    from spike.plan import MAX_PER_TAKE_S, top_up

    cat = {r["id"]: r for r in [rec(f"T001.0{i}", fit=4, start=6.0 * i) for i in range(1, 9)]
           + [rec("T002.01", fit=2, take="T002")]}
    out = top_up([], cat, [], seconds=200, days={"2026-03-01"})
    assert all(s["shot"].startswith("T001") for s in out)  # the fit-2 shot is never added
    assert sum(s["out"] - s["in"] for s in out) <= MAX_PER_TAKE_S  # one recording, capped


def test_a_film_as_long_as_it_needs_has_every_scene_with_strong_footage():
    from spike.plan import missed_scenes

    at = lambda clock: f"2026-03-01T{clock}:00+00:00"
    cat = {r["id"]: r for r in [
        rec("T001.01", fit=4, time=at("10:00")), rec("T002.01", fit=4, take="T002", time=at("10:02")),  # one scene
        rec("T003.01", fit=4, take="T003", time=at("12:00")), rec("T004.01", fit=5, take="T004", time=at("12:03")),
        rec("T005.01", fit=2, take="T005", time=at("15:00")),  # nothing strong
        rec("T006.01", fit=4, take="T006", time="2026-03-02T10:00:00+00:00")]}  # another chapter's day
    first = slot("T001.01")
    out = missed_scenes([first], cat, [("T001", 0.0, 4.0)], {"2026-03-01"}, {}, mo.build(list(cat.values())))
    assert [s["shot"] for s in out] == ["T001.01", "T004.01"]  # the noon scene's best moment, and only that
