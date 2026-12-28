"""Stage 2: split takes into shots, window long ones, flag junk.

    uv run python -m spike.shots [--config local.toml] [--detector transnetv2|ffmpeg]

Reads takes.json and the proxies; writes shots.jsonl in the run folder. Each
line is one segment the describer may see: a whole shot, or a 5-10 s window of
a long take. Junk segments (black, blurred, near-duplicate, too short) stay in
the file with a "junk" reason so the counts can be checked, and describe skips
them.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from spike.files import read_text, write_text, writing
from spike import ff, logs
from spike.config import Config, load_config
from spike.ingest import Take, load_takes

SHOTS_VERSION = 1
ANALYSIS_FPS = 4
ANALYSIS_SIZE = (160, 90)  # landscape; portrait proxies use (90, 160)


@dataclass
class Thresholds:
    min_shot_s: float = 1.0  # shorter shots are flash cuts
    window_over_s: float = 10.0  # shots longer than this are cut into windows
    window_target_s: float = 8.0
    black_luma: float = 24.0  # mean gray level, full range (0 is black)
    black_contrast: float = 10.0  # and a low spread: dark night scenes with detail are kept
    black_frac: float = 0.8  # share of frames that must be dark and flat
    blur_sharpness: float = 12.0  # Laplacian variance at analysis size
    blur_frac: float = 0.8
    dup_hamming: int = 6  # per 64-bit hash, all three sample frames must match
    scene_threshold: float = 0.3  # ffmpeg detector only
    transnet_threshold: float = 0.5


@dataclass
class Segment:
    id: str
    take: str
    start: float  # seconds inside the take (and its proxy)
    end: float
    kind: str  # "shot" or "window"
    shot_index: int
    portrait: bool = False
    luma: float = 0.0
    sharpness: float = 0.0
    motion: float = 0.0
    hashes: list[str] = field(default_factory=list)
    junk: str | None = None  # "black", "blur", "duplicate", "too_short"
    dup_of: str | None = None

    @property
    def duration(self) -> float:
        return self.end - self.start


# --- boundaries -------------------------------------------------------------

def boundaries_ffmpeg(proxy: Path, threshold: float) -> list[float]:
    """Cut times (seconds) from ffmpeg's scene-change score."""
    out = ff.ffmpeg(
        "-i", proxy, "-an", "-vf", f"select='gt(scene,{threshold})',metadata=print:file=-", "-f", "null", "-"
    ).decode(errors="replace")
    cuts = []
    for line in out.splitlines():
        if "pts_time:" in line:
            cuts.append(float(line.split("pts_time:")[1].split()[0]))
    return cuts


_transnet = None


def boundaries_transnet(proxy: Path, threshold: float, fps: float = 30.0) -> list[float]:
    """Cut times from TransNetV2 (needs the ml extra)."""
    global _transnet
    from spike import gpu
    torch = gpu.torch()
    from transnetv2_pytorch import TransNetV2

    if _transnet is None:
        device = gpu.device()  # MPS gives inconsistent results
        _transnet = TransNetV2(device=device).eval()
    frames = ff.read_frames(proxy, width=48, height=27, fps=fps)
    if len(frames) < 2:
        return []
    with torch.no_grad():
        single, _ = _transnet.predict_frames(torch.from_numpy(frames.copy()).to(_transnet.device), quiet=True)
    scenes = TransNetV2.predictions_to_scenes(single.cpu().numpy().reshape(-1), threshold=threshold)
    return [float(s[0]) / fps for s in scenes[1:]]


def shots_from_cuts(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    edges = [0.0] + sorted(c for c in cuts if 0.0 < c < duration) + [duration]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > 1e-3]


def windows(start: float, end: float, th: Thresholds) -> list[tuple[float, float]]:
    """Split a long shot into equal windows between 5 and 10 seconds."""
    d = end - start
    if d <= th.window_over_s:
        return [(start, end)]
    n = max(2, math.ceil(d / th.window_target_s))
    n = min(n, math.floor(d / 5.0)) or 1
    step = d / n
    return [(start + i * step, start + (i + 1) * step) for i in range(n)]


# --- quality ----------------------------------------------------------------

def laplacian_var(img: np.ndarray) -> float:
    f = img.astype(np.float32)
    lap = f[1:-1, :-2] + f[1:-1, 2:] + f[:-2, 1:-1] + f[2:, 1:-1] - 4 * f[1:-1, 1:-1]
    return float(lap.var())


def dhash(img: np.ndarray) -> int:
    """64-bit difference hash of a gray frame."""
    h, w = img.shape
    ys = (np.arange(8) * h / 8 + h / 16).astype(int)
    xs = (np.arange(9) * w / 9 + w / 18).astype(int)
    # Block means rather than point samples, so noise matters less.
    small = np.array([[img[max(0, y - h // 16): y + h // 16 + 1, max(0, x - w // 18): x + w // 18 + 1].mean()
                       for x in xs] for y in ys])
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def analyse(seg: Segment, frames: np.ndarray, th: Thresholds) -> None:
    """Fill quality stats from the gray frames that fall inside the segment."""
    if len(frames) == 0:
        seg.junk = seg.junk or "black"
        return
    flat = frames.reshape(len(frames), -1)
    lumas = flat.mean(axis=1)
    spread = flat.std(axis=1)
    sharp = np.array([laplacian_var(f) for f in frames])
    seg.luma = round(float(np.median(lumas)), 1)
    seg.sharpness = round(float(np.median(sharp)), 1)
    if len(frames) > 1:
        seg.motion = round(float(np.abs(np.diff(frames.astype(np.int16), axis=0)).mean()), 2)
    idx = [int(len(frames) * q) for q in (0.25, 0.5, 0.75)]
    seg.hashes = [f"{dhash(frames[min(i, len(frames) - 1)]):016x}" for i in idx]
    if seg.junk:
        return
    if ((lumas < th.black_luma) & (spread < th.black_contrast)).mean() >= th.black_frac:
        seg.junk = "black"
    elif (sharp < th.blur_sharpness).mean() >= th.blur_frac:
        seg.junk = "blur"


def mark_duplicates(segs: list[Segment], th: Thresholds) -> None:
    kept: list[tuple[Segment, list[int]]] = []
    for s in segs:
        if s.junk or not s.hashes:
            continue
        hs = [int(h, 16) for h in s.hashes]
        for other, ohs in kept:
            if (other.take, other.shot_index) == (s.take, s.shot_index):
                continue  # the same shot going on is not a repeat: dropping it would cut what happens in it short
            if other.portrait == s.portrait and all(hamming(a, b) <= th.dup_hamming for a, b in zip(hs, ohs)):
                s.junk, s.dup_of = "duplicate", other.id
                break
        else:
            kept.append((s, hs))


# --- driver -----------------------------------------------------------------

def segment_take(take: Take, proxy: Path, detector: str, th: Thresholds) -> list[Segment]:
    if detector == "transnetv2":
        cuts = boundaries_transnet(proxy, th.transnet_threshold)
    elif detector == "ffmpeg":
        cuts = boundaries_ffmpeg(proxy, th.scene_threshold)
    else:
        raise ValueError(f"unknown shot detector {detector!r}")
    duration = take.duration
    info = ff.probe(proxy)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    portrait = int(v["height"]) > int(v["width"])
    w, h = (ANALYSIS_SIZE[1], ANALYSIS_SIZE[0]) if portrait else ANALYSIS_SIZE
    frames = ff.read_frames(proxy, width=w, height=h, fps=ANALYSIS_FPS, gray=True)
    # frame i of an fps filter sits at i / fps
    times = np.arange(len(frames)) / ANALYSIS_FPS

    segs: list[Segment] = []
    for si, (a, b) in enumerate(shots_from_cuts(cuts, duration)):
        parts = windows(a, b, th) if b - a >= th.min_shot_s else [(a, b)]
        for ws, we in parts:
            seg = Segment(
                id=f"{take.id}.{len(segs) + 1:02d}", take=take.id, start=round(ws, 3), end=round(we, 3),
                kind="window" if len(parts) > 1 else "shot", shot_index=si, portrait=portrait,
            )
            if b - a < th.min_shot_s:
                seg.junk = "too_short"
            mask = (times >= ws) & (times < we)
            analyse(seg, frames[mask], th)
            segs.append(seg)
    return segs


def run_shots(cfg: Config, detector: str | None = None, th: Thresholds | None = None) -> list[Segment]:
    th = th or Thresholds()
    detector = detector or cfg.shot_detector
    run_dir = cfg.run_dir
    takes = load_takes(run_dir)
    cache_dir = run_dir / "cache" / "shots"
    cache_dir.mkdir(parents=True, exist_ok=True)
    settings = json.dumps([SHOTS_VERSION, detector, asdict(th)], sort_keys=True)
    t0 = time.monotonic()
    all_segs: list[Segment] = []
    cached = 0
    for i, take in enumerate(takes, 1):
        logs.progress("shots", i - 1, len(takes))
        cache = cache_dir / f"{take.key}.json"
        if cache.exists():
            data = json.loads(read_text(cache))
            if data["settings"] == settings:
                segs = [Segment(**s) for s in data["segments"]]
                for s in segs:  # take ids follow sort order; refresh them
                    s.id = take.id + s.id[s.id.index("."):]
                    s.take = take.id
                all_segs += segs
                cached += 1
                continue
        segs = segment_take(take, run_dir / take.proxy, detector, th)
        write_text(cache, json.dumps({"settings": settings, "segments": [asdict(s) for s in segs]}))
        all_segs += segs
        if i % 10 == 0 or i == len(takes):
            logs.info("  shots: %d/%d takes", i, len(takes))
    for s in all_segs:  # duplicates are judged across the whole trip, so never cached
        if s.junk == "duplicate":
            s.junk, s.dup_of = None, None
    mark_duplicates(all_segs, th)
    with writing(run_dir / "shots.jsonl") as f:
        for s in all_segs:
            f.write(json.dumps(asdict(s)) + "\n")

    n_shots = len({(s.take, s.shot_index) for s in all_segs})
    junk: dict[str, int] = {}
    for s in all_segs:
        if s.junk:
            junk[s.junk] = junk.get(s.junk, 0) + 1
    keep = [s for s in all_segs if not s.junk]
    logs.info("%d takes (%d cached) -> %d shots -> %d segments (%d windows) in %.1fs",
              len(takes), cached, n_shots, len(all_segs), sum(s.kind == "window" for s in all_segs),
              time.monotonic() - t0)
    logs.info("junk: %s; %d segments kept, %.1f min",
              ", ".join(f"{k} {v}" for k, v in sorted(junk.items())) or "none", len(keep),
              sum(s.duration for s in keep) / 60)
    return all_segs


def load_segments(run_dir: Path, include_junk: bool = False) -> list[Segment]:
    segs = [Segment(**json.loads(l)) for l in read_text(run_dir / "shots.jsonl").splitlines() if l.strip()]
    return segs if include_junk else [s for s in segs if not s.junk]


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--detector", choices=["transnetv2", "ffmpeg"], help="default: shot_detector in local.toml")
    p.add_argument("--blur", type=float, help="blur threshold (Laplacian variance); lower drops fewer shots")
    p.add_argument("--black", type=float, help="black threshold (gray level)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    th = Thresholds()
    if a.blur is not None:
        th.blur_sharpness = a.blur
    if a.black is not None:
        th.black_luma = a.black
    run_shots(cfg, a.detector, th)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
