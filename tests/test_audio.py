from __future__ import annotations

import dataclasses
import json
import shutil

import numpy as np
import pytest

from spike.audio import (HOP_S, SR, TAG_NAMES, THRESHOLDS, clip_to, events_from_scores, load_audio, run_audio,
                         windows_of)
from spike.plan import compact_catalog, lively, sound_text
from spike.shots import run_shots


def test_windows_cover_the_audio_every_second():
    wins, centres = windows_of(np.zeros(int(5.5 * SR), dtype=np.float32))
    assert len(wins) == len(centres) == 5 and all(len(w) == 2 * SR for w in wins)
    assert centres[0] == pytest.approx(1.0) and centres[-1] == pytest.approx(5.0)


def test_runs_above_threshold_become_events():
    scores = np.zeros((6, len(TAG_NAMES)), dtype=np.float32)
    k = TAG_NAMES.index("laughter")
    scores[2:5, k] = [0.3, 0.9, 0.2]
    scores[0, TAG_NAMES.index("speech")] = THRESHOLDS["speech"] - 0.01  # just below: no event
    centres = np.arange(6) * HOP_S + 1.0
    ev = events_from_scores(scores, centres, duration=7.0)
    assert ev == [{"tag": "laughter", "start": 2.5, "end": 5.5, "score": 0.9}]


def test_clip_to_maps_take_times_into_a_segment():
    items = [{"tag": "laughter", "start": 7.0, "end": 9.0, "score": 0.5}, {"tag": "x", "start": 0, "end": 1}]
    assert clip_to(items, 8.0, 16.0) == [{"tag": "laughter", "start": 0.0, "end": 1.0, "score": 0.5}]


@pytest.fixture(scope="module")
def listened_run(ingested):
    """A private copy of the ingested run, so these tests don't change the shared fixtures."""
    shared, _ = ingested
    cfg = dataclasses.replace(shared, run_name="audio-tests", endpoints=list(shared.endpoints))
    shutil.copytree(shared.run_dir, cfg.run_dir, dirs_exist_ok=True)
    run_shots(cfg, detector="ffmpeg")
    return cfg


@pytest.mark.slow
def test_run_audio_writes_one_record_per_segment_and_keeps_words_off_the_console(listened_run, caplog):
    cfg = listened_run
    calls = {"tag": 0, "say": 0}

    def tagger(wins):
        calls["tag"] += 1
        s = np.zeros((len(wins), len(TAG_NAMES)), dtype=np.float32)
        s[:, TAG_NAMES.index("laughter")] = 0.9
        return s

    def transcriber(audio):
        calls["say"] += 1
        return [{"start": 0.5, "end": 1.5, "text": "secret family words"}], "en"

    caplog.set_level("INFO")
    recs = run_audio(cfg, tagger=tagger, transcriber=transcriber)
    lines = (cfg.run_dir / "audio.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(recs) == len(lines) > 0
    assert any(r["speech"] and r["speech"][0]["text"] == "secret family words" for r in recs)
    assert all(e["tag"] == "laughter" for r in recs for e in r["events"])
    assert "secret family words" not in caplog.text  # rule 6: transcripts never reach the console
    assert set(load_audio(cfg.run_dir)) == {r["id"] for r in recs}
    # cached per take: a second run calls neither model
    before = dict(calls)
    run_audio(cfg, tagger=tagger, transcriber=transcriber)
    assert calls == before


def test_planner_sees_the_sound_column():
    r = {"id": "T001.01", "time": None, "duration": 6.0, "desc": {
        "summary": "s", "people": [], "place": None, "emotion": "joyful", "focus": "people",
        "moment_type": "play", "best_span": {"start": 1, "end": 4}, "brief_fit": 3},
        "audio": {"events": [{"tag": "speech", "start": 0, "end": 6, "score": 0.9},
                             {"tag": "laughter", "start": 2.0, "end": 3.5, "score": 0.6}],
                  "speech": [{"start": 4.0, "end": 5.0, "text": "wow"}]}}
    assert sound_text(r) == 'laughter 2.0-3.5; says "wow" 4.0-5.0'
    assert compact_catalog([r]).splitlines()[1].endswith('laughter 2.0-3.5; says "wow" 4.0-5.0')
    assert lively(r) and not lively({**r, "audio": None}) and sound_text({**r, "audio": None}) == "-"


def test_whisper_retries_in_an_allowed_language_and_drops_unsure_lines():
    from types import SimpleNamespace as NS

    from spike.audio import WhisperTranscriber

    t = WhisperTranscriber.__new__(WhisperTranscriber)
    t.size, t.languages, calls = "small", ("en",), []

    def run(audio, language):
        calls.append(language)
        if language is None:  # detection says Japanese
            return [NS(start=0, end=1, text="カメラ", no_speech_prob=0.1, avg_logprob=-0.3)], \
                NS(language="ja", language_probability=0.9)
        return [NS(start=0, end=1, text="camera", no_speech_prob=0.1, avg_logprob=-0.4),
                NS(start=1, end=2, text="noise words", no_speech_prob=0.1, avg_logprob=-1.6)], \
            NS(language="en", language_probability=1.0)

    t._run = run
    out, lang = t(np.zeros(SR, dtype=np.float32))
    assert calls == [None, "en"] and lang == "en"
    assert out == [{"start": 0, "end": 1, "text": "camera"}]
