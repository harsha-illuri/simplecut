"""What a person does to one clip: framing, speed, steadying and words. The export has to show what the player shows."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from engine import framing, steady, titles
from engine.edit import apply, apply_many
from engine.library import LibraryError
from spike import ff
from spike.config import Config
from spike.ingest import Take, TakePart
from spike.render import Clip, fit_to_beats, render_clip
from spike.system import WINDOWS

OWN = Path(__file__).resolve().parent.parent / "desktop/vendor/ffmpeg" / ("ffmpeg.exe" if WINDOWS else "ffmpeg")  # the app's; others may lack vid.stab
X264 = ["-c:v", "libx264", "-crf", "8"]


@pytest.fixture
def cut(tmp_path):
    from test_edit import workspace
    return workspace(tmp_path)


def slots(plan):
    return [s for c in plan["chapters"] for s in c["slots"]]


def take(path: Path, seconds: float) -> Take:
    return Take(id="T", camera="A", created=None, duration=seconds, parts=[TakePart(path.name, 0, seconds)], gps=None,
                orientation="landscape", hdr=None, key="T", proxy=path.name)


def render(tmp_path, path: Path, clip: Clip, seconds=4.0, w=640, h=360) -> np.ndarray:
    out = tmp_path / "out.mov"
    render_clip(take(path, seconds), None, tmp_path, clip, out, w, h, X264, Config())
    n = sum(1 for _ in ff.packet_times(out))
    assert n == round(clip.length * 30)
    return ff.read_frames(out, width=w, height=h, fps=30, start=0, duration=clip.length + 1)


def clip(a=0.0, b=2.0, **kw) -> Clip:
    return Clip("S", "T", a, b, 0, 4, **kw)


def source(tmp_path, graph: str, name="in.mp4") -> Path:
    out = tmp_path / name
    ff.ffmpeg("-f", "lavfi", "-i", graph, "-f", "lavfi", "-i", "sine=f=440:r=48000", "-t", "4", *X264, "-pix_fmt", "yuv420p",
              "-c:a", "aac", out)
    return out


# --- framing ----------------------------------------------------------------------------

def test_framing_keeps_to_the_picture():
    assert framing.clean({"zoom": 100, "x": 40}) == {}
    assert framing.clean({"zoom": 900, "turn": -3.04}) == {"zoom": 400, "turn": -3.0}
    for bad in ({"zoom": "big"}, {"tilt": 1}):
        with pytest.raises(ValueError):
            framing.clean(bad)
    for pw, ph in ((1280, 720), (405, 720), (960, 720)):
        for f in ({"zoom": 150, "x": 100, "y": -100}, {"turn": 12}, {"turn": -5, "zoom": 320, "x": -100}):
            w = framing.window(f, pw, ph, 1280, 720)
            c, s = np.cos(w.turn), np.sin(w.turn)
            for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):  # no corner looks outside the picture
                x, y = u * w.w / 2, v * w.h / 2
                assert abs(x * c + y * s + w.x) <= pw / 2 + 1e-6 and abs(-x * s + y * c + w.y) <= ph / 2 + 1e-6
            assert w.width <= 1280 and w.height <= 720 and w.w / w.h == pytest.approx(w.width / w.height)


def test_the_export_zooms_moves_and_turns(tmp_path):
    # a white square right of the middle, on grey
    path = source(tmp_path, "color=gray:s=640x360:r=30,drawbox=x=460:y=170:w=20:h=20:color=white:t=fill")

    def middle(**frame):
        f = framing.clean(frame)
        got = render(tmp_path, path, clip(0, 1, frame=(lambda dw, dh, *at: framing.filters(f, dw, dh, *at, W=640, H=360)) if f else None))
        y, x = np.nonzero(got[5].mean(-1) > 200)
        return x.mean(), y.mean()
    assert middle() == pytest.approx((469.5, 179.5), abs=1.5)
    assert middle(zoom=200) == pytest.approx((319.5 + 300, 179.5), abs=2.5)
    assert middle(zoom=200, x=100) == pytest.approx((319.5 - 20, 179.5), abs=2.5)
    x, y = middle(turn=10)  # clockwise: what's on the right goes down
    win = framing.window({"turn": 10}, 640, 360, 640, 360)
    out = 640 / win.w
    assert (x, y) == pytest.approx((319.5 + 150 * out * np.cos(win.turn), 179.5 + 150 * out * np.sin(win.turn)), abs=3)


# --- speed ------------------------------------------------------------------------------

def test_slow_motion_shows_a_fast_recordings_own_frames(tmp_path):
    # 120 pictures a second, each a few steps brighter than the last: ffmpeg's scaler may round one step away
    path = tmp_path / "fast.mp4"
    ff.ffmpeg("-f", "lavfi", "-i", "color=black:s=320x180:r=120,geq=lum='16+mod(3*N,200)':cb=128:cr=128", "-f", "lavfi", "-i",
              "sine=r=48000", "-t", "2", *X264, "-pix_fmt", "yuv420p", "-c:a", "aac", path)
    level = lambda got: got[:, 90, 160].mean(-1)  # noqa: E731
    slow = level(render(tmp_path, path, clip(0, 1, speed=0.25), 2))
    assert len(slow) == 120 and (np.diff(slow) > 0).mean() > 0.95  # every picture is a new one
    quick = level(render(tmp_path, path, clip(0, 1.5, speed=2), 2))
    assert len(quick) == 22 or len(quick) == 23


def test_speed_counts_in_the_films_length(cut):
    d, spec = cut
    was = apply(d, spec, {"op": "lock", "chapter": 0, "index": 0, "locked": True})["meta"]["runtime_s"]
    s = slots(json.loads((d / "plan.json").read_text(encoding="utf-8")))[0]
    footage = s["out"] - s["in"]
    p = apply(d, spec, {"op": "speed", "chapter": 0, "index": 0, "speed": 0.5})
    assert p["meta"]["runtime_s"] == pytest.approx(was + footage, abs=0.05)
    for bad in (0, 30, "fast", footage + 1):
        with pytest.raises(LibraryError):
            apply(d, spec, {"op": "speed", "chapter": 0, "index": 0, "speed": bad})
    p = apply(d, spec, {"op": "speed", "chapter": 0, "index": 0, "speed": 1})
    assert "speed" not in slots(p)[0]


def test_a_slowed_clip_still_ends_on_the_beat():
    beats = np.arange(0, 60, 0.5)
    clips = [Clip("a", "T", 2, 4.1, 0, 20, speed=0.5), Clip("b", "T2", 2, 6.2, 0, 20, speed=2), Clip("c", "T3", 1, 3.1, 0, 9)]
    fit_to_beats(clips, beats)
    t = 0
    for c in clips:
        t += c.length
        assert abs(t * 2 - round(t * 2)) < 0.01 and c.shot_start <= c.take_in < c.take_out <= c.shot_end + 1 / 30


# --- words --------------------------------------------------------------------------------

def test_titles_are_drawn_where_they_go():
    def box(**t):
        im = Image.open(io.BytesIO(titles.draw(t, 1280, 720)))
        assert im.size == (1280, 720) and im.mode == "RGBA"
        a = np.array(im)
        y, x = np.nonzero((a[..., 3] > 200) & (a[..., 0] > 200))
        return x.min(), x.max(), y.min(), y.max()
    x0, x1, y0, y1 = box(text="Summer by the sea", note="July 2026")
    assert abs((x0 + x1) / 2 - 640) < 12 and abs((y0 + y1) / 2 - 360) < 30
    x0, x1, y0, y1 = box(text="Lunch", place="corner")
    assert 50 < x0 < 80 and y1 < 680 and y0 > 580
    x0, x1, *_ = box(text="An unreasonably long title that somebody typed because nothing stopped them 1234")
    assert x0 >= 60 and x1 <= 1220
    assert titles.clean({"text": "  ", "note": ""}) == {} and titles.clean({"note": "only this"})["text"] == "only this"
    for bad in ({"text": "x" * 200}, {"text": "a", "place": "ceiling"}, {"text": "a", "seconds": 0.1}):
        with pytest.raises(ValueError):
            titles.clean(bad)


def test_a_chapters_name_reads_as_in_the_app():
    assert titles.chapter("Day 2026-03-02") == "March 2" and titles.chapter("2026-03-02 (2026-03-02)") == "March 2"
    assert titles.chapter("The long lunch") == "The long lunch"


def test_words_fade_over_the_clip(tmp_path):
    path = source(tmp_path, "color=gray:s=640x360:r=30")
    png = titles.picture({"text": "Hello"}, 640, 360, tmp_path / "words")
    got = render(tmp_path, path, clip(0, 3, title=(str(png), 2.0, [])))
    bright = [(f.mean(-1) > 200).sum() for f in got]
    assert bright[0] == 0 and bright[30] > 300 and bright[70] == 0 and 0 < got[5].max() <= got[30].max()


def test_a_themed_titles_lines_rise_one_after_another(tmp_path):
    from engine import openings
    title = {"text": "Hello", "note": "from the sea", "theme": next(iter(openings.themes()))}
    path, cuts = source(tmp_path, "color=gray:s=640x360:r=30"), titles.cuts(title, 640, 360)
    png = titles.picture(title, 640, 360, tmp_path / "words")
    got = [f.mean(-1) > 145 for f in render(tmp_path, path, clip(0, 3, title=(str(png), 2.5, cuts)))]
    first, second = (lambda f: f[:cuts[1]].sum()), (lambda f: f[cuts[1]:].sum())
    assert first(got[0]) == 0 and first(got[45]) > 300 and second(got[45]) > 50 and not got[80].any()
    settled = next(i for i, f in enumerate(got) if first(f) > 300)
    assert second(got[settled]) < second(got[45])  # the second line comes later
    top = lambda f: np.where(f[:cuts[1]].any(1))[0][0]
    assert top(got[6]) > top(got[45]) + 3  # from below


def test_a_chapters_name_stays_at_its_start(cut):
    d, spec = cut
    p = apply(d, spec, {"op": "titles", "on": True})
    assert [("title" in s) for s in slots(p)] == [True, True, False]
    name = slots(p)[1]["title"]["text"]
    p = apply(d, spec, {"op": "remove", "chapter": 1, "index": 0})
    assert slots(p)[1]["title"]["text"] == name
    p = apply(d, spec, {"op": "title", "chapter": 0, "index": 0, "text": "Our trip"})
    p = apply(d, spec, {"op": "titles", "on": False})
    assert [s.get("title", {}).get("text") for s in slots(p)] == ["Our trip", None]


# --- steadying ----------------------------------------------------------------------------

@pytest.fixture
def stab(monkeypatch):
    if not OWN.exists():
        if not ff.has_filter("vidstabdetect"):
            pytest.skip("no ffmpeg with vid.stab here (desktop/scripts/ffmpeg.sh builds one)")
        yield
        return
    monkeypatch.setattr(ff, "FFMPEG", str(OWN))
    ff.has_filter.cache_clear()
    yield
    ff.has_filter.cache_clear()


def shake(frames: np.ndarray) -> float:
    """How far the picture jumps from one frame to the next, in pixels."""
    import cv2
    grey = [cv2.cvtColor(f, cv2.COLOR_RGB2GRAY).astype(np.float32) for f in frames]
    return float(np.mean([np.hypot(*cv2.phaseCorrelate(a, b)[0]) for a, b in zip(grey, grey[1:])]))


def shaky(tmp_path) -> Path:
    still = tmp_path / "still.png"
    rng = np.random.default_rng(4)
    import cv2
    big = cv2.resize(rng.integers(0, 255, (45, 80, 3), np.uint8), (800, 450), interpolation=cv2.INTER_CUBIC)
    cv2.imwrite(str(still), big)
    out = tmp_path / "shaky.mp4"
    ff.ffmpeg("-loop", "1", "-framerate", "30", "-i", still, "-f", "lavfi", "-i", "sine=r=48000", "-t", "4", "-vf",
              "crop=640:360:80+8*sin(n*2.1)+5*sin(n*0.9):45+7*cos(n*1.7)", *X264, "-pix_fmt", "yuv420p", "-c:a", "aac", out)
    return out


def test_steadying_takes_the_shake_out_and_keeps_the_clips_place(tmp_path, stab):
    path = shaky(tmp_path)
    plain = render(tmp_path, path, clip(1, 3))
    held = render(tmp_path, path, clip(1, 3, steady=(1, 3)))
    assert shake(held) < shake(plain) * 0.35
    assert shake(render(tmp_path, path, clip(1, 2, speed=0.5, steady=(1, 2)))) < shake(plain) * 0.35


def test_the_preview_gets_a_steadied_copy(cut, tmp_path, stab):
    d, spec = cut
    takes = json.loads((d / "takes.json").read_text(encoding="utf-8"))
    p = apply(d, spec, {"op": "lock", "chapter": 0, "index": 0, "locked": True})
    t = next(t for t in takes if t["id"] == slots(p)[0]["take"])
    proxy = d / t["proxy"]
    proxy.parent.mkdir(parents=True, exist_ok=True)
    proxy.unlink(missing_ok=True)
    ff.ffmpeg("-stream_loop", "20", "-i", shaky(tmp_path), "-t", str(t["duration"]), *X264, "-c:a", "aac", proxy)
    p = apply(d, spec, {"op": "steady", "chapter": 0, "index": 0, "on": True})
    [got, *rest] = steady.previews(d, slots(p))
    assert Path(got["path"]).exists() and got["from"] <= slots(p)[0]["take_in"] and rest == [None] * len(rest)
    p = apply(d, spec, {"op": "steady", "chapter": 0, "index": 0, "on": False})
    assert "steady" not in slots(p)[0] and not Path(got["path"]).exists()
    p = apply(d, spec, {"op": "undo"})
    assert Path(got["path"]).exists()


def test_steadying_says_when_it_cant(cut, monkeypatch):
    d, spec = cut
    monkeypatch.setattr(steady, "possible", lambda: False)
    with pytest.raises(LibraryError):
        apply(d, spec, {"op": "steady", "chapter": 0, "index": 0, "on": True})


def test_another_shot_starts_afresh_but_keeps_the_words(cut):
    d, spec = cut
    p, skipped = apply_many(d, spec, [{"op": "speed", "chapter": 0, "index": 0, "speed": 0.5},
                                      {"op": "frame", "chapter": 0, "index": 0, "zoom": 150, "x": 20},
                                      {"op": "title", "chapter": 0, "index": 0, "text": "Hi"}])
    s = slots(p)[0]
    assert not skipped and (s["speed"], s["frame"], s["title"]["text"]) == (0.5, {"zoom": 150, "x": 20}, "Hi")
    s = slots(apply(d, spec, {"op": "swap", "chapter": 0, "index": 0, "alternate": 0}))[0]
    assert "speed" not in s and "frame" not in s and s["title"]["text"] == "Hi"


def test_the_change_box_knows_all_of_it():
    from engine.change import OP_SCHEMA, SYSTEM_PROMPT
    for op in ("speed", "frame", "steady", "title", "titles"):
        assert op in OP_SCHEMA["properties"]["op"]["enum"] and f"- {op} {{" in SYSTEM_PROMPT
