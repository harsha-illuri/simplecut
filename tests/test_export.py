"""Exporting from the original videos: the same moments as the preview, at the size, format and bit rate asked for."""

from __future__ import annotations

import json

import numpy as np
import pytest

from spike import ff, logs
from spike.ingest import MediaFile
from spike.render import Clip, Original, pieces, render_clip, run_render


def clip(take, a, b) -> Clip:
    return Clip(take.id, take.id, a, b, 0, take.duration)


@pytest.fixture(scope="module")
def originals(ingested, media) -> dict[str, Original]:
    cfg, takes = ingested
    files = {}
    for line in (cfg.run_dir / "media.jsonl").read_text(encoding="utf-8").splitlines():
        m = MediaFile(**json.loads(line))
        files[m.path] = m
    return {t.id: Original(media["trip"], {p.path: files[p.path] for p in t.parts}) for t in takes}


def video(path) -> dict:
    return next(s for s in ff.probe(path)["streams"] if s["codec_type"] == "video")


@pytest.mark.slow
def test_a_clip_from_the_original_shows_what_the_preview_showed(ingested, originals, tmp_path):
    cfg, takes = ingested
    assert any(len(t.parts) > 1 for t in takes) and any(t.hdr for t in takes) and any(t.orientation == "portrait" for t in takes)
    for t in takes:
        # across the join of a split recording, where there is one
        a = t.parts[1].offset - 1 if len(t.parts) > 1 else 1.0
        c, shots = clip(t, a, a + 2), []
        for name, original in (("proxy", None), ("original", originals[t.id])):
            out = tmp_path / f"{t.id}-{name}.mov"
            render_clip(t, original, cfg.run_dir, c, out, 1280, 720, ["-c:v", "libx264", "-crf", "12"], cfg)
            assert int(video(out)["nb_frames"]) == 60, (t.id, name)
            sound = next(s for s in ff.probe(out)["streams"] if s["codec_type"] == "audio")
            assert float(sound["duration"]) == pytest.approx(2.0, abs=1e-3)
            shots.append(ff.read_frames(out, width=160, height=90, gray=True).astype(float))
        off = [np.abs(shots[0][3:-3] - np.roll(shots[1], k, axis=0)[3:-3]).mean() for k in (0, -3, 3)]
        assert off[0] < 4 and off[0] <= min(off) + 0.5, (t.id, off)


def test_a_split_recording_is_read_from_the_right_files(ingested):
    _, takes = ingested
    t = next(t for t in takes if len(t.parts) > 1)
    join = t.parts[1].offset
    assert [p for p, _, _ in pieces(t, join - 1, 2)] == [t.parts[0].path, t.parts[1].path]
    assert pieces(t, join + 0.5, 1) == [(t.parts[1].path, pytest.approx(0.5), pytest.approx(1))]
    assert sum(s for _, _, s in pieces(t, join - 1.3, 2.6)) == pytest.approx(2.6)


@pytest.mark.slow
@pytest.mark.parametrize("size,fmt,codec", [("4k", "h264", "h264"), ("1080p", "hevc", "hevc")])
def test_the_film_has_the_size_format_and_bit_rate_asked_for(ingested, originals, media, tmp_path, size, fmt, codec):
    from engine.export import encode_args
    from engine.framing import size as frame_size
    cfg, takes = ingested
    slots = [{"shot": s["id"], "take": s["take"], "take_in": s["start"], "take_out": s["start"] + 1.4, "trimmed": True}
             for s in map(json.loads, (cfg.run_dir / "shots.jsonl").read_text(encoding="utf-8").splitlines())
             if s["end"] - s["start"] > 1.5] if (cfg.run_dir / "shots.jsonl").exists() else []
    if not slots:
        from spike.shots import run_shots
        run_shots(cfg, detector="ffmpeg")
        slots = [{"shot": s["id"], "take": s["take"], "take_in": s["start"], "take_out": s["start"] + 1.4, "trimmed": True}
                 for s in map(json.loads, (cfg.run_dir / "shots.jsonl").read_text(encoding="utf-8").splitlines()) if s["end"] - s["start"] > 1.5]
    slots = (slots * 20)[:20]
    plan = cfg.run_dir / f"plan-{size}.json"
    plan.write_text(json.dumps({"chapters": [{"slots": slots}]}), encoding="utf-8")
    seen, (w, h) = [], frame_size("wide", size)
    logs.set_progress_hook(lambda stage, done, total: seen.append((done, total)))
    try:
        rep = run_render(cfg, plan, media["root"] / "music.wav", width=w, height=h, originals=originals,
                         encode=encode_args(fmt, 12), snap=False)
    finally:
        logs.set_progress_hook(None)
    film = cfg.run_dir / "render" / f"plan-{size}.mp4"
    v = video(film)
    assert (v["width"], v["height"], v["codec_name"]) == (w, h, codec)
    assert v["codec_tag_string"] == ("hvc1" if fmt == "hevc" else "avc1")
    assert int(v["nb_frames"]) == 20 * 42  # no clip is a frame long or short, so cuts stay on the beat to the end
    assert rep["rendered_s"] == pytest.approx(28, abs=0.05)
    assert 3e6 < float(v["bit_rate"]) < 18e6
    assert [d for d, _ in seen] == sorted(d for d, _ in seen) and seen[0][0] == 0 and seen[-1][0] == seen[-1][1]
    assert not (cfg.run_dir / "render" / f"plan-{size}").exists()  # the working files are gone


@pytest.mark.slow
def test_a_stopped_export_leaves_the_last_film_alone(ingested, media, monkeypatch):
    cfg, takes = ingested
    plan = cfg.run_dir / "plan-stop.json"
    from spike.shots import run_shots
    if not (cfg.run_dir / "shots.jsonl").exists():
        run_shots(cfg, detector="ffmpeg")
    s = json.loads((cfg.run_dir / "shots.jsonl").read_text(encoding="utf-8").splitlines()[0])
    plan.write_text(json.dumps({"chapters": [{"slots": [{"shot": s["id"], "take": s["take"], "take_in": s["start"], "take_out": s["end"]}]}]}), encoding="utf-8")
    film = cfg.run_dir / "render" / "plan-stop.mp4"
    film.parent.mkdir(exist_ok=True)
    film.write_bytes(b"the last export")

    def stop(stage, done, total):
        if stage == "mix":
            raise logs.Stopped()
    logs.set_progress_hook(stop)
    try:
        with pytest.raises(logs.Stopped):
            run_render(cfg, plan, media["root"] / "music.wav")
    finally:
        logs.set_progress_hook(None)
    assert film.read_bytes() == b"the last export"


def test_automatic_bit_rates_grow_with_the_size():
    from engine.export import AUTO_MBPS, size_bytes
    from engine.framing import SHORT
    for rates in AUTO_MBPS.values():
        assert list(rates) == list(SHORT) and list(rates.values()) == sorted(rates.values())
    assert size_bytes(16, 600) == pytest.approx(1.22e9, rel=0.01)


def test_a_file_being_written_is_never_seen_half_done(tmp_path):
    import threading

    from spike.files import read_text, write_text
    path, text, stop = tmp_path / "plan.json", json.dumps(list(range(50_000))), threading.Event()
    write_text(path, text)

    def write():
        while not stop.is_set():
            write_text(path, text)
    t = threading.Thread(target=write)
    t.start()
    try:
        for _ in range(200):
            assert len(json.loads(read_text(path))) == 50_000
    finally:
        stop.set()
        t.join()
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["plan.json"]
