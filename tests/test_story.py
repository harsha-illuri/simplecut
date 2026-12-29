from __future__ import annotations

import json

import pytest

from fake_llama import FakeLlama
from spike.config import Endpoint
from spike.llm import LocalModel
from spike.plan import Spec
from spike.story import (PROPOSAL_SCHEMA, apply_answers, check_proposal, digest, load_proposal, place_share_ceiling,
                         problems, questions, run_story, spec_toml)


def rec(id, day, fit=3, focus="people", dur=8.0):
    return {"id": id, "take": id.split(".")[0], "start": 0.0, "end": dur, "duration": dur,
            "time": f"{day}T10:00:00+00:00", "stats": {"sharpness": 100.0},
            "desc": {"summary": f"shot {id}", "people": [], "setting": "beach", "place": None, "emotion": "joyful",
                     "focus": focus, "moment_type": "play", "best_span": {"start": 1, "end": 4},
                     "brief_fit": fit, "fit_reason": "x", "usable": True, "quality_issue": None}}


CAT = [rec("T001.01", "2026-03-01", fit=5), rec("T001.02", "2026-03-01"),
       rec("T002.01", "2026-03-02", focus="place"), rec("T003.01", "2026-03-03", fit=4, dur=90.0)]

PROPOSAL = {
    "title": "Trip", "tone": "upbeat, warm", "shape": "chronological", "minutes": {"min": 10, "max": 7},
    "chapters": [{"name": "Beach", "days": ["2026-03-02", "1999-01-01"], "hint": "sand"},
                 {"name": "Arrival", "days": ["2026-03-01"], "hint": "first look"}],
    "must_haves": [{"moment": "seeing the lighthouse", "shots": ["T001.01", "T999.01"]},
                   {"moment": "a made-up moment", "shots": ["T404.01"]}],
}


def test_proposal_is_checked_against_the_catalogue():
    p, notes = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    assert [c["name"] for c in p["chapters"]] == ["Arrival", "Beach", "March 3"]  # trip order; gap filled
    assert p["chapters"][1]["days"] == ["2026-03-02"]  # the unknown day is gone
    assert p["must_haves"] == [{"moment": "seeing the lighthouse", "shots": ["T001.01"]}]
    assert p["minutes"] == {"min": 7, "max": 10}
    assert len(notes) == 3


def test_defaults_make_a_spec_that_loads(tmp_path):
    p, _ = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    ceiling = place_share_ceiling(CAT, 8.5)
    qs = questions(p, ceiling)
    assert [q["id"] for q in qs] == ["balance", "chapters", "must_haves", "shape", "tone", "minutes"]
    spec = apply_answers(p, qs, {}, ceiling)
    assert len(spec.chapters) == 3 and spec.must_include == ["seeing the lighthouse (shots T001.01)"]
    assert spec.places_share_min <= ceiling  # never more than the footage can supply
    f = tmp_path / "story.toml"
    f.write_text(spec_toml(spec, "Trip"), encoding="utf-8")
    loaded = Spec.load(f)
    assert loaded.chapters == spec.chapters and loaded.must_include == spec.must_include
    assert "- Arrival (2026-03-01): first look" in loaded.render()


def test_answers_change_the_spec():
    p, _ = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    qs = questions(p, 0.5)
    spec = apply_answers(p, qs, {"chapters": [0, 2], "must_haves": [], "balance": "mostly places and sights",
                                 "minutes": [3, 5], "tone": "calm"}, 0.5)
    assert [c["name"] for c in spec.chapters] == ["Arrival", "March 3"]
    assert spec.must_include == [] and spec.places_share_min == 0.5 and spec.tone == "calm"
    assert (spec.min_minutes, spec.max_minutes) == (3, 5)


def test_a_story_saved_with_the_old_words_keeps_its_answer(tmp_path):
    p, _ = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    qs = questions(p, 0.5)
    want = apply_answers(p, qs, {"balance": "mostly people"}, 0.5)
    old = json.dumps({"questions": qs, "answers": {"balance": "mostly people"}}).replace("mostly people", "mostly family")
    (tmp_path / "s.json").write_text(old, encoding="utf-8")
    data = load_proposal(tmp_path / "s.json")
    assert "family" not in json.dumps(data)
    assert apply_answers(p, data["questions"], data["answers"], 0.5) == want


def test_digest_lists_notable_shots_and_each_days_best():
    many = [rec(f"T009.{i:02d}", "2026-03-05", fit=2) for i in range(10)] + [rec("T009.99", "2026-03-05", fit=3)]
    text = digest(CAT + many)
    assert "== 2026-03-01: 2 shots" in text and "T001.01 |" in text and "T002.01 |" in text
    assert "T001.02 |" in text  # not notable, but among its day's best six
    assert "T009.99 |" in text and sum(f"T009.{i:02d} |" in text for i in range(10)) == 5  # quiet day: best six


def test_tiny_days_fold_in_and_big_merged_days_are_flagged():
    p, notes = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    assert "joined" not in " ".join(notes)  # 2026-03-03 has 1.5 min: its own chapter
    tiny = [rec("T010.01", "2026-03-04", dur=6.0)]
    p, notes = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT + tiny)
    assert p["chapters"][-1]["days"] == ["2026-03-03", "2026-03-04"] and any("joined “March 3”" in n for n in notes)
    big = [rec(f"T02{i}.01", d, dur=200.0) for i, d in enumerate(["2026-03-01", "2026-03-02"])]
    merged = {**PROPOSAL, "chapters": [{"name": "Both", "days": ["2026-03-01", "2026-03-02"], "hint": ""}]}
    out = problems(merged, CAT + big)
    assert len(out) == 2 and "merges" in out[0] and "2026-03-03" in out[1]


def test_run_story_writes_spec_and_questions(cfg):
    cfg.run_dir.mkdir(parents=True)
    (cfg.run_dir / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in CAT), encoding="utf-8")

    def respond(payload, i):
        assert payload["response_format"]["json_schema"]["schema"] == PROPOSAL_SCHEMA
        assert "T001.01 |" in payload["messages"][1]["content"]
        return json.dumps(PROPOSAL)

    with FakeLlama(respond) as fake:
        spec, out = run_story(cfg, "A week by the sea.", model=LocalModel(Endpoint(name="f", url=fake.url)))
        assert len(fake.requests) == 2  # day 2026-03-03 has 1.5 min and no chapter: one round of feedback
        assert "2026-03-03 (1.5 min of footage) is in no chapter" in fake.requests[1]["messages"][-1]["content"]
    saved = json.loads((cfg.run_dir / "story-proposal.json").read_text(encoding="utf-8"))
    assert [q["id"] for q in saved["questions"]][0] == "balance"
    assert saved["notes"][0] == "model fixed on feedback: 1 problems"
    assert Spec.load(cfg.run_dir / "story.toml").chapters == spec.chapters


@pytest.mark.parametrize("brief, minutes, want", [
    ("A week by the sea.", None, None), ("Our second day out", (0, 0), None),  # nobody asked for the length the model names
    ("A week by the sea, about 7 to 10 minutes", (0, 0), (7, 10)), ("Keep it to 10 min", None, (7, 10)),
    ("A week by the sea, about 10 minutes", (2, 3), (2, 3))])
def test_a_length_in_the_brief_counts_unless_one_was_chosen(cfg, brief, minutes, want):
    cfg.run_dir.mkdir(parents=True)
    (cfg.run_dir / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in CAT), encoding="utf-8")
    with FakeLlama(lambda payload, i: json.dumps(PROPOSAL)) as fake:
        spec, _ = run_story(cfg, brief, model=LocalModel(Endpoint(name="f", url=fake.url)), minutes=minutes)
    assert spec.auto_length == (want is None) and (want is None or (spec.min_minutes, spec.max_minutes) == want)


def test_as_long_as_it_needs(cfg):
    cfg.run_dir.mkdir(parents=True)
    (cfg.run_dir / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in CAT))
    with FakeLlama(lambda payload, i: json.dumps(PROPOSAL)) as fake:
        spec, out = run_story(cfg, "A week by the sea.", model=LocalModel(Endpoint(name="f", url=fake.url)), minutes=(0, 0))
    assert spec.auto_length and 0 < spec.min_minutes < spec.max_minutes <= 36
    assert next(q for q in out["questions"] if q["id"] == "minutes")["default"] == [0, 0]
    assert Spec.load(cfg.run_dir / "story.toml").auto_length and "as long as it needs" in spec.render()
    p = out["proposal"]
    p["worth"] = {d: 120.0 for c in p["chapters"] for d in c["days"]}
    days = [len(c["days"]) for c in p["chapters"]]
    one, every = (apply_answers(p, out["questions"], {"chapters": which}, 0.5) for which in ([0], list(range(len(days)))))
    assert one.max_minutes == round(days[0] * 2 * 1.2, 1) and every.max_minutes == round(sum(days) * 2 * 1.2, 1)  # more chapters, more film
    fixed = apply_answers(p, out["questions"], {"minutes": [2, 3]}, 0.5)
    assert not fixed.auto_length and (fixed.min_minutes, fixed.max_minutes) == (2, 3)
