"""Generate synthetic footage that mimics a family trip folder.

Three fake cameras, each with the quirks real footage has:

- phone  (Apple tags, GPS, .MOV): a portrait clip that is 10-bit HEVC with
  HLG HDR tags, and a landscape H.264 clip with a variable frame rate.
- osmo   (DJI tags, no GPS, .MP4): a long single take for windowing, and one
  recording the camera split into two files.
- action (GoPro tags, mounted upside down, .MP4): a split recording with
  junk shots (black, heavy blur, a near-duplicate).

Plus music.wav: a 120 BPM click track over a pad, for beat snapping.

manifest.json records the ground truth the tests check against. Every clip is
made with ffmpeg's lavfi sources; nothing here comes from real footage.

    uv run python tests/fixtures/make_fixtures.py [out_dir]
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = 5
FPS = 30
HERE = Path(__file__).parent
DEFAULT_OUT = HERE / "media"

# Each source is drawn small and scaled up, which keeps generation fast.
SOURCES = {
    "testsrc2": "testsrc2=s=640x360:r={fps}",
    "bars": "smptehdbars=s=640x360:r={fps}",
    "mandel": "mandelbrot=s=320x180:r={fps}",
    "life": "life=s=320x180:r={fps}:mold=10:ratio=0.2:life_color=#22dd44:death_color=#aa2222",
    "rgb": "rgbtestsrc=s=640x360:r={fps}",
    "testsrc": "testsrc=s=640x360:r={fps}",
    "yuv": "yuvtestsrc=s=640x360:r={fps}",
    "black": "color=c=black:s=640x360:r={fps}",
    "blur": "testsrc2=s=640x360:r={fps},gblur=sigma=25",
}
JUNK = {"black", "blur"}


@dataclass
class Seg:
    source: str
    dur: float


@dataclass
class Clip:
    camera: str
    name: str
    segs: list[Seg]
    width: int
    height: int
    created: datetime
    rotation: int = 0  # display rotation, degrees counter-clockwise
    hdr: bool = False
    vfr: bool = False
    tags: dict = field(default_factory=dict)
    take: str = ""  # files sharing a take id are one split recording
    tone: int = 440

    @property
    def duration(self) -> float:
        return sum(s.dur for s in self.segs)


def _t(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def clips() -> list[Clip]:
    phone = {
        "com.apple.quicktime.make": "Apple",
        "com.apple.quicktime.model": "iPhone 17 Pro",
        "location": "+19.8968-155.5828/",
    }
    osmo = {"make": "DJI", "model": "Osmo Pocket 3"}
    gopro = {"make": "GoPro", "model": "HERO13 Black"}
    osmo_split_start = _t("2026-03-02T10:30:00")
    gopro_start = _t("2026-03-03T09:00:00")
    return [
        Clip("phone", "IMG_0001.MOV", [Seg("testsrc2", 3), Seg("bars", 3)], 1280, 720,
             _t("2026-03-01T18:00:00"), rotation=90, hdr=True, tags=phone, tone=330),
        Clip("phone", "IMG_0002.MOV", [Seg("mandel", 3), Seg("black", 2), Seg("rgb", 3)], 1280, 720,
             _t("2026-03-01T18:20:00"), vfr=True, tags=phone, tone=392),
        Clip("osmo", "DJI_20260302100000_0001_D.MP4", [Seg("life", 24)], 1920, 1080,
             _t("2026-03-02T10:00:00"), tags=osmo, tone=440),
        Clip("osmo", "DJI_20260302103000_0002_D.MP4", [Seg("testsrc", 5), Seg("yuv", 5)], 1920, 1080,
             osmo_split_start, tags=osmo, take="osmo-split", tone=494),
        Clip("osmo", "DJI_20260302103010_0003_D.MP4", [Seg("bars", 4)], 1920, 1080,
             osmo_split_start + timedelta(seconds=10), tags=osmo, take="osmo-split", tone=494),
        Clip("action", "GX010042.MP4", [Seg("rgb", 3), Seg("blur", 2), Seg("bars", 3)], 1280, 720,
             gopro_start, rotation=180, tags=gopro, take="gopro-42", tone=523),
        Clip("action", "GX020042.MP4", [Seg("mandel", 3), Seg("bars", 3)], 1280, 720,
             gopro_start + timedelta(seconds=8), rotation=180, tags=gopro, take="gopro-42", tone=523),
    ]


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, capture_output=True)


def make_clip(c: Clip, out: Path, tmp: Path) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    for s in c.segs:
        cmd += ["-f", "lavfi", "-t", str(s.dur), "-i", SOURCES[s.source].format(fps=FPS)]
    cmd += ["-f", "lavfi", "-t", str(c.duration), "-i", f"sine=frequency={c.tone}:sample_rate=48000"]
    # Draw each source upright at the displayed size, then turn it the way a
    # camera held sideways or upside down records it; the display rotation
    # tag turns it back upright on playback.
    dw, dh = (c.height, c.width) if c.rotation in (90, 270) else (c.width, c.height)
    turn = {0: "", 90: ",transpose=clock", 180: ",hflip,vflip", 270: ",transpose=cclock"}[c.rotation]
    chains = [
        f"[{i}:v]scale={dw}:{dh}:flags=bicubic,setsar=1{turn},format=yuv420p,fps={FPS}[v{i}]"
        for i in range(len(c.segs))
    ]
    joined = "".join(f"[v{i}]" for i in range(len(c.segs)))
    graph = ";".join(chains) + f";{joined}concat=n={len(c.segs)}:v=1:a=0"
    if c.vfr:
        # Drop 3 of every 10 frames and keep the gaps: a variable frame rate.
        graph += ",select='lt(mod(n\\,10)\\,7)'"
    graph += "[vout]"
    cmd += ["-filter_complex", graph, "-map", "[vout]", "-map", f"{len(c.segs)}:a"]
    if c.hdr:
        cmd += [
            "-c:v", "libx265", "-preset", "ultrafast", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
            "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
            "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc",
        ]
    else:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if c.vfr:
        cmd += ["-fps_mode", "vfr", "-video_track_timescale", "600"]
    cmd += ["-c:a", "aac", "-b:a", "96k"]
    raw = tmp / ("raw_" + c.name)
    _run(cmd + [str(raw)])

    # Second pass: stream copy, adding rotation and camera metadata.
    meta = ["-metadata", f"creation_time={c.created.strftime('%Y-%m-%dT%H:%M:%S.000000Z')}"]
    for k, v in c.tags.items():
        meta += ["-metadata", f"{k}={v}"]
    rot = ["-display_rotation", str(c.rotation)] if c.rotation else []
    flags = ["-movflags", "use_metadata_tags"]
    _run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *rot, "-i", str(raw),
          "-map", "0", "-c", "copy", *meta, *flags, str(out / c.camera / c.name)])


def make_music(path: Path, seconds: float = 60.0) -> None:
    # A short 1 kHz click on every beat (120 BPM, first beat at 0) over a quiet pad.
    expr = "0.7*exp(-60*mod(t\\,0.5))*sin(2*PI*1000*t)+0.08*sin(2*PI*220*t)+0.05*sin(2*PI*277*t)"
    _run(["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
          "-i", f"aevalsrc={expr}:s=44100:d={seconds}", "-ac", "2", str(path)])


def manifest(cs: list[Clip]) -> dict:
    files = []
    for c in cs:
        t, segs = 0.0, []
        for s in c.segs:
            segs.append({"source": s.source, "start": t, "end": t + s.dur, "junk": s.source in JUNK})
            t += s.dur
        files.append({
            "path": f"{c.camera}/{c.name}", "camera": c.camera, "duration": c.duration,
            "width": c.width, "height": c.height, "rotation": c.rotation, "hdr": c.hdr, "vfr": c.vfr,
            "created": c.created.isoformat(), "take": c.take or None, "gps": "location" in c.tags,
            "segments": segs,
        })
    return {"version": VERSION, "fps": FPS, "files": files, "music": {"path": "music.wav", "bpm": 120, "first_beat": 0.0}}


def build(out: Path = DEFAULT_OUT, force: bool = False) -> dict:
    """Build the fixture folder once; later calls reuse it."""
    mf = out / "manifest.json"
    if not force and mf.exists():
        data = json.loads(mf.read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            return data
    if out.exists():
        shutil.rmtree(out)
    trip = out / "trip"
    tmp = out / "_tmp"
    tmp.mkdir(parents=True)
    cs = clips()
    for cam in {c.camera for c in cs}:
        (trip / cam).mkdir(parents=True, exist_ok=True)
    for c in cs:
        make_clip(c, trip, tmp)
    make_music(out / "music.wav")
    shutil.rmtree(tmp)
    data = manifest(cs)
    mf.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    build(target, force=True)
    print(f"fixtures written to {target}")
