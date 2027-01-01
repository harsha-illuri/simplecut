"""Exporting a film: its size, format and bit rate, and the original videos its clips are cut from.

The preview plays the 720p proxies; the export reads the originals, so a 4K film has 4K detail. A clip whose original
can't be found (a drive that isn't connected, a deleted file) is cut from its preview instead, and the app says how
many before the export starts.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

from spike.files import read_text
from engine import framing
from spike import ff, links
from spike.ingest import MediaFile
from spike.render import Original

# Mbps at 30 fps. H.264 is what the big sites ask for, with room to spare; HEVC looks the same at about 60%.
AUTO_MBPS = {"h264": {"720p": 8, "1080p": 16, "1440p": 28, "4k": 50},
             "hevc": {"720p": 5, "1080p": 10, "1440p": 17, "4k": 30}}
AUDIO_MBPS = 0.256
# The computer's own video hardware first: many times faster at 4K.
ENCODERS = {"h264": ("h264_videotoolbox", "h264_nvenc", "libx264"), "hevc": ("hevc_videotoolbox", "hevc_nvenc", "libx265")}


@functools.cache
def works(encoder: str) -> bool:
    """ffmpeg lists encoders this computer has no hardware for, so try it."""
    try:
        ff.ffmpeg("-f", "lavfi", "-i", "color=black:s=1280x720:r=30", "-frames:v", "5", "-pix_fmt", "yuv420p",
                  "-c:v", encoder, "-b:v", "4M", "-f", "null", "-")
        return True
    except ff.FFmpegError:
        return False


def encoder(fmt: str) -> str:
    return next((e for e in ENCODERS[fmt][:-1] if works(e)), ENCODERS[fmt][-1])


def encode_args(fmt: str, mbps: float) -> list[str]:
    enc = encoder(fmt)
    args = ["-c:v", enc, "-b:v", f"{mbps:g}M", "-maxrate", f"{mbps * 1.5:g}M", "-bufsize", f"{mbps * 2:g}M"]
    if enc in ("libx264", "libx265"):
        args += ["-preset", "fast"]
    if enc == "libx265":
        args += ["-x265-params", "log-level=error"]
    if fmt == "hevc":
        args += ["-tag:v", "hvc1"]  # what QuickTime and iPhones look for
    return args


def choice(lib, options: dict) -> dict:
    """What to export: this job's options, else what was chosen last time."""
    out = {**lib.settings.get("export"), **{k: options[k] for k in ("resolution", "format") if options.get(k)}}
    if "bitrate" in options:
        out["bitrate"] = options["bitrate"]
    out["mbps"] = out["bitrate"] or AUTO_MBPS[out["format"]][out["resolution"]]
    return out


def extras(lib, slots: list[dict], w: int, h: int, views: list[dict | None]) -> list[dict]:
    """What the person did to each clip, as spike.render.Clip takes it: its color table and title as files, its framing,
    and the opening ahead of it. `views`: how each is framed (engine/follow.py)."""
    from engine import color, openings, titles
    out = []
    for s, view in zip(slots, views):
        v, title, before = color.of(s), s.get("title"), titles.before(s)
        over = titles.clean(title) if title and title.get("place") not in titles.ALONE else None
        out.append({"color": str(color.cube(v, lib.color_tables)) if v else None,
                    "title": (str(titles.picture(over, w, h, lib.color_tables)), over["seconds"], titles.cuts(over, w, h)) if over else None,
                    "before": before, "opening": functools.partial(openings.frames, title["theme"], title["text"], title.get("note", ""), title["place"] == "card") if before else None,
                    "frame": functools.partial(framing.filters, view, W=w, H=h) if view else None})
    return out


def size_bytes(mbps: float, seconds: float) -> int:
    return int((mbps + AUDIO_MBPS) * 1e6 / 8 * seconds)


def _media(path: Path) -> dict[str, MediaFile]:
    out, fields = {}, MediaFile.__dataclass_fields__
    for line in read_text(path).splitlines() if path.exists() else []:
        try:
            m = MediaFile(**{k: v for k, v in json.loads(line).items() if k in fields})
        except TypeError:  # a record from before ingest noted all of this: cut that one from its preview
            continue
        out[m.path] = m
    return out


def originals(lib, run_dir: Path) -> dict[str, Original]:
    """Take id -> its original videos, for the takes that still have all of them, through the links in its event's
    folder. (Workspaces from before takes named their event: the folder their proxy is in.)"""
    out, media = {}, {}
    for t in json.loads(read_text(run_dir / "takes.json")):
        event = lib.event_dir(t["event"]) if t.get("event") else (run_dir / t["proxy"]).parents[1]
        if event not in media:
            media[event] = _media(event / "media.jsonl")
        parts = [p["path"] for p in t["parts"]]
        for p in parts:  # the library may have moved since the previews were made
            m = media[event].get(p)
            if m and m.lut and not Path(m.lut).exists():
                m.lut = str(lib.luts.dir / Path(m.lut).name)
        if all(p in media[event] and links.real(event / "sources" / p).is_file() and
               (not media[event][p].lut or Path(media[event][p].lut).exists()) for p in parts):
            out[t["id"]] = Original(event / "sources", {p: media[event][p] for p in parts})
    return out


def info(lib, project_id: str) -> dict:
    """For the Deliver page: how sharp the film's footage is, and how many clips have no original to cut from."""
    aspect = lib.project(project_id)["aspect"]
    d = lib.project_dir(project_id)
    out = {"missing": 0, "height": None, "mbps": AUTO_MBPS, "audio_mbps": AUDIO_MBPS}
    if not (d / "plan.json").exists() or not (d / "takes.json").exists():
        return out
    found, sharp = originals(lib, d), []
    for ch in json.loads(read_text(d / "plan.json"))["chapters"]:
        for s in ch["slots"]:
            if s["take"] not in found:
                out["missing"] += 1
                continue
            w, h = next(iter(found[s["take"]].files.values())).display_size
            a, b = framing.ASPECTS[aspect]
            # the film's short side it fills 1:1. A wide film shows all of an upright video, another shape shows the part that fits
            short = max(h, round(w * 9 / 16)) if aspect == "wide" else round(min(w / a, h / b) * min(a, b))
            sharp.append((short, s["take_out"] - s["take_in"]))
    half, sofar = sum(x[1] for x in sharp) / 2, 0.0
    for height, length in sorted(sharp, reverse=True):  # half the film is at least this sharp
        sofar += length
        if sofar >= half:
            out["height"] = height
            break
    return out
