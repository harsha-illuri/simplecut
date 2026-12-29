"""Clips are whole moments: nobody cut off, nothing too short to see (spike.moments, spike.edges)."""

from __future__ import annotations

import json
import random

import numpy as np
import pytest

from spike import moments as mo
from spike.plan import link_windows


def shot(sounds, length=24.0, window=8.0, take="T001", best=(2.0, 4.0), voice=()):
    """One continuous shot in windows, with its sound cut at window edges the way audio.jsonl is.
    sounds: (start, end, text or tag) in take times; a tag is one of audio's tag names."""
    from spike.audio import TAG_NAMES, clip_to
    recs = []
    n = round(length / window)
    for i in range(n):
        a, b = i * window, (i + 1) * window
        said = [{"start": s, "end": e, "text": t} for s, e, t in sounds if t not in TAG_NAMES]
        tags = [{"start": s, "end": e, "tag": t, "score": 0.5} for s, e, t in sounds if t in TAG_NAMES]
        recs.append({"id": f"{take}.{i + 1:02d}", "take": take, "start": a, "end": b, "duration": window,
                     "time": "2026-03-01T10:00:00", "stats": {"sharpness": 1.0},
                     "audio": {"speech": clip_to(said, a, b), "events": clip_to(tags, a, b),
                               "voice": clip_to([{"start": s, "end": e} for s, e in voice], a, b)},
                     "desc": {"summary": f"w{i + 1}", "people": [], "focus": "people", "moment_type": "play",
                              "emotion": "joyful", "place": None, "usable": True, "brief_fit": 4,
                              "best_span": {"start": best[0], "end": best[1]}}})
    link_windows(recs, {r["id"]: 0 for r in recs})
    return recs


def spans(moments):
    return [(m["start"], m["end"]) for m in moments]


def test_a_conversation_across_windows_is_one_moment():
    ms = mo.build(shot([(5.0, 7.5, "Look at this."), (7.8, 9.5, "Is it a crab?"), (10.2, 12.0, "It is!")]))
    talk = [m for m in ms if m["talk"]]
    assert len(talk) == 1
    m = talk[0]
    assert m["start"] < 5.0 and 12.0 < m["end"] <= 12.4 and m["windows"] == ["T001.01", "T001.02"]
    assert (m["shot"], m["in"], m["out"]) == ("T001.01", 4.8, 12.3)
    assert [s["text"] for s in m["audio"]["speech"]] == ["Look at this.", "Is it a crab?", "It is!"]  # whole again


def test_a_single_word_gets_room_around_it():
    (m,) = mo.build(shot([(3.0, 3.5, "Wow.")], length=8.0))
    assert m["duration"] == pytest.approx(mo.GOOD_CLIP_S) and m["start"] < 3.0 and m["end"] > 3.5


def test_a_long_conversation_splits_at_its_pause_and_says_it_goes_on():
    lines = [(i * 2.0, i * 2.0 + 1.7, f"line {i}.") for i in range(5)] \
        + [(11.0 + i * 2.0, 12.7 + i * 2.0, f"more {i}.") for i in range(5)]
    ms = [m for m in mo.build(shot(lines)) if m["talk"]]
    assert len(ms) == 2 and 9.7 <= ms[0]["end"] <= ms[1]["start"] <= 11.0
    assert ms[0]["next"] == ms[1]["id"] and "next" not in ms[1]


def test_voices_without_a_transcript_count_as_talk():
    ms = mo.build(shot([], voice=[(6.5, 10.5)]))
    assert any(m["talk"] and m["start"] <= 6.5 and m["end"] >= 10.5 for m in ms)
    old = shot([(6.0, 11.0, "speech")])  # analysed before voices were kept: the sound tag stands in
    for r in old:
        del r["audio"]["voice"]
    assert any(m["start"] <= 6.0 and m["end"] >= 11.0 for m in mo.build(old))


def test_quiet_footage_gives_one_moment_per_window():
    ms = mo.build(shot([], best=(2.0, 3.1)))
    assert [m["shot"] for m in ms] == ["T001.01", "T001.02", "T001.03"]
    assert all(m["duration"] == pytest.approx(mo.QUIET_S) for m in ms)


def test_moments_hold_for_any_talk():
    rng = random.Random(7)
    for _ in range(300):
        t, sounds = 0.0, []
        while True:
            a = t + rng.choice([0.0, 0.1, 0.4, 1.0, 3.0, 9.0]) * rng.random()
            b = a + rng.uniform(0.2, 6.0)
            if b > 48:
                break
            sounds.append((round(a, 2), round(b, 2), f"s{len(sounds)}"))
            t = b
        recs = shot(sounds, length=48.0, best=(rng.uniform(0, 3), rng.uniform(3.2, 8)))
        units = mo.talk(recs)["T001"]
        ms = mo.build(recs)
        assert len({m["id"] for m in ms}) == len(ms)
        for x, y in zip(ms, ms[1:]):
            assert x["end"] <= y["start"] + 1e-6  # no footage in two moments
        for m in ms:
            assert 0 <= m["start"] < m["end"] <= 48 and m["duration"] <= mo.MAX_CLIP_S + 0.01
            assert not mo.inside(m["start"], units) and not mo.inside(m["end"], units), (sounds, m["start"], m["end"])


def test_settle_finishes_the_sentence_and_holds_the_minimum():
    units = [mo.Unit(2.0, 5.0), mo.Unit(5.6, 9.0)]
    a, b = mo.settle(3.0, 4.2, 0, 20, units)
    assert a < 2.0 and b - a >= mo.GOOD_CLIP_S and not mo.inside(b, units)
    assert mo.settle(10.0, 11.1, 0, 20, units)[1] - mo.settle(10.0, 11.1, 0, 20, units)[0] >= 3.0 - 1e-6
    a, b = mo.settle(6.0, 8.0, 0, 20, units, hold=(6.0, 8.0))
    assert a <= 5.6 and b >= 9.0
    assert mo.settle(0.5, 1.5, 0, 2.0, []) == (0, 2.0)  # a shot that short: all of it


def test_settle_always_finds_a_pause_when_there_is_one():
    rng = random.Random(11)
    for _ in range(500):
        t, units = 0.0, []
        while t < 40:
            a = t + rng.uniform(0.0, 3.0)
            units.append(mo.Unit(a, a + rng.uniform(0.3, 5.0)))
            t = units[-1].end
        x = rng.uniform(0, 35)
        y = x + rng.uniform(0.5, 12)
        a, b = mo.settle(x, y, 0, 60, units)
        assert not mo.inside(a, units) and not mo.inside(b, units), (x, y, a, b, units)
        assert mo.GOOD_CLIP_S - 1e-3 <= b - a <= mo.MAX_CLIP_S + 1e-3


def test_sentences_split_at_full_stops_and_pauses():
    from spike.audio import sentences
    words = [(0.0, 0.4, " Look"), (0.4, 0.8, " here."), (0.9, 1.2, " Wait"), (2.4, 2.8, " what")]
    assert sentences(words) == [{"start": 0.0, "end": 0.8, "text": "Look here."},
                                {"start": 0.9, "end": 1.2, "text": "Wait"}, {"start": 2.4, "end": 2.8, "text": "what"}]


def test_beats_never_cut_into_talk_or_another_clip():
    from spike.render import Clip, fit_to_beats, set_pauses
    rng = random.Random(3)
    units = {"T": [mo.Unit(i * 10 + 1.0, i * 10 + 6.0) for i in range(6)]}
    for bpm in (60, 90, 140):
        clips = [Clip(str(i), "T", i * 10 + 0.8, i * 10 + 6.3, 0, 60) for i in range(6)]
        set_pauses(clips, units)
        fit_to_beats(clips, np.arange(rng.random(), 90, 60 / bpm))
        for i, c in enumerate(clips):
            assert c.take_in <= i * 10 + 1.0 and c.take_out >= i * 10 + 6.0
            assert not any(x.take_in < c.take_out - 1e-3 and x.take_out > c.take_in + 1e-3 for x in clips if x is not c)
        assert any(c.snapped for c in clips)


# --- the picture around the edges -----------------------------------------------------

class Looks:
    """A vision model that always gives the same answer (seconds from the first frame)."""

    def __init__(self, start, end):
        from types import SimpleNamespace
        self.reply, self.calls = {"action": "climbing", "start": start, "end": end}, 0
        self.endpoint = SimpleNamespace(model="fake")

    def chat_json(self, messages, schema, **kw):
        from types import SimpleNamespace
        self.calls += 1
        return SimpleNamespace(data=self.reply)


def edges(tmp_path, monkeypatch, recs, slots, model):
    from types import SimpleNamespace

    from spike import edges as e
    monkeypatch.setattr(e.ff, "frame_jpeg", lambda *a, **k: b"jpeg")
    monkeypatch.setattr(e, "load_takes", lambda d: [SimpleNamespace(id="T001", key="k", proxy="p.mp4")])
    plan = {"chapters": [{"name": "c", "slots": slots}], "must_include_coverage": [{"item": 1, "shot": slots[0]["shot"]}]}
    return e.finish_actions(SimpleNamespace(run_dir=tmp_path), plan, {r["id"]: r for r in recs}, model), plan


def test_an_unfinished_action_gets_to_finish(tmp_path, monkeypatch):
    recs = shot([(15.0, 16.5, "Done it!")])
    slots = [{"shot": "T001.02", "in": 1.0, "out": 5.0}]  # 9-13 s; frames start 3 s before
    model = Looks(0.5, 9.2)  # under way from 6.5 s, done at 15.2 s: in the middle of a sentence
    stats, plan = edges(tmp_path, monkeypatch, recs, slots, model)
    s = plan["chapters"][0]["slots"][0]
    assert stats["widened"] == 1 and (s["shot"], s["in"]) == ("T001.01", 6.5)
    assert s["out"] == pytest.approx(16.8)  # let them say it
    assert plan["must_include_coverage"] == [{"item": 1, "shot": "T001.01"}]
    edges(tmp_path, monkeypatch, recs, [{"shot": "T001.02", "in": 1.0, "out": 5.0}], model)
    assert model.calls == 1  # remembered


def test_a_clip_never_shrinks_or_runs_into_another(tmp_path, monkeypatch):
    recs = shot([])
    slots = [{"shot": "T001.01", "in": 1.0, "out": 5.0}, {"shot": "T001.01", "in": 6.0, "out": 10.0}]
    edges(tmp_path, monkeypatch, recs, slots, Looks(2.0, 2.5))
    assert [(s["in"], s["out"]) for s in slots] == [(1.0, 5.0), (6.0, 10.0)]
    (tmp_path / "b").mkdir()
    edges(tmp_path / "b", monkeypatch, recs, slots, Looks(0.0, 99.0))
    assert slots[0]["in"] == 0.0 and slots[0]["out"] <= slots[1]["in"] + 1e-6


def test_a_model_that_is_away_leaves_the_cut_as_it_is(tmp_path, monkeypatch):
    from spike.llm import ModelError

    class Away(Looks):
        def chat_json(self, *a, **k):
            self.calls += 1
            raise ModelError("gone")

    slots = [{"shot": f"T001.0{i}", "in": 2.0, "out": 6.0} for i in range(1, 6)]
    model = Away(0, 0)
    stats, _ = edges(tmp_path, monkeypatch, shot([], length=40.0), slots, model)
    assert model.calls == 3 and stats["failed"] == 5 and all((s["in"], s["out"]) == (2.0, 6.0) for s in slots)


# --- edits ---------------------------------------------------------------------------

def talking_workspace(tmp_path):
    from test_edit import with_shots, workspace
    d, spec = workspace(tmp_path)
    with_shots(d)
    rows = [{"id": f"T{t:03d}.01", "events": [], "speech": [{"start": 0.5, "end": 3.0, "text": "One."},
                                                           {"start": 4.0, "end": 7.5, "text": "Two."}]} for t in (2, 3)]
    (d / "audio.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return d, spec


def test_shorter_ends_at_a_pause_not_mid_sentence(tmp_path):
    from engine import edit
    d, spec = talking_workspace(tmp_path)
    edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 1, "in": 0.2, "out": 8.0})
    p = edit.apply(d, spec, {"op": "length", "chapter": 1, "seconds": -2.5})
    out = p["chapters"][1]["slots"][1]["out"]
    assert 3.0 <= out <= 4.0  # after "One.", never inside "Two."


def test_a_trim_by_the_model_lets_people_finish_but_yours_stays(tmp_path):
    from engine import edit
    d, spec = talking_workspace(tmp_path)
    p, skipped = edit.apply_many(d, spec, [{"op": "trim", "chapter": 1, "index": 1, "in": 2.0, "out": 6.0}])
    s = p["chapters"][1]["slots"][1]
    assert not skipped and s["in"] <= 0.5 and s["out"] >= 7.5 and "trimmed" not in s
    p = edit.apply(d, spec, {"op": "trim", "chapter": 1, "index": 1, "in": 2.0, "out": 6.0})
    s = p["chapters"][1]["slots"][1]
    assert (s["in"], s["out"], s["trimmed"]) == (2.0, 6.0, True)


def test_a_clip_across_two_files_of_a_split_recording_keeps_its_length(tmp_path):
    from spike.plan import resolve
    (tmp_path / "takes.json").write_text(json.dumps([{
        "id": "T001", "camera": "c", "created": None, "duration": 24.0, "gps": None, "orientation": "landscape",
        "hdr": None, "key": "k", "proxy": "p.mp4",
        "parts": [{"path": "a.mp4", "offset": 0.0, "duration": 10.0}, {"path": "b.mp4", "offset": 10.0, "duration": 14.0}]}]), encoding="utf-8")
    recs = {r["id"]: r for r in shot([])}
    s = {"shot": "T001.02", "in": 1.6, "out": 7.0, "alternates": []}
    resolve({"chapters": [{"slots": [s]}]}, recs, tmp_path)
    assert (s["take_in"], s["take_out"]) == (9.6, 15.0)
    assert (s["source"], s["source_in"], s["source_out"]) == ("a.mp4", 9.6, 10.0)


@pytest.mark.parametrize("rows,previews,listens", [
    ([{"id": "T001.01", "events": [], "speech": []}], True, 1),
    ([{"id": "T001.01", "events": [], "speech": [], "voice": []}], True, 0),
    ([{"id": "T001.01", "events": [], "speech": []}], False, 0),  # previews cleared: nothing to listen to
])
def test_a_cut_listens_again_to_events_analysed_before_voices_were_kept(tmp_path, monkeypatch, rows, previews, listens):
    from types import SimpleNamespace

    from engine import jobs
    (tmp_path / "audio.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    proxy = tmp_path / "p.mp4"
    if previews:
        proxy.write_bytes(b"")
    heard = []
    monkeypatch.setattr(jobs, "stage_audio", lambda *a: heard.append(1))
    lib = SimpleNamespace(event_dir=lambda e: tmp_path, takes_of=lambda e: [{"id": "T001", "proxy": str(proxy)}],
                          event_config=lambda e: None, event=lambda e: {}, assemble=lambda p: {"events": 1})
    assert jobs.stage_assemble(None, {"id": "p", "events": ["e"]}, lib) == {"events": 1} and len(heard) == listens


def test_a_moment_that_touches_the_window_before_starts_inside_its_own():
    m = mo._moment(shot([]), 7.96, 14.0, [])
    assert (m["shot"], m["in"], m["out"], m["start"]) == ("T001.02", 0.0, 6.0, 8.0)
