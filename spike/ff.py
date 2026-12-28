"""Thin, quiet wrappers around ffmpeg and ffprobe."""

from __future__ import annotations

import functools
import json
import shutil
import subprocess
import tempfile
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from spike import logs

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"


class FFmpegError(RuntimeError):
    """ffmpeg failed. The message holds the exit code only; stderr goes to the debug log."""


class FFmpegStuck(FFmpegError):
    """ffmpeg took longer than it was given, and was stopped."""


def _run(cmd: list[str], *, capture: bool = True, input: bytes | None = None, timeout: float | None = None) -> bytes:
    try:
        proc = subprocess.run(cmd, input=input, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise FFmpegStuck(f"{Path(cmd[0]).name} was stopped after {timeout:.0f}s") from None
    if proc.returncode != 0:
        logs.content("ffmpeg failed: %s\n%s", " ".join(map(str, cmd)), proc.stderr.decode(errors="replace")[-4000:])
        raise FFmpegError(f"{Path(cmd[0]).name} exited with {proc.returncode}")
    return proc.stdout if capture else b""


def ffmpeg(*args: str | Path, timeout: float | None = None) -> bytes:
    return _run([FFMPEG, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *map(str, args)], timeout=timeout)


def feed(frames: Iterable[bytes], w: int, h: int, fps: int, *args: str | Path) -> None:
    """Encode frames made here (BGR bytes) as they come; they are ffmpeg's input 0."""
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", *map(str, args)]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
        try:
            for f in frames:
                proc.stdin.write(f)
            proc.stdin.close()
        except BrokenPipeError:  # it stopped early: its exit code says so below
            pass
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.wait()
        if proc.returncode != 0:
            err.seek(0)
            logs.content("ffmpeg failed: %s\n%s", " ".join(cmd), err.read().decode(errors="replace")[-4000:])
            raise FFmpegError(f"ffmpeg exited with {proc.returncode}")


def loudness(*args: str | Path) -> dict:
    """Run ffmpeg with a `loudnorm=print_format=json` filter in its graph and return what it measured
    (input_i, input_tp, input_lra, input_thresh, target_offset, as strings)."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y", *map(str, args)]
    proc = subprocess.run(cmd, capture_output=True)
    err = proc.stderr.decode(errors="replace")
    if proc.returncode != 0 or "{" not in err:
        logs.content("ffmpeg failed: %s\n%s", " ".join(map(str, cmd)), err[-4000:])
        raise FFmpegError(f"ffmpeg exited with {proc.returncode}")
    return json.loads(err[err.rindex("{"): err.rindex("}") + 1])


def probe(path: Path) -> dict:
    out = _run(
        [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    )
    return json.loads(out)


def packet_times(path: Path, limit_s: float = 20.0) -> list[float]:
    """Presentation times of the first video packets, for VFR detection."""
    out = _run(
        [
            FFPROBE, "-v", "error", "-select_streams", "v:0",
            "-read_intervals", f"%+{limit_s}",
            "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path),
        ]
    )
    times = []
    for line in out.decode().splitlines():
        line = line.strip().rstrip(",")
        if line and line != "N/A":
            times.append(float(line))
    return sorted(times)


@functools.cache
def has_filter(name: str) -> bool:
    out = _run([FFMPEG, "-hide_banner", "-filters"]).decode()
    return any(len(parts) > 1 and parts[1] == name for parts in (l.split() for l in out.splitlines()))


def read_frames(
    path: Path,
    *,
    width: int,
    height: int,
    fps: float | None = None,
    start: float | None = None,
    duration: float | None = None,
    gray: bool = False,
) -> np.ndarray:
    """Decode frames as uint8 arrays shaped [n, h, w] (gray) or [n, h, w, 3]."""
    args: list[str] = []
    if start is not None:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    vf = []
    if fps:
        vf.append(f"fps={fps}")
    vf.append(f"scale={width}:{height}:flags=area")
    args += ["-an", "-vf", ",".join(vf), "-f", "rawvideo", "-pix_fmt", "gray" if gray else "rgb24", "pipe:"]
    raw = ffmpeg(*args)
    ch = 1 if gray else 3
    frame_bytes = width * height * ch
    n = len(raw) // frame_bytes
    arr = np.frombuffer(raw[: n * frame_bytes], np.uint8)
    return arr.reshape((n, height, width) if gray else (n, height, width, 3))


def frame_jpeg(path: Path, t: float, max_side: int = 512, quality: int = 4) -> bytes:
    """One frame at time t as JPEG bytes, longest side max_side (kept in memory)."""
    scale = f"scale='if(gt(iw,ih),{max_side},-2)':'if(gt(iw,ih),-2,{max_side})'"
    return ffmpeg(
        "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1", "-vf", scale,
        "-q:v", str(quality), "-f", "image2pipe", "-c:v", "mjpeg", "pipe:",
    )


def read_audio(path: Path, sr: int = 22050, start: float | None = None, duration: float | None = None) -> np.ndarray:
    """Mono float32 samples. Empty array if the file has no audio."""
    args: list[str] = []
    if start is not None:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if duration is not None:
        args += ["-t", f"{duration:.3f}"]
    args += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "pipe:"]
    try:
        raw = ffmpeg(*args)
    except FFmpegError:
        return np.zeros(0, np.float32)
    return np.frombuffer(raw, np.float32).copy()
