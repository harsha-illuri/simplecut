from __future__ import annotations

import importlib.util

import numpy as np
import pytest

from spike.shots import (
    Segment,
    Thresholds,
    analyse,
    dhash,
    hamming,
    load_segments,
    mark_duplicates,
    run_shots,
    shots_from_cuts,
    windows,
)


def expected_by_take(media, takes):
    """Manifest segments mapped into take time: {take_id: [(start, end, source, junk)]}."""
    files = {f["path"]: f for f in media["files"]}
    out = {}
    for t in takes:
        segs = []
        for part in t.parts:
            for s in files[part.path]["segments"]:
                segs.append((part.offset + s["start"], part.offset + s["end"], s["source"], s["junk"]))
        out[t.id] = segs
    return out


@pytest.fixture(scope="module")
def shot_run(ingested):
    cfg, takes = ingested
    segs = run_shots(cfg, detector="ffmpeg")
    return cfg, takes, segs


@pytest.mark.slow
def test_cuts_match_manifest(media, shot_run):
    _, takes, segs = shot_run
    for tid, exp in expected_by_take(media, takes).items():
        # Ignore the boundary between split files of one take when the source continues.
        want = sorted({round(a, 1) for a, _, _, _ in exp if a > 0})
        got = sorted({round(s.start, 1) for s in segs if s.take == tid and s.start > 0 and s.kind == "shot"})
        assert got == want, tid


@pytest.mark.slow
def test_junk_matches_manifest(media, shot_run):
    _, takes, segs = shot_run
    for tid, exp in expected_by_take(media, takes).items():
        for a, b, source, junk in exp:
            seg = next(s for s in segs if s.take == tid and abs(s.start - a) < 0.1)
            if source == "black":
                assert seg.junk == "black", seg.id
            elif source == "blur":
                assert seg.junk == "blur", seg.id
            else:
                assert seg.junk in (None, "duplicate"), (seg.id, seg.junk)


@pytest.mark.slow
def test_near_duplicates_found_within_orientation(shot_run):
    _, _, segs = shot_run
    by_id = {s.id: s for s in segs}
    dups = [s for s in segs if s.junk == "duplicate"]
    assert len(dups) == 4  # the GoPro repeats rgb, bars twice and mandel from other cameras
    for d in dups:
        assert by_id[d.dup_of].portrait == d.portrait and not by_id[d.dup_of].junk


@pytest.mark.slow
def test_long_take_is_windowed(shot_run):
    _, takes, segs = shot_run
    long_take = next(t for t in takes if t.duration == pytest.approx(24, abs=0.1))
    wins = [s for s in segs if s.take == long_take.id]
    assert len(wins) == 3 and all(w.kind == "window" and 5 <= w.duration <= 10 for w in wins)


@pytest.mark.slow
def test_cache_and_loading(shot_run, capsys):
    from spike import logs

    cfg, _, segs = shot_run
    logs.setup(None)
    again = run_shots(cfg, detector="ffmpeg")
    assert "(5 cached)" in capsys.readouterr().err
    assert [(s.id, s.junk) for s in again] == [(s.id, s.junk) for s in segs]
    kept = load_segments(cfg.run_dir)
    assert kept and all(not s.junk for s in kept)


@pytest.mark.slow
@pytest.mark.ml
def test_transnetv2_finds_same_cuts(media, ingested):
    if importlib.util.find_spec("transnetv2_pytorch") is None:
        pytest.skip("ml extra not installed")
    from spike.shots import boundaries_transnet

    cfg, takes = ingested
    take = next(t for t in takes if t.camera.startswith("GoPro"))
    cuts = boundaries_transnet(cfg.run_dir / take.proxy, 0.5)
    assert [round(c) for c in cuts] == [3, 5, 8, 11]


# --- unit tests -------------------------------------------------------------

def test_windows_are_5_to_10_seconds():
    th = Thresholds()
    assert windows(0, 9, th) == [(0, 9)]
    for d in (10.5, 14, 24, 61, 300):
        ws = windows(0, d, th)
        assert len(ws) > 1 and all(5 <= b - a <= 10 for a, b in ws), d
        assert ws[0][0] == 0 and ws[-1][1] == pytest.approx(d)


def test_shots_from_cuts():
    assert shots_from_cuts([3.0, 0.0, 12.0, 5.0], 10.0) == [(0, 3), (3, 5), (5, 10)]


def _seg():
    return Segment(id="T001.01", take="T001", start=0, end=2, kind="shot", shot_index=0)


def test_dark_night_scene_with_detail_is_not_black():
    rng = np.random.default_rng(0)
    frames = np.zeros((8, 90, 160), np.uint8)
    frames[:, 40:50, 70:80] = 230  # candles in a dark room
    frames += rng.integers(0, 6, frames.shape, dtype=np.uint8)
    s = _seg()
    analyse(s, frames, Thresholds())
    assert s.junk is None


def test_flat_dark_frames_are_black():
    s = _seg()
    analyse(s, np.full((8, 90, 160), 5, np.uint8), Thresholds())
    assert s.junk == "black"


def test_dhash_is_stable_and_discriminates():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 255, (90, 160)).astype(np.uint8)
    noisy = np.clip(a.astype(int) + rng.integers(-3, 4, a.shape), 0, 255).astype(np.uint8)
    b = rng.integers(0, 255, (90, 160)).astype(np.uint8)
    assert hamming(dhash(a), dhash(noisy)) <= 6
    assert hamming(dhash(a), dhash(b)) > 15


def test_duplicates_need_same_orientation():
    a, b = _seg(), _seg()
    b.id, b.portrait = "T002.01", True
    a.hashes = b.hashes = ["00ff00ff00ff00ff"] * 3
    mark_duplicates([a, b], Thresholds())
    assert b.junk is None
    c = _seg()
    c.id, c.take, c.hashes = "T003.01", "T003", ["00ff00ff00ff00fe"] * 3
    mark_duplicates([a, c], Thresholds())
    assert c.junk == "duplicate" and c.dup_of == a.id
    d = _seg()  # the same shot going on, hardly moving: a long conversation, not a repeat
    d.id, d.hashes = "T001.02", list(a.hashes)
    mark_duplicates([a, d], Thresholds())
    assert d.junk is None
