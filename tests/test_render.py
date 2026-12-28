from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest

from spike import ff
from spike.beats import beats_onset
from spike.plan import Spec, run_plan
from spike.render import Clip, extend_beats, fit_to_beats, run_render


def test_fit_snaps_cuts_to_beats():
    beats = np.arange(0, 60, 0.5)
    clips = [Clip("a", "T1", 2.0, 5.2, 0, 10), Clip("b", "T2", 1.0, 3.9, 0, 6), Clip("c", "T3", 0, 2.3, 0, 8)]
    fit_to_beats(clips, beats)
    ends = np.cumsum([c.length for c in clips])
    assert np.allclose(ends, np.round(ends * 2) / 2, atol=1 / 30)
    assert all(c.snapped and abs(c.shift) <= 0.5 for c in clips)


def test_fit_slides_in_point_back_when_shot_ends():
    clips = [Clip("a", "T1", 4.0, 5.8, 0, 6.0)]
    fit_to_beats(clips, np.array([0.0, 2.5, 5.0]))  # nearest beat: 2.5 -> clip grows past shot end
    c = clips[0]
    assert c.take_out <= 6.0 and c.length == pytest.approx(2.5) and c.take_in == pytest.approx(3.5)


def test_fit_keeps_length_when_no_beat_is_close():
    clips = [Clip("a", "T1", 0.0, 3.0, 0, 10)]
    fit_to_beats(clips, np.array([10.0, 20.0]))
    assert not clips[0].snapped and clips[0].length == pytest.approx(3.0)


def test_extend_beats_loops_the_grid():
    b = extend_beats(np.array([0.0, 1.0]), 2.0, 5.0)
    assert list(b[:6]) == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]


@pytest.mark.slow
def test_onset_tracker_finds_click_track(media):
    beats, down = beats_onset(media["root"] / "music.wav")
    assert len(beats) == pytest.approx(120, abs=2)
    assert np.median(np.diff(beats)) == pytest.approx(0.5, abs=0.01)
    assert np.abs(beats - np.round(beats * 2) / 2).max() < 0.08


@pytest.mark.slow
@pytest.mark.ml
def test_beat_this_finds_click_track(media):
    if importlib.util.find_spec("beat_this") is None:
        pytest.skip("ml extra not installed")
    from spike.beats import beats_beat_this

    beats, _ = beats_beat_this(media["root"] / "music.wav")
    assert np.abs(beats[:20] - np.arange(20) * 0.5).max() < 0.05


@pytest.mark.slow
def test_render_baseline_plan(media, fixture_catalog):
    cfg = fixture_catalog
    spec = Spec(min_minutes=0.1, max_minutes=1.0, places_share_min=0.2, places_share_max=0.8)
    run_plan(cfg, "brief", spec, baseline=True, out_name="plan-render.json")
    report = run_render(cfg, cfg.run_dir / "plan-render.json", media["root"] / "music.wav")
    out = cfg.run_dir / "render" / "plan-render.mp4"
    info = ff.probe(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1280, 720)
    assert any(s["codec_type"] == "audio" for s in info["streams"])
    assert report["rendered_s"] == pytest.approx(report["fitted_s"], abs=0.2)
    # Every cut with spare footage for it sits on the click track's 120 BPM grid, within the tracker's error.
    ends = np.cumsum([c["take_out"] - c["take_in"] for c in report["timeline"]])
    snapped = np.array([c["snapped"] for c in report["timeline"]])
    assert snapped.any() and np.abs(ends - np.round(ends * 2) / 2)[snapped].max() < 0.1
    # Clips stay inside their shots.
    segs = {json.loads(l)["id"]: json.loads(l) for l in (cfg.run_dir / "shots.jsonl").read_text(encoding="utf-8").splitlines()}
    for c in report["timeline"]:
        s = segs[c["shot"]]
        end = max(x["end"] for x in segs.values() if (x["take"], x["shot_index"]) == (s["take"], s["shot_index"]))
        assert s["start"] - 1e-3 <= c["take_in"] < c["take_out"] <= end + 1e-3


def test_merged_clip_keeps_its_full_length_across_windows(tmp_path):
    import dataclasses
    import json

    from spike.render import clips_from_plan
    from spike.shots import Segment

    def seg(i, start, shot_index):
        return Segment(id=f"T001.0{i}", take="T001", start=start, end=start + 8.0, kind="window",
                       shot_index=shot_index, portrait=False, luma=100.0, sharpness=100.0, motion=1.0, hashes=[])

    segs = [seg(1, 0.0, 0), seg(2, 8.0, 0), seg(3, 16.0, 1)]  # a real cut at 16 s
    (tmp_path / "shots.jsonl").write_text("".join(json.dumps(dataclasses.asdict(s)) + "\n" for s in segs), encoding="utf-8")
    plan = {"chapters": [{"slots": [{"shot": "T001.01", "take": "T001", "take_in": 5.0, "take_out": 14.0}]}]}
    (c,) = clips_from_plan(plan, tmp_path)
    assert (c.shot_start, c.shot_end) == (0.0, 16.0)  # the whole shot, not just its first window
    fit_to_beats([c], np.zeros(0))
    assert c.take_out - c.take_in == pytest.approx(9.0)  # not cut back to the 8 s window


@pytest.mark.slow
@pytest.mark.parametrize("gain_db", [-30, -6])
def test_the_film_is_levelled_to_one_loudness(tmp_path, gain_db):
    from spike.render import TARGET_LUFS, mix

    video, music, out = tmp_path / "v.mp4", tmp_path / "m.wav", tmp_path / "out.mp4"
    ff.ffmpeg("-f", "lavfi", "-i", "testsrc=size=320x180:rate=30:duration=12",
              "-f", "lavfi", "-i", f"sine=frequency=330:duration=12,volume={gain_db}dB",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", video)
    ff.ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:duration=12,volume={gain_db}dB", music)
    mix(video, music, out, 12.0, natural=1.0, duck=True)
    # measured before the 2 s fade-out at the end
    got = ff.loudness("-i", out, "-t", "9", "-af", "loudnorm=print_format=json", "-f", "null", "-")
    assert float(got["input_i"]) == pytest.approx(TARGET_LUFS, abs=1.5)
    assert float(got["input_tp"]) <= -1.0
