"""LUTs and color: what the person chose is what the AI sees, what plays, and what's exported."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from engine import color
from engine.edit import apply, apply_many, undo
from engine.library import Library, LibraryError
from spike import ff
from spike.config import Config
from spike.system import WINDOWS
from spike.ingest import MediaFile, assign_luts, ingest, lut_filter

RAMP = np.linspace(0, 1, color.SIZE)


def greys(values: dict) -> np.ndarray:
    t = color.table(values)
    i = np.arange(color.SIZE)
    return t[i, i, i]


def swap_lut(path: Path) -> Path:
    """A LUT nobody can miss: red and blue change places."""
    n = 5
    rows = [f"{b / (n - 1)} {g / (n - 1)} {r / (n - 1)}" for b in range(n) for g in range(n) for r in range(n)]
    path.write_text(f"LUT_3D_SIZE {n}\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def test_nothing_chosen_changes_nothing():
    assert np.allclose(greys({}), RAMP[:, None], atol=1e-6)
    t = color.table({"exposure": 0})
    assert t.shape == (33, 33, 33, 3) and np.allclose(t[0, 0, 32], [1, 0, 0]) and np.allclose(t[32, 0, 0], [0, 0, 1])


@pytest.mark.parametrize("name", [k for k in color.LIGHT])
@pytest.mark.parametrize("much", [-100, -40, 40, 100])
def test_light_sliders_go_the_way_they_say_and_never_turn_tones_round(name, much):
    y = greys({name: much})[:, 1]
    assert (np.diff(y) >= -1e-4).all() and y.min() >= 0 and y.max() <= 1  # brighter stays brighter
    if name != "contrast":
        assert np.sign(y.mean() - RAMP.mean()) == np.sign(much)
    where = {"shadows": 8, "blacks": 5, "highlights": 24, "whites": 30, "exposure": 16}.get(name)
    if where:
        assert abs(y[where] - RAMP[where]) > 0.012 * abs(much) / 40


def test_brighter_keeps_white_white_and_warm_is_warm():
    assert np.allclose(greys({"exposure": 60})[-1], 1, atol=1e-3)
    r, _, b = greys({"temperature": 40})[16]
    assert r > RAMP[16] > b
    bw = color.table({"look": "bw"})
    assert np.allclose(bw.max(-1), bw.min(-1), atol=1e-5)
    for look in color.LOOKS:
        assert not np.allclose(color.table({"look": look}), color.table({}), atol=0.01), look


def test_only_known_settings():
    assert color.clean({"exposure": 250, "hue": 0.2, "look": None}) == {"exposure": 100}
    for bad in ({"glow": 1}, {"look": "sepia"}, {"exposure": "lots"}, {"exposure": float("nan")}):
        with pytest.raises(ValueError):
            color.clean(bad)


def test_auto_is_gentle():
    rng = np.random.default_rng(1)
    scene = rng.uniform(0.02, 0.98, (4, 54, 96, 1)) * np.ones(3) * 255
    fine = color.suggest(scene.astype(np.uint8))
    assert abs(fine.get("exposure", 0)) < 12 and "temperature" not in fine
    dark = color.suggest((scene * 0.45).astype(np.uint8))
    assert 5 < dark["exposure"] <= 30
    blue = color.suggest((scene * [0.8, 0.95, 1]).astype(np.uint8))
    assert 0 < blue["temperature"] <= 25
    assert color.suggest((scene * [1, 0.93, 0.8]).astype(np.uint8)).get("temperature", 0) >= -8  # a sunset stays warm
    night = color.suggest((scene * 0.12).astype(np.uint8))
    assert night.get("exposure", 0) <= 10 and "whites" not in night
    assert color.suggest(np.zeros((3, 54, 96, 3), np.uint8)) == {}


@pytest.mark.parametrize("folder", ["plain", f"It's here, [really]; 50% off{'' if WINDOWS else ':'} ok"])
def test_ffmpeg_gives_the_colors_of_the_table(tmp_path, folder):
    (tmp_path / folder).mkdir()
    values = {"exposure": 30, "temperature": 20, "contrast": 25, "saturation": 30}
    cube, t = color.cube(values, tmp_path / folder), color.table(values)
    points = [(8, 16, 24), (28, 20, 4), (16, 16, 16)]
    frame = np.zeros((1, 16, 48, 3), np.uint8)
    for i, p in enumerate(points):
        frame[0, :, i * 16:(i + 1) * 16] = np.round(np.array(p) / 32 * 255)
    raw = tmp_path / "in.rgb"
    raw.write_bytes(frame.tobytes())
    out = np.frombuffer(ff.ffmpeg("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "48x16", "-i", raw, "-vf", lut_filter(cube),
                                  "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:"), np.uint8).reshape(16, 48, 3)
    for i, (r, g, b) in enumerate(points):
        assert np.abs(out[8, i * 16 + 8] / 255 - t[b, g, r]).max() < 0.012


def media(path, camera="A", **kw) -> MediaFile:
    base = dict(size=1, mtime_ns=1, created=None, gps=None, duration=5, width=1920, height=1080, rotation=0, codec="h264",
                pix_fmt="yuv420p", bit_depth=8, hdr=None, fps=30, vfr=False, has_audio=True)
    return MediaFile(path=path, camera=camera, **{**base, **kw})


def test_a_cameras_lut_goes_on_its_log_videos_and_a_single_choice_wins():
    fs = [media("a1", gamma="s-log3"), media("a2", gamma="rec709"), media("b1", "B"), media("b2", "B", hdr="hlg"),
          media("b3", "B"), media("c1", "C", profile_hint="D-Log")]
    assign_luts(fs, {"cameras": {"A": "/l/a.cube", "B": "/l/b.cube", "C": None}, "files": {"b3": "", "a2": "/l/x.cube"}})
    assert [f.lut for f in fs] == ["/l/a.cube", "/l/x.cube", "/l/b.cube", "", "", ""]
    assert fs[-1].is_log and not fs[1].is_log


def test_the_lut_library(tmp_path):
    lib = Library(tmp_path / "library", Config())
    [got] = lib.luts.add([str(swap_lut(tmp_path / "Swap.cube"))])
    assert lib.luts.add([str(tmp_path / "Swap.cube")])[0]["id"] == got["id"]  # the same file once
    assert [x["name"] for x in lib.luts.list()] == ["Swap"]
    (tmp_path / "bad.cube").write_text("hello", encoding="utf-8")
    for name in ("bad.cube", "notes.txt", "gone.cube"):
        with pytest.raises(LibraryError):
            lib.luts.add([str(tmp_path / name)])
    e = lib.create_event("Trip")
    lib.luts.choose(e["id"], cameras={"A": got["id"]})
    with pytest.raises(LibraryError):
        lib.luts.remove(got["id"])
    lib.luts.choose(e["id"], cameras={"A": None})
    lib.luts.remove(got["id"])
    assert lib.luts.list() == []
    with pytest.raises(KeyError):
        lib.luts.choose(e["id"], cameras={"A": got["id"]})


@pytest.mark.slow
def test_a_lut_reaches_the_preview_and_the_export_and_redoes_only_its_videos(media, tmp_path):
    from engine.export import originals
    from spike.render import Clip, render_clip
    lib = Library(tmp_path / "library", Config(proxy_encoder="libx264"))
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(media["trip"])])
    cams = lib.luts.cameras(e["id"])["cameras"]
    assert len(cams) >= 2 and all(c["lut"] is None for c in cams)
    assert {c["camera"] for c in lib.luts.cameras_of([str(p) for p in media["trip"].rglob("*.*4")])} <= {c["camera"] for c in cams}
    cfg = lib.event_config(e["id"])
    before = {t.id: t for t in ingest(cfg, cfg.footage_dir)}
    [lut] = lib.luts.add([str(swap_lut(tmp_path / "Swap.cube"))])
    cam = next(t.camera for t in before.values() if not t.hdr)
    assert lib.luts.choose(e["id"], cameras={cam: lut["id"]})["stale"] >= 1
    cfg = lib.event_config(e["id"])
    now = {t.id: t for t in ingest(cfg, cfg.footage_dir)}
    assert now.keys() == before.keys() and lib.luts.cameras(e["id"])["stale"] == 0
    changed = sorted(i for i in now if now[i].key != before[i].key)
    assert changed and all(now[i].camera == cam for i in changed) and len(changed) < len(now)

    def picture(path, at=1.0):
        return ff.read_frames(path, width=64, height=36, start=at, duration=0.1)[0].astype(float)
    t = max((now[i] for i in changed if now[i].orientation == "landscape"), key=lambda t: t.duration)
    was, new = picture(cfg.run_dir / before[t.id].proxy), picture(cfg.run_dir / t.proxy)
    assert np.abs(was[..., ::-1] - new).mean() < 6 and np.abs(was - new).mean() > 10  # red and blue changed places

    orig = originals(lib, _as_project(cfg.run_dir, e["id"], tmp_path))[t.id]
    cube = color.cube({"exposure": 40, "saturation": -100}, lib.color_tables)
    films = []
    for name, source, tint in (("plain", orig, None), ("preview", None, str(cube)), ("export", orig, str(cube))):
        out = tmp_path / f"{name}.mov"
        render_clip(t, source, cfg.run_dir, replace(Clip(t.id, t.id, 1.0, 2.0, 0, t.duration), color=tint), out, 640, 360,
                    ["-c:v", "libx264", "-crf", "10"], cfg)
        films.append(picture(out, 0.2))
    plain, preview, export = films
    assert np.abs(plain - new).mean() < 8  # the export has the LUT too
    assert np.abs(preview - export).mean() < 5 and np.ptp(export, axis=-1).mean() < 4 < np.abs(plain - export).mean()


def _as_project(run_dir: Path, event: str, tmp_path: Path) -> Path:
    d = tmp_path / "project"
    d.mkdir()
    takes = json.loads((run_dir / "takes.json").read_text(encoding="utf-8"))
    (d / "takes.json").write_text(json.dumps([{**t, "event": event} for t in takes]), encoding="utf-8")
    return d


# --- editing ------------------------------------------------------------------------------

@pytest.fixture
def cut(tmp_path, monkeypatch):
    from test_edit import workspace
    monkeypatch.setattr(color, "measure", lambda proxy, a, b: {"exposure": int(proxy.stem[1:]) * 10})
    return workspace(tmp_path)


def slots(plan):
    return [s for c in plan["chapters"] for s in c["slots"]]


def test_sliders_reset_and_undo(cut):
    d, spec = cut
    p = apply(d, spec, {"op": "color", "chapter": 1, "index": 0, "values": {"exposure": 20, "look": "film"}})
    p = apply(d, spec, {"op": "color", "chapter": 1, "index": 0, "values": {"exposure": 0, "shadows": 30}})
    assert color.of(slots(p)[1]) == {"shadows": 30, "look": "film"} and "color" not in slots(p)[0]
    p = apply(d, spec, {"op": "color", "chapter": 1, "index": 0, "reset": True})
    assert color.of(slots(p)[1]) == {}
    assert color.of(slots(undo(d))[1]) == {"shadows": 30, "look": "film"}
    with pytest.raises(LibraryError):
        apply(d, spec, {"op": "color", "chapter": 1, "index": 0, "values": {"glow": 1}})


def test_auto_for_every_clip_leaves_hand_set_ones_and_follows_the_shot(cut):
    d, spec = cut
    p = apply(d, spec, {"op": "auto_color", "on": True})
    assert [color.of(s)["exposure"] for s in slots(p)] == [10, 20, 30]
    p = apply(d, spec, {"op": "color", "chapter": 0, "index": 0, "values": {"tint": 5}})
    assert slots(p)[0]["color"] == {"exposure": 10, "tint": 5, "auto": False}
    p = apply(d, spec, {"op": "swap", "chapter": 0, "index": 0, "alternate": 0})  # another shot starts with Auto again
    assert slots(p)[0]["color"]["auto"] and color.of(slots(p)[0]) == {"exposure": 10}
    p = apply(d, spec, {"op": "auto_color", "chapter": 1, "index": 0, "on": False})
    assert color.of(slots(p)[1]) == {} and color.of(slots(p)[2])
    p = apply(d, spec, {"op": "trim", "chapter": 1, "index": 0, "in": 0, "out": 5})
    assert color.of(slots(p)[1]) == {}  # off stays off


def test_asking_in_words_and_copying(cut):
    d, spec = cut
    p, skipped = apply_many(d, spec, [{"op": "adjust", "temperature": 20}, {"op": "adjust", "chapter": 1, "exposure": 15, "temperature": 10},
                                      {"op": "adjust", "chapter": 1, "index": 1, "look": "bw"}, {"op": "adjust", "chapter": 0}])
    assert [color.of(s) for s in slots(p)] == [{"temperature": 20}, {"exposure": 15, "temperature": 30},
                                               {"exposure": 15, "temperature": 30, "look": "bw"}]
    assert len(skipped) == 1
    p = apply(d, spec, {"op": "copy_color", "chapter": 1, "index": 1, "to": "film"})
    assert len({json.dumps(color.of(s), sort_keys=True) for s in slots(p)}) == 1


def test_a_whole_recording_and_the_clips_it_gives_later(cut):
    d, spec = cut
    p = apply(d, spec, {"op": "recording", "takes": ["T001", "T003"], "color": {"exposure": 20}, "frame": {"zoom": 150}})
    assert [color.of(s) for s in slots(p)] == [{"exposure": 20}, {}, {"exposure": 20}]
    assert [s.get("frame") for s in slots(p)] == [{"zoom": 150}, None, {"zoom": 150}]
    # one clip goes its own way, and stays there when something else about the recording changes
    apply(d, spec, {"op": "frame", "chapter": 0, "index": 0, "values": {}})
    p = apply(d, spec, {"op": "recording", "takes": ["T001"], "color": {"look": "film"}})
    assert "frame" not in slots(p)[0] and color.of(slots(p)[0]) == {"look": "film"}
    # another clip from the same recording starts with what the recording has, and one from elsewhere doesn't
    p = apply(d, spec, {"op": "swap", "chapter": 0, "index": 0, "alternate": 0})
    assert color.of(slots(p)[0]) == {"look": "film"} and slots(p)[0]["frame"] == {"zoom": 150}
    p = apply(d, spec, {"op": "replace", "chapter": 0, "index": 0, "shot": "T002.02"})
    assert "color" not in slots(p)[0] and "frame" not in slots(p)[0]
    for bad in ({"takes": ["T009"], "color": {}}, {"takes": [], "color": {}}, {"takes": ["T001"], "color": {"glow": 1}}):
        with pytest.raises(LibraryError):
            apply(d, spec, {"op": "recording", **bad})


def test_a_recording_as_filmed_auto_and_put_back(cut):
    d, spec = cut
    before = apply(d, spec, {"op": "color", "chapter": 1, "index": 0, "values": {"tint": 9}})
    p = apply(d, spec, {"op": "recording", "takes": ["T002"], "auto": True})
    assert p["recordings"] == {"T002": {"color": {"exposure": 20, "auto": True}}}
    assert slots(p)[1]["color"] == {"exposure": 20, "auto": False}
    p = apply(d, spec, {"op": "lock", "chapter": 0, "index": 0, "locked": True})  # something else, that stays
    was = slots(before)[1]
    p = apply(d, spec, {"op": "put_back", "recordings": {"T002": None},
                        "clips": [{"shot": was["shot"], "in": was["in"], "color": was["color"]}]})
    assert p["recordings"] == {} and color.of(slots(p)[1]) == {"tint": 9} and slots(p)[0]["locked"]
    p = apply(d, spec, {"op": "recording", "takes": ["T002"], "color": {}})
    assert p["recordings"] == {} and color.of(slots(p)[1]) == {}


def test_a_new_cut_keeps_what_recordings_were_given(cut):
    from engine.edit import place_in_new_cut
    d, spec = cut
    fresh = (d / "plan.json").read_text(encoding="utf-8")
    old = apply(d, spec, {"op": "copy_color", "chapter": 1, "index": 1, "to": "recording"})
    assert old["recordings"] == {}
    apply(d, spec, {"op": "color", "chapter": 1, "index": 1, "values": {"hue": 7}})
    old = apply(d, spec, {"op": "copy_color", "chapter": 1, "index": 1, "to": "recording"})
    (d / "plan.json").write_text(fresh, encoding="utf-8")
    place_in_new_cut(d, spec, [], auto_color=True, recordings=old["recordings"])
    p = json.loads((d / "plan.json").read_text(encoding="utf-8"))
    assert [color.of(s) for s in slots(p)] == [{"exposure": 10}, {"exposure": 20}, {"hue": 7}]


def test_the_change_box_knows_about_color():
    from engine.change import OP_SCHEMA, SYSTEM_PROMPT
    ops = OP_SCHEMA["properties"]["op"]["enum"]
    assert "adjust" in ops and "auto_color" in ops and not {"copy_color", "recording", "put_back"} & set(ops)
    assert all(k in SYSTEM_PROMPT for k in (*color.SLIDERS, *color.LOOKS))
