"""Stage 1: probe the footage folder, merge split recordings, make proxies.

    uv run python -m spike.ingest [--config local.toml] [--footage DIR]

Writes to <runs_dir>/<run_name>/:
  media.jsonl   one probed record per source file
  takes.json    files grouped into takes (split recordings merged)
  proxies/      one constant-frame-rate H.264 proxy per take, rotation baked
                in, HDR tone-mapped, short side at most 720 px

Console output is counts and timings only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from spike.files import read_text, write_text, writing
from spike import ff, links, logs
from spike.config import Config, load_config
from spike.system import MAC, nvidia_free, replace_file

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mts", ".mkv"}
SKIP_EXTS = {".lrf", ".insv", ".thm"}  # previews and unstitched 360 files
PROXY_VERSION = 2
TAKES_PARTIAL = "takes.partial.json"  # the recordings found, while their proxies are made
_LOG = re.compile(r"\b[a-z]-?log", re.I)  # D-Log, V-Log, C-Log...
SPLIT_GAP_S = 3.0  # creation_time has 1 s resolution; allow slack


@dataclass
class MediaFile:
    path: str  # relative to the footage folder, posix style
    size: int
    mtime_ns: int
    camera: str
    created: str | None  # ISO 8601, UTC, after the camera's clock offset
    gps: tuple[float, float] | None
    duration: float
    width: int  # coded size
    height: int
    rotation: int  # 0, 90, 180 or 270, as the display matrix asks
    codec: str
    pix_fmt: str
    bit_depth: int
    hdr: str | None  # "hlg", "pq" or None
    fps: float
    vfr: bool
    has_audio: bool
    color_transfer: str = ""
    color_primaries: str = ""
    profile_hint: str = ""  # vendor tag naming a log or colour profile, if any
    gamma: str = ""  # capture gamma from vendor metadata, e.g. "s-log3-cine", "rec709", "hlg3"
    gamut: str = ""  # capture primaries from vendor metadata, e.g. "S-Gamut3.Cine"
    lut: str = ""  # the LUT its preview was made with (engine/luts.py)

    @property
    def is_log(self) -> bool:
        return "log" in self.gamma.lower() or bool(_LOG.search(self.profile_hint))

    @property
    def display_size(self) -> tuple[int, int]:
        return (self.height, self.width) if self.rotation in (90, 270) else (self.width, self.height)

    @property
    def created_dt(self) -> datetime | None:
        return datetime.fromisoformat(self.created) if self.created else None


@dataclass
class TakePart:
    path: str
    offset: float  # where this file starts inside the take, seconds
    duration: float


@dataclass
class Take:
    id: str
    camera: str
    created: str | None
    duration: float
    parts: list[TakePart]
    gps: tuple[float, float] | None
    orientation: str  # "landscape" or "portrait"
    hdr: str | None
    key: str  # cache key over the source files and proxy settings
    proxy: str = ""  # relative to the run folder

    def source_at(self, t: float) -> tuple[str, float]:
        """Map a time inside the take back to (source file, time in that file)."""
        for part in self.parts:
            if t < part.offset + part.duration or part is self.parts[-1]:
                return part.path, max(0.0, t - part.offset)
        raise ValueError("take has no parts")


# --- probing -------------------------------------------------------------

_ISO6709 = re.compile(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)")


def parse_iso6709(s: str | None) -> tuple[float, float] | None:
    if not s:
        return None
    m = _ISO6709.match(s.strip())
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if lat == 0 and lon == 0:
        return None
    return (lat, lon)


def _rate(s: str | None) -> float:
    if not s or s in ("0/0", "N/A"):
        return 0.0
    if "/" in s:
        n, d = s.split("/")
        return float(n) / float(d) if float(d) else 0.0
    return float(s)


def _parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    # Apple writes "2026-03-01T08:00:00-1000"; Python wants "-10:00".
    s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


_NAME_CAMERAS = [
    (re.compile(r"^G[HXL]\d{6}", re.I), "GoPro"),
    (re.compile(r"^GOPR\d{4}", re.I), "GoPro"),
    (re.compile(r"^DJI_", re.I), "DJI"),
    (re.compile(r"^(VID|LRV)_\d{8}_\d{6}_\d{2}_\d{3}", re.I), "Insta360"),
    (re.compile(r"^IMG_\d{4}", re.I), "Apple"),
    (re.compile(r"^(VID|PXL)_\d{8}", re.I), "Android"),
]


def camera_name(tags: dict, filename: str) -> str:
    t = {k.lower(): v for k, v in tags.items()}
    make = t.get("com.apple.quicktime.make") or t.get("make") or ""
    model = t.get("com.apple.quicktime.model") or t.get("model") or ""
    name = " ".join(x for x in (make.strip(), model.strip()) if x)
    if name:
        return name
    for pattern, cam in _NAME_CAMERAS:
        if pattern.match(filename):
            return cam
    return "unknown"


def detect_vfr(stream: dict, times: list[float]) -> bool:
    r, avg = _rate(stream.get("r_frame_rate")), _rate(stream.get("avg_frame_rate"))
    if r and avg and abs(r - avg) / r > 0.01:
        return True
    deltas = [b - a for a, b in zip(times, times[1:]) if b > a]
    if len(deltas) < 3:
        return False
    deltas.sort()
    lo, hi = deltas[len(deltas) // 20], deltas[-1 - len(deltas) // 20]
    return hi > lo * 1.5


def probe_file(root: Path, path: Path, clock_offsets: dict[str, float], quick: bool = False) -> MediaFile | None:
    """`quick` leaves out whether the frame rate varies, which means reading into the file."""
    file = links.real(path)
    info = ff.probe(file)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        return None
    fmt = info.get("format", {})
    tags = {**fmt.get("tags", {}), **video.get("tags", {})}
    ltags = {k.lower(): v for k, v in tags.items()}

    rotation = 0
    for sd in video.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(round(float(sd["rotation"])))
    if not rotation and "rotate" in ltags:
        rotation = -int(ltags["rotate"])  # legacy tag is clockwise
    rotation %= 360

    pix_fmt = video.get("pix_fmt", "")
    depth = int(video.get("bits_per_raw_sample") or 0) or (10 if "10" in pix_fmt else 12 if "12" in pix_fmt else 8)
    trc = video.get("color_transfer", "")
    hdr = "hlg" if trc == "arib-std-b67" else "pq" if trc == "smpte2084" else None

    vendor = sony_meta(file) if path.suffix.lower() in (".mp4", ".mxf") else {}
    if "make" in vendor and camera_name(tags, "") == "unknown":
        tags = {**tags, "make": vendor["make"], "model": vendor["model"]}
    camera = camera_name(tags, path.name)
    created = _parse_time(ltags.get("com.apple.quicktime.creationdate")) or _parse_time(ltags.get("creation_time"))
    if created is not None and camera in clock_offsets:
        created += timedelta(seconds=clock_offsets[camera])

    duration = float(fmt.get("duration") or video.get("duration") or 0)
    st = file.stat()
    return MediaFile(
        path=path.relative_to(root).as_posix(),
        size=st.st_size,
        mtime_ns=st.st_mtime_ns,
        camera=camera,
        created=created.isoformat() if created else None,
        gps=parse_iso6709(ltags.get("com.apple.quicktime.location.iso6709") or ltags.get("location")),
        duration=duration,
        width=int(video.get("width", 0)),
        height=int(video.get("height", 0)),
        rotation=rotation,
        codec=video.get("codec_name", ""),
        pix_fmt=pix_fmt,
        bit_depth=depth,
        hdr=hdr,
        fps=_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")),
        vfr=not quick and detect_vfr(video, ff.packet_times(file)),
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        color_transfer=video.get("color_transfer", ""),
        color_primaries=video.get("color_primaries", ""),
        profile_hint=_profile_hint(ltags),
        gamma=vendor.get("gamma", ""),
        gamut=vendor.get("gamut", ""),
    )


_SONY_GAMMA = re.compile(rb'CaptureGammaEquation"\s+value="([^"]{1,40})"')
_SONY_GAMUT = re.compile(rb'CaptureColorPrimaries"\s+value="([^"]{1,40})"')
_SONY_DEVICE = re.compile(rb'<Device\s+manufacturer="([^"]{1,40})"\s+modelName="([^"]{1,40})"')


def sony_meta(path: Path, head: int = 2 << 20, tail: int = 8 << 20) -> dict:
    """Sony XAVC files embed a NonRealTimeMeta XML block: read gamma, gamut and model from it.

    Only these fixed fields are extracted; nothing else in the file is read into memory
    beyond the first and last few MB.
    """
    size = path.stat().st_size
    with path.open("rb") as f:
        data = f.read(min(head, size))
        if size > head:
            f.seek(max(head, size - tail))
            data += f.read()
    if b"NonRealTimeMeta" not in data and size > head + tail:
        data = _scan_for(path, b"NonRealTimeMeta", window=64 << 10) or data
    out = {}
    if m := _SONY_GAMMA.search(data):
        out["gamma"] = m.group(1).decode(errors="replace")
    if m := _SONY_GAMUT.search(data):
        out["gamut"] = m.group(1).decode(errors="replace")
    if m := _SONY_DEVICE.search(data):
        out["make"], out["model"] = (x.decode(errors="replace") for x in m.groups())
    return out


def _scan_for(path: Path, marker: bytes, window: int, chunk: int = 16 << 20) -> bytes | None:
    """Stream through the file; return `window` bytes starting at the first marker, or None."""
    with path.open("rb") as f:
        prev = b""
        while block := f.read(chunk):
            buf = prev + block
            i = buf.find(marker)
            if i >= 0:
                return buf[i:] + f.read(window)
            prev = buf[-len(marker):]
    return None


_PROFILE_WORDS = re.compile(r"\b[a-z]-?log|log|hlg|hdr|rec\.?2020|bt\.?2020|10.?bit|flat|cine", re.I)


def _profile_hint(ltags: dict) -> str:
    """Short vendor hints about colour profile (e.g. 'D-Log M'), from known tag keys only."""
    hints = []
    for key in ("com.dji.colorprofile", "colorprofile", "color_profile", "com.insta360.colorprofile",
                "encoder", "handler_name", "comment"):
        v = str(ltags.get(key, ""))
        m = _PROFILE_WORDS.search(v)
        if m:
            hints.append(m.group(0))
    return ",".join(sorted(set(hints)))


def camera_summary(files: list[MediaFile]) -> list[str]:
    """One line per camera: equipment and format metadata only."""
    lines = []
    for cam in sorted({m.camera for m in files}):
        fs = [m for m in files if m.camera == cam]

        def tally(key):
            c: dict[str, int] = {}
            for m in fs:
                v = str(key(m) or "?")
                c[v] = c.get(v, 0) + 1
            return " ".join(f"{k}x{v}" for k, v in sorted(c.items(), key=lambda kv: -kv[1]))

        lines.append(
            f"  camera {cam!r}: {len(fs)} files, {sum(m.duration for m in fs) / 60:.1f} min; "
            f"codec {tally(lambda m: m.codec)}; pix {tally(lambda m: m.pix_fmt)}; "
            f"transfer {tally(lambda m: m.color_transfer)}; primaries {tally(lambda m: m.color_primaries)}; "
            f"fps {tally(lambda m: round(m.fps))}; size {tally(lambda m: f'{m.width}x{m.height}')}; "
            f"gamma {tally(lambda m: m.gamma)}; gamut {tally(lambda m: m.gamut)}; "
            f"profile hint {tally(lambda m: m.profile_hint) or '-'}"
        )
    return lines


def walk_files(root: Path, seen: set[str] | None = None):
    """Every file under root, following linked folders (an event's sources are links), once each."""
    seen = set() if seen is None else seen
    for d, dirs, files in os.walk(root, followlinks=True):
        real = os.path.realpath(d)
        if real in seen:  # a link loop, or the same folder linked twice
            dirs[:] = []
            continue
        seen.add(real)
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        for f in files:
            linked = links.name_of(Path(d) / f)
            if linked is None:
                yield Path(d) / f
            elif not (to := links.real(linked)).is_dir():
                yield linked
            elif os.path.realpath(to) not in seen:
                yield from (linked / x.relative_to(to) for x in walk_files(to, seen))


def find_media(root: Path) -> tuple[list[Path], int]:
    found, skipped = [], 0
    for p in sorted(walk_files(root)):
        if not links.real(p).is_file() or p.name.startswith("."):
            continue
        ext = p.suffix.lower()
        if ext in VIDEO_EXTS:
            found.append(p)
        elif ext in SKIP_EXTS:
            skipped += 1
    return found, skipped


# --- takes ----------------------------------------------------------------

_GOPRO_CHAPTER = re.compile(r"^(G[HXL])(\d{2})(\d{4})", re.I)


def _same_format(a: MediaFile, b: MediaFile) -> bool:
    return (
        a.camera == b.camera and a.codec == b.codec and (a.width, a.height) == (b.width, b.height)
        and a.rotation == b.rotation and abs(a.fps - b.fps) < 0.5 and Path(a.path).parent == Path(b.path).parent
    )


def is_continuation(a: MediaFile, b: MediaFile) -> bool:
    """True when b is the next file of a recording the camera split from a."""
    if not _same_format(a, b):
        return False
    ga, gb = _GOPRO_CHAPTER.match(Path(a.path).name), _GOPRO_CHAPTER.match(Path(b.path).name)
    if ga and gb:
        return ga.group(3) == gb.group(3) and int(gb.group(2)) == int(ga.group(2)) + 1
    if a.created_dt is None or b.created_dt is None:
        return False
    expected = a.created_dt + timedelta(seconds=a.duration)
    return abs((b.created_dt - expected).total_seconds()) <= SPLIT_GAP_S


def _sort_key(m: MediaFile):
    return (m.created or "9999", m.path)


def group_takes(files: list[MediaFile], proxy_settings: str, cfg: Config | None = None) -> list[Take]:
    by_camera: dict[str, list[MediaFile]] = {}
    for m in files:
        by_camera.setdefault(m.camera, []).append(m)
    groups: list[list[MediaFile]] = []
    for cam_files in by_camera.values():
        cam_files.sort(key=_sort_key)
        for m in cam_files:
            if groups and groups[-1][-1].camera == m.camera and is_continuation(groups[-1][-1], m):
                groups[-1].append(m)
            else:
                groups.append([m])
    groups.sort(key=lambda g: _sort_key(g[0]))

    takes = []
    for i, g in enumerate(groups, 1):
        parts, offset = [], 0.0
        for m in g:
            parts.append(TakePart(m.path, offset, m.duration))
            offset += m.duration
        h = hashlib.sha1(proxy_settings.encode())
        for m in g:
            h.update(f"{m.path}|{m.size}|{m.mtime_ns}".encode())
            lut = lut_for(m, cfg) if cfg else None
            if lut:
                h.update(f"|lut={Path(lut).name}".encode())
        dw, dh = g[0].display_size
        takes.append(Take(
            id=f"T{i:03d}", camera=g[0].camera, created=g[0].created, duration=round(offset, 3),
            parts=parts, gps=next((m.gps for m in g if m.gps), None),
            orientation="portrait" if dh > dw else "landscape", hdr=g[0].hdr, key=h.hexdigest()[:16],
        ))
    return takes


def keep_ids(takes: list[Take], previous: list[dict]) -> None:
    """Recordings keep their ids when videos are added to or removed from an event: films, faces and caches refer
    to them. New recordings get numbers never used before; the list itself stays in time order."""
    by_key = {t["key"]: t["id"] for t in previous if t.get("key")}
    by_files = {tuple(p["path"] for p in t.get("parts", [])): t for t in previous}
    ids: dict[int, str] = {}
    for i, t in enumerate(takes):
        old = by_files.get(tuple(p.path for p in t.parts))
        if t.key in by_key:
            ids[i] = by_key[t.key]
        elif old and abs(old["duration"] - t.duration) < 0.05:  # only the proxy settings changed
            ids[i] = old["id"]
    last = max((int(t["id"][1:]) for t in previous), default=0)
    for i, t in enumerate(takes):
        if i not in ids:
            last += 1
            ids[i] = f"T{last:03d}"
        t.id = ids[i]


# --- proxies --------------------------------------------------------------

_warned_tonemap = False


def tonemap_filter(hdr: str | None) -> str | None:
    """HDR to SDR BT.709. Uses zscale when this ffmpeg has it."""
    global _warned_tonemap
    if not hdr:
        return None
    if ff.has_filter("zscale"):
        curve = "arib-std-b67" if hdr == "hlg" else "smpte2084"  # said outright: some files leave part of it out
        return (f"zscale=tin={curve}:pin=bt2020:min=bt2020nc:rin=tv:t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
                "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    if not _warned_tonemap:
        logs.warn("this ffmpeg has no zscale; HDR proxies use a plain matrix conversion (colors approximate)")
        _warned_tonemap = True
    return "scale=in_color_matrix=bt2020:out_color_matrix=bt709,format=yuv420p"


def encoder_args(encoder: str) -> list[str]:
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"]
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-b:v", "5M"]
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
    return ["-c:v", encoder]


def proxy_settings(cfg: Config, fps: int) -> str:
    return f"v{PROXY_VERSION}|{cfg.proxy_height}|{fps}|{cfg.proxy_encoder}|[]"


def lut_for(m: MediaFile, cfg: Config) -> str | None:
    """The LUT chosen for the video in the app, else its camera's in local.toml, for clips the vendor metadata marks
    as log. Others stay as shot."""
    if m.lut:
        return m.lut
    lut = cfg.cameras.get(m.camera, {}).get("lut")
    return lut if lut and m.is_log else None


def assign_luts(files: list[MediaFile], chosen: dict) -> None:
    """Note on each video the LUT the person chose for it or for its camera. A camera that says which of its videos are
    log gets the LUT on those; one that never says gets it on all of them but HDR, which has its own conversion."""
    says = {m.camera for m in files if m.is_log}
    for m in files:
        m.lut = ""
        if m.path in chosen["files"]:
            m.lut = chosen["files"][m.path]
        elif lut := chosen["cameras"].get(m.camera):
            m.lut = lut if m.is_log or (m.camera not in says and not m.hdr) else ""


def filter_path(path: str | Path) -> str:
    """A file's name inside an ffmpeg filter graph, whatever its folder is called."""
    p = Path(path).as_posix()
    for layer in ("\\':", "\\'[],;"):  # once for the option, once for the graph
        p = "".join("\\" + c if c in layer else c for c in p)
    return p


def lut_filter(path: str | Path) -> str:
    """ffmpeg's filter for a LUT file. `trilinear` is what a graphics card does too."""
    return f"lut3d=file={filter_path(path)}:interp=trilinear"


# An NVIDIA card reads the originals and makes them small too, which is most of the work with 4K; HDR, LUTs and turning
# are done to the small picture. Its own way of reading (cuda): ffmpeg's usual one on Windows now and then never finished.
CARD_AT_ONCE = 3  # previews made at the same time on the card; more gains little
CARD_BYTES = 1_600_000_000  # of the card's memory for one: 1.3 GB for 4K, and a little to spare
CARD_STARTS_S = 3.0  # until one has taken its memory
TV = "out_range=tv:out_color_matrix=bt709"  # older videos use other color numbers: convert. ffmpeg before 7 doesn't by itself
TURN = {90: "transpose=cclock", 180: "hflip,vflip", 270: "transpose=clock"}


class Card:
    """Whether previews are made on the NVIDIA card. One the card can't make is made by the processor, and so is one it
    has no memory for: an AI at work may leave little, and a card that runs over is many times slower, for the AI too.
    A card that gets stuck isn't asked again."""

    def __init__(self, cfg: Config):
        self.on = not MAC and cfg.proxy_encoder == "h264_nvenc"
        self._lock = threading.Lock()
        self._begun: list[float] = []  # when the last ones began

    def _room(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._begun = [t for t in self._begun if now - t < CARD_STARTS_S]
            if nvidia_free() < CARD_BYTES * (len(self._begun) + 1):
                return False
            self._begun.append(now)
            return True

    def make(self, take: Take, files: dict[str, MediaFile], root: Path, out: Path, cfg: Config, fps: int) -> None:
        if self.on and self._room():
            try:
                return make_proxy(take, files, root, out, cfg, fps, card=True)
            except ff.FFmpegStuck:
                self.on = False
                logs.warn("the graphics card got stuck on a preview; the processor makes the rest")
            except ff.FFmpegError:
                logs.info("  the graphics card couldn't read a video; the processor makes its preview")
        try:
            make_proxy(take, files, root, out, cfg, fps)
        except ff.FFmpegError:
            if cfg.proxy_encoder != "h264_nvenc":
                raise
            make_proxy(take, files, root, out, replace(cfg, proxy_encoder="libx264"), fps)  # no NVIDIA card after all, or a busy one


def make_proxy(take: Take, files: dict[str, MediaFile], root: Path, out: Path, cfg: Config, fps: int = 30, card: bool = False) -> None:
    h = cfg.proxy_height
    size = f"'if(gt(iw,ih),-2,min({h},iw))':'if(gt(iw,ih),min({h},ih),-2)'"
    args: list[str] = []
    for part in take.parts:
        if card:
            args += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-noautorotate"]
        args += ["-i", str(links.real(root / part.path))]  # ffmpeg bakes in display rotation on decode
    n = len(take.parts)
    chains = []
    for i, part in enumerate(take.parts):
        m = files[part.path]
        f = []
        if card:
            small = "p010le" if m.bit_depth > 8 else "nv12"
            f += [f"scale_cuda={size}:format={small}", "hwdownload", f"format={small}", "sidedata=mode=delete:type=DISPLAYMATRIX"]
            f += [TURN[m.rotation]] if m.rotation else []
        f += [x for x in (tonemap_filter(m.hdr),) if x]
        lut = lut_for(m, cfg)
        if lut:
            f.append(lut_filter(lut))
        f += [
            f"scale={size}:{TV}",
            "setsar=1", f"fps={fps}", "format=yuv420p",
        ]
        chains.append(f"[{i}:v]{','.join(f)}[v{i}]")
        if files[part.path].has_audio:
            chains.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo[a{i}]")
        else:
            chains.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{part.duration:.3f}[a{i}]")
    joined = "".join(f"[v{i}][a{i}]" for i in range(n))
    graph = ";".join(chains) + f";{joined}concat=n={n}:v=1:a=1[v][a]"
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.mp4")
    ff.ffmpeg(
        *args, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
        *encoder_args(cfg.proxy_encoder), "-g", str(fps), "-fps_mode", "cfr", "-r", str(fps),
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-map_metadata", "-1", tmp,
        timeout=60 + take.duration if card else None,  # it takes a tenth of that
    )
    replace_file(tmp, out)


# --- driver ---------------------------------------------------------------

def ingest(cfg: Config, footage: Path, fps: int = 30, make_proxies: bool = True) -> list[Take]:
    run_dir = cfg.run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    paths, skipped = find_media(footage)
    offsets = {cam: float(v.get("clock_offset_s", 0)) for cam, v in cfg.cameras.items()}
    files: list[MediaFile] = []
    unreadable: list[str] = []  # the app says which, and why a video isn't listed
    for i, p in enumerate(paths, 1):
        logs.progress("probe", i - 1, len(paths))
        try:
            m = probe_file(footage, p, offsets)
        except ff.FFmpegError:
            m = None
        if m is not None and m.duration > 0:
            files.append(m)
        else:
            unreadable.append(p.relative_to(footage).as_posix())
    write_text(run_dir / "unreadable.json", json.dumps(unreadable))
    if cfg.event_luts:
        assign_luts(files, cfg.event_luts)
    with writing(run_dir / "media.jsonl") as f:
        for m in files:
            f.write(json.dumps(asdict(m)) + "\n")
    cams = sorted({m.camera for m in files})
    logs.info("probed %d files (%d failed, %d previews/360 skipped) from %d cameras in %.1fs",
              len(files), len(unreadable), skipped, len(cams), time.monotonic() - t0)
    logs.info("  rotated %d, portrait %d, HDR %d, 10-bit %d, VFR %d, with GPS %d, no capture time %d",
              sum(m.rotation != 0 for m in files),
              sum(m.display_size[1] > m.display_size[0] for m in files),
              sum(m.hdr is not None for m in files), sum(m.bit_depth > 8 for m in files),
              sum(m.vfr for m in files), sum(m.gps is not None for m in files),
              sum(m.created is None for m in files))

    for line in camera_summary(files):
        logs.info("%s", line)

    takes = group_takes(files, proxy_settings(cfg, fps), cfg)
    graded = sum(lut_for(m, cfg) is not None for m in files)
    log_no_lut = sum(m.is_log and lut_for(m, cfg) is None for m in files)
    logs.info("log clips: %d graded with a LUT, %d log clips without a LUT (left ungraded)", graded, log_no_lut)
    merged = sum(len(t.parts) > 1 for t in takes)
    logs.info("%d takes (%d merged from split recordings), %.1f min of footage",
              len(takes), merged, sum(t.duration for t in takes) / 60)

    takes_path = run_dir / "takes.json"
    if takes_path.exists():
        keep_ids(takes, json.loads(read_text(takes_path)))
    for take in takes:
        take.proxy = f"proxies/{take.key}.mp4"
    # what's being worked on, for the app's per-video status; takes.json changes only once every proxy is made
    partial = run_dir / TAKES_PARTIAL
    write_text(partial, json.dumps([asdict(t) for t in takes], indent=1))
    by_path = {m.path: m for m in files}
    made = 0
    t1 = time.monotonic()
    todo = [t for t in takes if not (run_dir / t.proxy).exists()]  # the key hashes the inputs and settings, and proxies are written atomically
    cached = len(takes) - len(todo)
    logs.progress("proxies", cached, len(takes))
    if make_proxies and todo:
        card = Card(cfg)

        def make(take: Take) -> None:
            logs.progress("proxies")  # stopped while the last one was made: don't begin another
            card.make(take, by_path, footage, run_dir / take.proxy, cfg, fps)

        pool = ThreadPoolExecutor(CARD_AT_ONCE if card.on else 1)
        try:
            jobs = [pool.submit(make, t) for t in todo]
            for job in as_completed(jobs):
                job.result()
                made += 1
                logs.progress("proxies", made + cached, len(takes))  # raises when the analysis is stopped
                logs.info("  proxy %d/%d", made + cached, len(takes))
        finally:
            pool.shutdown(cancel_futures=True)  # stopped or failed: the ones under way finish, no more start
    write_text(takes_path, json.dumps([asdict(t) for t in takes], indent=1))
    partial.unlink(missing_ok=True)
    logs.info("proxies: %d made, %d cached in %.1fs", made, cached, time.monotonic() - t1)
    return takes


def load_takes(run_dir: Path) -> list[Take]:
    out = []
    for t in json.loads(read_text(run_dir / "takes.json")):
        t["parts"] = [TakePart(**p) for p in t["parts"]]
        t["gps"] = tuple(t["gps"]) if t["gps"] else None
        out.append(Take(**{k: v for k, v in t.items() if k in Take.__dataclass_fields__}))  # projects add event ids
    return out


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--footage", help="footage folder (default: footage_dir in local.toml)")
    p.add_argument("--fps", type=int, default=30, help="proxy frame rate (default 30)")
    p.add_argument("--probe-only", action="store_true", help="skip making proxies")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    footage = Path(a.footage) if a.footage else cfg.footage_dir
    if footage is None or not footage.is_dir():
        logs.warn("no footage folder: set footage_dir in local.toml or pass --footage")
        return 2
    ingest(cfg, footage, fps=a.fps, make_proxies=not a.probe_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
