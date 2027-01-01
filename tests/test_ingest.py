from __future__ import annotations

import json

import numpy as np
import pytest

from spike import ff
from spike import ingest as ingest_mod
from spike.ingest import (
    MediaFile,
    camera_name,
    group_takes,
    is_continuation,
    load_takes,
    make_proxy,
    parse_iso6709,
)

pytestmark = pytest.mark.slow


def _media(cfg):
    return {m["path"]: m for m in map(json.loads, (cfg.run_dir / "media.jsonl").read_text(encoding="utf-8").splitlines())}


def test_probe_matches_manifest(media, ingested):
    cfg, _ = ingested
    got = _media(cfg)
    assert set(got) == {f["path"] for f in media["files"]}
    for f in media["files"]:
        m = got[f["path"]]
        assert m["rotation"] == f["rotation"] % 360, f["path"]
        assert (m["hdr"] is not None) == f["hdr"], f["path"]
        assert m["vfr"] == f["vfr"], f["path"]
        assert (m["gps"] is not None) == f["gps"], f["path"]
        assert m["duration"] == pytest.approx(f["duration"], abs=0.1)
        assert m["created"].startswith(f["created"][:19])
    assert got["phone/IMG_0001.MOV"]["bit_depth"] == 10
    assert got["phone/IMG_0001.MOV"]["gps"] == pytest.approx([19.8968, -155.5828])
    assert {m["camera"] for m in got.values()} == {"Apple iPhone 17 Pro", "DJI Osmo Pocket 3", "GoPro HERO13 Black"}


def test_split_recordings_merge_into_takes(media, ingested):
    cfg, takes = ingested
    expected = {}
    for f in media["files"]:
        expected.setdefault(f["take"] or f["path"], []).append(f["path"])
    got = sorted(sorted(p.path for p in t.parts) for t in takes)
    assert got == sorted(sorted(v) for v in expected.values())
    split = next(t for t in takes if len(t.parts) == 2 and t.camera.startswith("GoPro"))
    assert split.duration == pytest.approx(14, abs=0.1)
    assert split.source_at(9.5) == ("action/GX020042.MP4", pytest.approx(1.5))
    assert [t.id for t in load_takes(cfg.run_dir)] == [t.id for t in takes]


def test_proxies_are_cfr_720p_with_rotation_baked(media, ingested):
    cfg, takes = ingested
    for t in takes:
        info = ff.probe(cfg.run_dir / t.proxy)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert min(v["width"], v["height"]) == 720
        assert v["avg_frame_rate"] == v["r_frame_rate"] == "30/1"
        assert not any("rotation" in sd for sd in v.get("side_data_list", []))
        assert any(s["codec_type"] == "audio" for s in info["streams"])
        assert float(info["format"]["duration"]) == pytest.approx(t.duration, abs=0.1)
        assert t.orientation == ("portrait" if v["height"] > v["width"] else "landscape")


def test_upside_down_camera_is_flipped(media, ingested):
    cfg, takes = ingested
    take = next(t for t in takes if t.camera.startswith("GoPro"))
    # Read the source without autorotation, then flip it by hand.
    raw_unrot = np.frombuffer(ff.ffmpeg("-noautorotate", "-ss", "1.0", "-i", media["trip"] / "action" / "GX010042.MP4",
                                        "-frames:v", "1", "-vf", "scale=64:36", "-f", "rawvideo", "-pix_fmt", "gray",
                                        "pipe:"), np.uint8).reshape(36, 64).astype(int)
    proxy = ff.read_frames(cfg.run_dir / take.proxy, width=64, height=36, start=1.0, duration=0.04,
                           gray=True)[0].astype(int)
    assert np.abs(proxy - raw_unrot[::-1, ::-1]).mean() < np.abs(proxy - raw_unrot).mean() / 2


def _has_card() -> bool:
    try:
        ff.ffmpeg("-init_hw_device", "cuda", "-f", "lavfi", "-i", "color=s=640x360:d=0.1", "-c:v", "h264_nvenc", "-f", "null", "-")
        return True
    except ff.FFmpegError:
        return False


@pytest.mark.parametrize("lut", [False, True])
def test_the_graphics_card_makes_the_same_previews(media, ingested, tmp_path, lut):
    """Every camera's: turned, upside down, 10-bit, HDR and split recordings."""
    if not _has_card():
        pytest.skip("no NVIDIA card")
    cfg, takes = ingested
    cube = tmp_path / "warm.cube"
    cube.write_text("LUT_3D_SIZE 2\n" + "\n".join(f"{r} {g * 0.8} {b * 0.5}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n")
    files = {p: MediaFile(**{**m, "lut": str(cube) if lut else ""}) for p, m in _media(cfg).items()}
    for i, t in enumerate(takes):
        both = []
        for card in (True, False):
            out = tmp_path / f"{i}-{card}.mp4"
            make_proxy(t, files, media["trip"], out, cfg, card=card)
            v = next(s for s in ff.probe(out)["streams"] if s["codec_type"] == "video")
            assert not any("rotation" in sd for sd in v.get("side_data_list", []))
            both.append((v["width"], v["height"], v.get("color_range"), v["avg_frame_rate"], v["pix_fmt"],
                         ff.read_frames(out, width=64, height=64, fps=2).astype(int)))
        assert both[0][:5] == both[1][:5], t.camera
        assert both[0][5].shape == both[1][5].shape and np.abs(both[0][5] - both[1][5]).mean() < 3, t.camera


def test_the_processor_makes_what_the_card_cannot(monkeypatch, capsys):
    from types import SimpleNamespace

    from spike.config import Config
    from types import SimpleNamespace
    asked, fails = [], {}

    def make(take, *_, card=False):
        asked.append((take.id, card))
        if card and take.id in fails:
            raise fails[take.id]

    monkeypatch.setattr(ingest_mod, "make_proxy", make)
    monkeypatch.setattr(ingest_mod, "MAC", False)
    monkeypatch.setattr(ingest_mod, "nvidia_free", lambda: 16 * 10**9)
    card = ingest_mod.Card(Config(proxy_encoder="h264_nvenc"))
    fails |= {"odd": ff.FFmpegError("no"), "stuck": ff.FFmpegStuck("slow")}
    for t in ("a", "odd", "b", "stuck", "c"):
        card.make(SimpleNamespace(id=t), {}, None, None, None, 30)
    assert asked == [("a", True), ("odd", True), ("odd", False), ("b", True), ("stuck", True), ("stuck", False), ("c", False)]
    asked.clear()
    monkeypatch.setattr(ingest_mod, "nvidia_free", lambda: 2 * 10**9)  # an AI has the rest: room for one
    card = ingest_mod.Card(Config(proxy_encoder="h264_nvenc"))
    for t in ("a", "b"):
        card.make(SimpleNamespace(id=t), {}, None, None, None, 30)
    assert asked == [("a", True), ("b", False)]
    assert not ingest_mod.Card(Config(proxy_encoder="libx264")).on
    monkeypatch.setattr(ingest_mod, "MAC", True)
    assert not ingest_mod.Card(Config(proxy_encoder="h264_nvenc")).on


def test_without_a_working_card_the_processor_makes_previews(monkeypatch):
    from types import SimpleNamespace

    from spike.config import Config
    asked = []

    def make(take, files, root, out, cfg, fps, card=False):
        asked.append(cfg.proxy_encoder)
        if cfg.proxy_encoder != "libx264" or take.id == "broken":
            raise ff.FFmpegError("no")

    monkeypatch.setattr(ingest_mod, "make_proxy", make)
    monkeypatch.setattr(ingest_mod, "nvidia_free", lambda: 0)
    card = ingest_mod.Card(Config(proxy_encoder="h264_nvenc"))
    card.make(SimpleNamespace(id="a"), {}, None, None, Config(proxy_encoder="h264_nvenc"), 30)
    assert asked == ["h264_nvenc", "libx264"]
    with pytest.raises(ff.FFmpegError):
        card.make(SimpleNamespace(id="broken"), {}, None, None, Config(proxy_encoder="h264_nvenc"), 30)


def test_a_stuck_ffmpeg_is_stopped():
    with pytest.raises(ff.FFmpegStuck):
        ff.ffmpeg("-re", "-f", "lavfi", "-i", "color=s=64x64:d=30", "-f", "null", "-", timeout=1)


def test_stopping_begins_no_other_preview(media, cfg, monkeypatch):
    from spike import logs
    begun, stopped = [], []

    def make(take, *_, **__):
        begun.append(take.id)
        stopped.append(True)  # someone presses Pause while the first one is made

    def hook(stage, done, total):
        if stopped:
            raise logs.Stopped()

    monkeypatch.setattr(ingest_mod, "make_proxy", make)
    logs.set_progress_hook(hook)
    try:
        with pytest.raises(logs.Stopped):
            ingest_mod.ingest(cfg, media["trip"])
    finally:
        logs.set_progress_hook(None)
    assert len(begun) == 1


def test_proxy_cache_is_reused(media, ingested, capsys):
    from spike import logs
    from spike.ingest import ingest

    cfg, _ = ingested
    logs.setup(None)
    ingest(cfg, media["trip"])
    assert "proxies: 0 made, 5 cached" in capsys.readouterr().err


# --- unit tests, no media ---------------------------------------------------

def _mf(path, created, duration=10.0, **kw):
    base = dict(path=path, size=1, mtime_ns=1, camera="DJI Osmo Pocket 3", created=created, gps=None,
                duration=duration, width=1920, height=1080, rotation=0, codec="h264", pix_fmt="yuv420p",
                bit_depth=8, hdr=None, fps=30.0, vfr=False, has_audio=True)
    base.update(kw)
    return MediaFile(**base)


def test_continuation_rules():
    a = _mf("d/A.MP4", "2026-03-02T10:00:00+00:00")
    assert is_continuation(a, _mf("d/B.MP4", "2026-03-02T10:00:11+00:00"))
    assert not is_continuation(a, _mf("d/B.MP4", "2026-03-02T10:00:30+00:00"))
    assert not is_continuation(a, _mf("d/B.MP4", "2026-03-02T10:00:10+00:00", width=1280))
    assert not is_continuation(a, _mf("other/B.MP4", "2026-03-02T10:00:10+00:00"))
    # GoPro chapters chain by name even with odd clocks
    g1 = _mf("g/GX010042.MP4", None, camera="GoPro")
    assert is_continuation(g1, _mf("g/GX020042.MP4", None, camera="GoPro"))
    assert not is_continuation(g1, _mf("g/GX020043.MP4", None, camera="GoPro"))


def test_takes_sorted_by_time_across_cameras():
    files = [
        _mf("d/2.MP4", "2026-03-02T12:00:00+00:00"),
        _mf("p/1.MOV", "2026-03-02T09:00:00+00:00", camera="Apple iPhone", width=1280, height=720, rotation=90),
    ]
    takes = group_takes(files, "x")
    assert [t.parts[0].path for t in takes] == ["p/1.MOV", "d/2.MP4"]
    assert takes[0].orientation == "portrait" and takes[0].id == "T001"


def test_camera_name_fallbacks():
    assert camera_name({"com.apple.quicktime.make": "Apple", "com.apple.quicktime.model": "iPhone 15"}, "x.mov") == "Apple iPhone 15"
    assert camera_name({}, "GX010042.MP4") == "GoPro"
    assert camera_name({}, "DJI_0001.MP4") == "DJI"
    assert camera_name({}, "VID_20260301_101010_00_001.mp4") == "Insta360"
    assert camera_name({}, "clip.mp4") == "unknown"


def test_iso6709():
    assert parse_iso6709("+19.8968-155.5828+010.000/") == (19.8968, -155.5828)
    assert parse_iso6709("+00.0000+000.0000/") is None
    assert parse_iso6709("garbage") is None


def test_camera_summary_is_metadata_only():
    from spike.ingest import camera_summary

    lines = camera_summary([_mf("secret-family-name/A.MP4", None, color_transfer="bt709", color_primaries="bt709"),
                            _mf("x/B.MP4", None, pix_fmt="yuv420p10le")])
    assert len(lines) == 1 and "DJI Osmo Pocket 3" in lines[0] and "2 files" in lines[0]
    assert "yuv420p10lex1" in lines[0] and "secret" not in lines[0]


def test_profile_hint_reads_known_keys_only():
    from spike.ingest import _profile_hint

    assert _profile_hint({"com.dji.colorprofile": "D-Log M"}) == "D-Log"
    assert _profile_hint({"title": "Sam's log cabin"}) == ""


def _sony_bytes(gamma: str) -> bytes:
    xml = (f'<NonRealTimeMeta><Device manufacturer="Sony" modelName="ILCE-7CM2" serialNo="1"/>'
           f'<AcquisitionRecord><Group name="CameraUnitMetadataSet">'
           f'<Item name="CaptureGammaEquation" value="{gamma}"/>'
           f'<Item name="CaptureColorPrimaries" value="S-Gamut3.Cine"/></Group></AcquisitionRecord></NonRealTimeMeta>')
    return b"\x00" * 5000 + xml.encode() + b"\x00" * 5000


def test_sony_metadata_is_read(tmp_path):
    from spike.ingest import sony_meta

    f = tmp_path / "C0001.MP4"
    f.write_bytes(_sony_bytes("s-log3-cine"))
    assert sony_meta(f) == {"gamma": "s-log3-cine", "gamut": "S-Gamut3.Cine", "make": "Sony", "model": "ILCE-7CM2"}
    big = tmp_path / "C0002.MP4"  # XML near the end of a large file
    big.write_bytes(b"\x00" * (12 << 20) + _sony_bytes("rec709"))
    assert sony_meta(big)["gamma"] == "rec709"


def test_lut_only_for_log_clips_and_cache_kept_for_others():
    from types import SimpleNamespace

    from spike.config import Config
    from spike.ingest import lut_for, proxy_settings

    cfg = Config(cameras={"Sony ILCE-7CM2": {"lut": "luts/sony.cube"}})
    log = _mf("s/C0001.MP4", None, camera="Sony ILCE-7CM2", gamma="s-log3-cine")
    std = _mf("s/C0002.MP4", None, camera="Sony ILCE-7CM2", gamma="rec709")
    assert lut_for(log, cfg) == "luts/sony.cube" and lut_for(std, cfg) is None
    assert lut_for(_mf("d/x.MP4", None, gamma="s-log3"), cfg) is None  # camera without a LUT
    ps = proxy_settings(cfg, 30)
    with_lut = {t.parts[0].path: t.key for t in group_takes([log, std], ps, cfg)}
    without = {t.parts[0].path: t.key for t in group_takes([log, std], ps, Config())}
    assert with_lut["s/C0002.MP4"] == without["s/C0002.MP4"]  # non-log proxy stays cached
    assert with_lut["s/C0001.MP4"] != without["s/C0001.MP4"]  # log proxy is regraded


def test_sony_metadata_found_mid_file(tmp_path):
    from spike.ingest import sony_meta

    f = tmp_path / "C0003.MP4"
    f.write_bytes(b"\x00" * (20 << 20) + _sony_bytes("s-log3-cine") + b"\x00" * (20 << 20))
    assert sony_meta(f)["gamma"] == "s-log3-cine"
