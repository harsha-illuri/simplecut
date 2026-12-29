"""What a description asks for outright is kept to by code, whatever the AI does with it afterwards."""

from __future__ import annotations

import json

import pytest

from fake_llama import FakeLlama
from spike import wishes as asked
from spike.config import Endpoint
from spike.llm import LocalModel
from spike.plan import Spec, validate
from spike.story import check_proposal
from test_plan import rec, slot

BRIEF = "Our weekend, all about the dogs, ending on the sunset. Leave out the surfing."
NONE = {k: [] for k in asked.KINDS}


def day():
    """A drive, a dog, surfing, a dog, the sunset, a campfire."""
    return [rec(f"T00{i}.01", take=f"T00{i}", fit=fit, time=f"2026-05-02T{8 + 2 * i:02d}:00:00") for i, fit in enumerate([3, 5, 5, 4, 4, 5], 1)]


WISHES = {"leave_out": {"what": ["surfing"], "shots": ["T003.01"]}, "about": {"what": ["dogs"], "shots": ["T002.01", "T004.01"]},
          "end_on": {"what": ["sunset"], "shots": ["T005.01"]}}


def model(fake):
    return LocalModel(Endpoint(name="f", url=fake.url))


def test_wishes_are_read_once_matched_and_kept(tmp_path):
    def respond(payload, i):
        if i == 0:
            return json.dumps({**NONE, "leave_out": [{"quote": "Leave out the surfing", "what": "surfing"}],
                               "about": [{"quote": "all about the dogs", "what": "dogs"}],
                               "end_on": [{"quote": "ending on the sunset", "what": "sunset"}],
                               "open_on": [{"quote": "start with a drone shot", "what": "drone shot"}]})  # nobody wrote that
        text = payload["messages"][1]["content"]
        assert "surfing" in text and "drone" not in text
        return json.dumps({k: w["shots"] for k, w in WISHES.items()})

    with FakeLlama(respond, wishes=True) as fake:
        assert asked.read_wishes(model(fake), BRIEF, day(), tmp_path) == WISHES
        assert asked.read_wishes(model(fake), BRIEF, day(), tmp_path) == WISHES and len(fake.requests) == 2  # the plan reuses them


def test_a_description_without_wishes_costs_one_question(tmp_path):
    with FakeLlama(lambda p, i: json.dumps(NONE), wishes=True) as fake:
        assert asked.read_wishes(model(fake), "A week by the sea.", day(), tmp_path) == {} and len(fake.requests) == 1
    assert [r["desc"]["brief_fit"] for r in asked.apply(day(), {})] == [3, 5, 5, 4, 4, 5]
    assert asked.brief_with("A week by the sea.", {}, day()) == "A week by the sea."


def test_an_ai_that_cant_read_wishes_doesnt_stop_the_film(tmp_path):
    with FakeLlama(lambda p, i: "no idea", wishes=True) as fake:
        assert asked.read_wishes(model(fake), BRIEF, day(), tmp_path) == {}
    assert not (tmp_path / "wishes.json").exists()


def test_left_out_is_gone_and_the_subject_counts_for_more():
    cat = day()
    cat[1]["next"] = "T003.01"
    kept = asked.apply(cat, WISHES)
    assert "T003.01" not in [r["id"] for r in kept] and "next" not in kept[1]
    assert {r["id"]: r["desc"]["brief_fit"] for r in kept} == {"T001.01": 2, "T002.01": 5, "T004.01": 5, "T005.01": 3, "T006.01": 4}
    assert asked.notes(WISHES, day()) == ["1 moment was left out because you asked for no surfing."]
    everything = {"leave_out": {"what": ["all of it"], "shots": [r["id"] for r in day()]}}
    assert len(asked.apply(day(), everything)) == 6


def film(*chapters):
    by_id = {r["id"]: r for r in day()}
    spec = Spec(auto_length=True, chapters=[{"name": n} for n, _ in chapters])
    return {"title": "t", "chapters": [{"name": n, "slots": [slot(s) for s in shots]} for n, shots in chapters], "must_include_coverage": []}, by_id, spec


def shots(plan):
    return [[s["shot"][:4] for s in c["slots"]] for c in plan["chapters"]]


@pytest.mark.parametrize("chapters, want", [
    ([("A", ["T002.01", "T005.01", "T006.01"])], [["T002", "T006", "T005"]]),  # moved
    ([("A", ["T002.01"]), ("B", ["T004.01", "T006.01"])], [["T002"], ["T004", "T006", "T005"]]),  # it wasn't in the film
    ([("A", ["T005.01"]), ("B", ["T006.01"])], [["T006"], ["T005"]]),  # a chapter of its own goes last
    ([("A", ["T002.01", "T005.01"])], [["T002", "T005"]])])
def test_the_film_ends_where_it_was_asked_to(chapters, want):
    plan, by_id, spec = film(*chapters)
    held = asked.place_ends(plan, by_id, spec, WISHES)
    assert shots(plan) == want and held == {"T005.01"} and plan["chapters"][-1]["slots"][-1]["role"] == "closer"
    assert not validate(plan, by_id, spec).problems


def test_it_opens_where_it_was_asked_to_and_a_missing_wish_changes_nothing():
    plan, by_id, spec = film(("A", ["T001.01", "T002.01"]), ("B", ["T006.01", "T004.01"]))
    asked.place_ends(plan, by_id, spec, {"open_on": {"what": ["campfire"], "shots": ["T006.01"]}, "end_on": {"what": ["snow"], "shots": []}})
    assert shots(plan) == [["T006", "T001", "T002"], ["T004"]]


def test_what_the_film_is_about_fills_half_of_it():
    plan, by_id, spec = film(("A", ["T001.01", "T002.01", "T003.01", "T004.01", "T006.01", "T005.01"]))
    assert asked.keep_about(plan, by_id, WISHES, {"T005.01"}) == 2
    assert len(shots(plan)[0]) == 4 and {"T002", "T004", "T005"} < set(shots(plan)[0]) and "T001" not in shots(plan)[0]
    must = [{"moment": n, "shots": [s]} for n, s in (("drive", "T001.01"), ("dog", "T002.01"), ("fire", "T006.01"), ("dogs", "T004.01"))]
    assert [m["moment"] for m in asked.first_about(must, WISHES, day())] == ["drive", "dog", "dogs"]
    assert asked.first_about(must, {}, day()) == must


def test_one_day_is_one_chapter_named_after_the_film():
    p = {"title": "Our weekend", "must_haves": [], "tone": "", "shape": "", "minutes": {"min": 0, "max": 0},
         "chapters": [{"name": "Pancakes", "days": ["2026-05-02"], "hint": "breakfast"}, {"name": "Dusk", "days": ["2026-05-02"], "hint": "the fire"}]}
    out, notes = check_proposal(p, day())
    assert out["chapters"] == [{"name": "Our weekend", "days": ["2026-05-02"], "hint": "breakfast; the fire"}]
    assert notes == ["“Dusk” is on the same day as “Our weekend”, so they are one chapter."]
