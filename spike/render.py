"""Stage 7-8: fit the plan to the music's beats and render with FFmpeg.

    uv run python -m spike.render --music song.mp3 [--plan plan.json] [--config local.toml]

Each clip's out point moves to the beat nearest its planned end, but only
within the pause it falls in: a cut lands off the beat rather than in the
middle of a sentence or on footage another clip shows.
Clips are cut from the original videos when the caller has them (engine/export.py), else from the proxies, normalised to one canvas (portrait clips get
a blurred pillarbox), joined, and mixed over one music track with the music
ducked under the clips' own sound. Writes render/<plan>.mp4 and a JSON report
with counts only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields, replace
from pathlib import Path

import numpy as np

from spike import beats as beat_mod
from spike import ff, links, logs, moments as mo
from spike.audio import load_audio
from spike.config import Config, load_config
from spike.files import read_text, write_text
from spike.ingest import MediaFile, Take, encoder_args, filter_path, load_takes, lut_filter, lut_for, tonemap_filter
from spike.shots import load_segments
from spike.system import MAC, replace_file

FPS = 30
# A Mac's video chip reads the originals too. Not on a PC, where the processor needs little longer even for 4K: on Windows
# ffmpeg picks DXVA2, which now and then never finished, and on Linux it fails when an AI has the card's memory.
DECODE = ["-hwaccel", "auto"] if MAC else []
AT_ONCE = 3  # clips cut at the same time: keeps the video chip busy; more gains little
TV = "out_range=tv:out_color_matrix=bt709"  # older videos use other color numbers: convert, as ingest's proxies do
BT709 = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709"
MIN_CLIP_S = 1.0
OPENING_SHIFT_S = 0.6  # an opening title ends on a beat this near its length
MAX_SHIFT_S = 1.5  # never move a cut further than this from the plan
EARLY_S, LATE_S = 0.35, 0.8  # with the sound known: end at most this much sooner or later, and only in a pause
TITLE_FADE_S = 0.5
LINE_EVERY_S, LINE_FADE_S, LINE_S, LINE_RISE = 0.15, 0.6, 1.1, 0.05  # a themed title's lines rise into place
SLACK_S = 0.1  # a clip already as short as clips get may still lose this much, rather than miss a beat by a hair


@dataclass
class Clip:
    shot: str
    take: str
    take_in: float
    take_out: float
    shot_start: float  # bounds of spare footage inside the take
    shot_end: float
    snapped: bool = False
    shift: float = 0.0  # seconds the length changed by snapping
    earliest: float | None = None  # how soon it may start and how soon or late it may end (take times) without
    out_lo: float | None = None    # cutting into talk or another clip; None where nothing is known
    out_hi: float | None = None
    keep: bool = False  # the user set its edges by hand: they stay where they are, on a beat or not
    speed: float = 1.0  # 0.5 is half as fast; the times above are the recording's, `length` is the film's
    steady: tuple[float, float] | None = None  # steadied: from where in the take, and how many seconds
    color: str | None = None  # the .cube file of its color adjustments (engine/color.py)
    title: tuple[str, float, list[int]] | None = None  # a see-through picture of its words, for how long, and where it
    #                                                     comes apart into lines that rise one by one (engine/titles.py)
    before: float = 0.0  # seconds of film ahead of it: an opening title's picture (engine/openings)
    opening: Callable[[int, int, int], Iterable[bytes]] | None = None  # that picture's frames, for a width, height and count
    frame: Callable[[int, int], tuple[str, float]] | None = None  # filters for its framing (engine/framing.py)

    @property
    def length(self) -> float:
        return (self.take_out - self.take_in) / self.speed


def frames(t: float) -> float:
    return round(t * FPS) / FPS


def extend_beats(beat_times: np.ndarray, music_len: float, until: float) -> np.ndarray:
    """Repeat the beat grid when the film outlasts the (looped) song."""
    if len(beat_times) == 0 or music_len <= 0:
        return beat_times
    reps = int(np.ceil(until / music_len)) + 1
    return np.concatenate([beat_times + k * music_len for k in range(reps)])


def fit_to_beats(clips: list[Clip], beat_times: np.ndarray) -> list[Clip]:
    """Snap each cut to a beat, walking the timeline so errors don't accumulate."""
    t = 0.0
    for c in clips:
        if c.before:
            end = t + c.before
            near = beat_times[np.abs(beat_times - end) <= OPENING_SHIFT_S] if len(beat_times) else []
            c.before = frames((float(near[np.argmin(np.abs(near - end))]) if len(near) else end) - t)
            t += c.before
        planned = c.length
        avail = (c.shot_end - c.shot_start) / c.speed
        best = None
        if len(beat_times) and not c.keep:
            lo, hi = t + max(MIN_CLIP_S, planned - MAX_SHIFT_S), t + min(avail, planned + MAX_SHIFT_S)
            if c.out_lo is not None:
                lo, hi = t + (c.out_lo - c.take_in) / c.speed, t + (c.out_hi - c.earliest) / c.speed
            cands = beat_times[(beat_times >= lo) & (beat_times <= hi)]
            if len(cands):
                best = float(cands[np.argmin(np.abs(cands - (t + planned)))])
        length = frames(best - t) if best is not None else frames(planned)
        length = max(frames(MIN_CLIP_S), min(length, frames(avail)))
        footage = length * c.speed
        out = c.take_in + footage
        end = c.shot_end if c.out_hi is None or c.keep else max(c.out_hi, c.take_out)
        if out > end + 1 / FPS:  # slide back into earlier footage of the same shot
            c.take_in = max(c.shot_start, end - footage)
            out = c.take_in + footage
        c.take_out = round(out, 3)
        c.take_in = round(c.take_in, 3)
        c.snapped = best is not None
        c.shift = round(length - planned, 3)
        t += length
    return clips


def set_pauses(clips: list[Clip], units: dict[str, list]) -> None:
    """How far each clip's edges may move for a beat: within the pause they are in, and off other clips' footage."""
    for c in clips:
        talk = units.get(c.take, [])
        others = [x for x in clips if x is not c and x.take == c.take]
        at_in = any(u.start + mo.EPS < c.take_in < u.end - mo.EPS for u in talk)
        ends = [u.end for u in talk if u.end <= c.take_in + mo.EPS] + [x.take_out for x in others
                                                                       if x.take_out <= c.take_in + mo.EPS]
        c.earliest = c.take_in if at_in else min(c.take_in, max([c.shot_start, c.take_in - LATE_S] + ends))
        if mo.inside(c.take_out, talk) or mo.inside(c.take_out, talk, hard=False):
            c.out_lo = c.take_out  # already over something: never make it worse
        else:
            heard = [u.end + 0.05 for u in talk if u.end <= c.take_out + mo.EPS]
            c.out_lo = min(c.take_out, max([c.take_out - EARLY_S, min(c.take_out, c.take_in + mo.GOOD_CLIP_S) - SLACK_S] + heard))
        nexts = [u.start - 0.05 for u in talk if u.start >= c.take_out - mo.EPS] + [x.take_in for x in others
                                                                                   if x.take_in >= c.take_out - mo.EPS]
        c.out_hi = max(c.take_out, min([c.shot_end, c.take_out + LATE_S] + nexts))


def clips_from_plan(plan: dict, run_dir: Path, before: Callable[[dict], float] = lambda slot: 0.0) -> list[Clip]:
    """Clips with the bounds of their whole shot, not just the window they start in: a clip may run on into
    the windows that continue its shot, and beat snapping may slide or stretch it within the shot. `before` says how
    long the opening title ahead of a clip is."""
    all_segs = load_segments(run_dir, include_junk=True)
    segs = {s.id: s for s in all_segs}
    bounds: dict[tuple[str, int], tuple[float, float]] = {}
    for s in all_segs:
        a, b = bounds.get((s.take, s.shot_index), (s.start, s.end))
        bounds[(s.take, s.shot_index)] = (min(a, s.start), max(b, s.end))
    out = []
    for ch in plan["chapters"]:
        for slot in ch["slots"]:
            seg = segs[slot["shot"]]
            start, end = bounds[(seg.take, seg.shot_index)]
            out.append(Clip(shot=slot["shot"], take=slot["take"], take_in=slot["take_in"], take_out=slot["take_out"],
                            shot_start=start, shot_end=end, keep=bool(slot.get("trimmed")), speed=slot.get("speed", 1), before=before(slot),
                            steady=(slot["take_in"], slot["take_out"]) if slot.get("steady") else None))
    sounds = load_audio(run_dir)
    set_pauses(out, mo.talk([{"take": s.take, "start": s.start, "audio": sounds.get(s.id)} for s in all_segs]))
    return out


@dataclass
class Original:
    """The videos a take was recorded as: where they are, and what ingest found out about each."""
    root: Path
    files: dict[str, MediaFile]


STEADY_SPARE_S = 1.5  # around a steadied clip: its movement starts and ends smoothly, and its edges can move to a beat


def steady_span(take_in: float, take_out: float, take_s: float) -> tuple[float, float]:
    """The seconds of a take that are steadied for a clip: from, how many. The preview's copy covers the same ones."""
    start = max(0.0, take_in - STEADY_SPARE_S)
    return round(start, 3), round(min(take_s, take_out + STEADY_SPARE_S) - start, 3)


def steady_filters(trf: Path) -> tuple[str, str]:
    """vid.stab's two passes: note how the camera moved, then move the picture against it, zoomed in just enough."""
    path = filter_path(trf)
    return (f"vidstabdetect=shakiness=6:accuracy=15:result={path}",
            f"vidstabtransform=input={path}:smoothing=20:optzoom=1:interpol=bicubic")


def canvas_filter(w: int, h: int, aspect: float | None = None) -> str:
    """Fit any clip on a w x h canvas; one of another shape (`aspect` unknown: maybe) sits on a blurred copy of itself."""
    if aspect and abs(aspect * h / w - 1) < 0.01:
        return f"scale={w}:{h}:force_original_aspect_ratio=increase:{TV},crop={w}:{h},setsar=1"
    sw, sh = w * 360 // h // 2 * 2, 360  # blurred small, so it looks the same and stays quick at any size
    return (
        f"split[fg][bg];"
        f"[bg]scale={sw}:{sh}:force_original_aspect_ratio=increase:{TV},crop={sw}:{sh},boxblur=10:2,"
        f"eq=brightness=-0.08,scale={w}:{h}[bgb];"
        f"[fg]scale={w}:{h}:force_original_aspect_ratio=decrease:{TV}[fgs];"
        f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )


def pieces(take: Take, start: float, length: float) -> list[tuple[str, float, float]]:
    """Which of a take's files hold these seconds: (file, from, seconds). Cameras split long recordings."""
    out = []
    for p in take.parts:
        a = max(start, p.offset)
        b = start + length if p is take.parts[-1] else min(start + length, p.offset + p.duration)
        if b - a > 0.5 / FPS:
            out.append((p.path, a - p.offset, b - a))
    return out


def render_clip(take: Take, original: Original | None, run_dir: Path, c: Clip, out: Path, w: int, h: int,
                encode: list[str], cfg: Config) -> None:
    """One clip, exactly as many frames long as the timeline says, from its original or else its proxy. The sound stays
    uncompressed until the final mix, so clips join without gaps."""
    n = round(c.length * FPS)
    args, chains, aspect = [], [], None
    start, length = c.take_in, c.take_out - c.take_in
    if c.steady:  # steadied as one piece, with a little to spare at both ends; the clip is cut from that
        start, length = steady_span(*c.steady, take.duration)
        start, length = min(start, c.take_in), max(start + length, c.take_out) - min(start, c.take_in)
    lead = c.take_in - start
    if original:
        parts = pieces(take, start, length)
        dw, dh = original.files[take.parts[0].path].display_size
    else:
        parts = [("", start, length)]
        v = next(s for s in ff.probe(run_dir / take.proxy)["streams"] if s["codec_type"] == "video") if c.frame else None
        dw, dh = (v["width"], v["height"]) if v else (None, None)
    if dw:
        aspect = dw / dh
    rate = FPS / c.speed  # slow motion shows the frames a fast recording has in between
    own_sound = c.speed == 1
    for i, (path, at, secs) in enumerate(parts):
        src = links.real(original.root / path) if original else run_dir / take.proxy
        spare = 0.2 if i == len(parts) - 1 else 0  # a few frames more than needed; trimmed below
        args += [*(DECODE if original else []), "-ss", f"{at:.3f}", "-t", f"{secs + spare:.3f}", "-i", src]
        m = original.files[path] if original else None
        grade = [x for x in (tonemap_filter(m.hdr) if m else None,) if x]
        lut = lut_for(m, cfg) if m else None
        if lut:
            grade.append(lut_filter(lut))
        if c.color:
            grade.append(lut_filter(c.color))
        chains.append(f"[{i}:v]{','.join([*grade, f'fps={rate:g}:start_time=0', 'setsar=1'])}[v{i}]")
        if own_sound:
            chains.append(f"[{i}:a]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo[a{i}]"
                          if not m or m.has_audio else f"anullsrc=r=48000:cl=stereo,atrim=0:{secs:.3f}[a{i}]")
    k = len(parts)
    if own_sound:
        chains.append("".join(f"[v{i}][a{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=1[cv][ca]")
    else:
        chains += ["".join(f"[v{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0[cv]", "anullsrc=r=48000:cl=stereo[ca]"]
    trf, look = out.with_suffix(".trf"), []
    try:
        if c.steady:
            seen, moved = steady_filters(trf)
            only = [x for x in chains if not x.startswith("anullsrc") and not x.endswith(tuple(f"[a{i}]" for i in range(k)))]
            only[-1] = "".join(f"[v{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0[cv]"
            ff.ffmpeg(*args, "-filter_complex", ";".join(only) + f";[cv]{seen}[v]", "-map", "[v]", "-f", "null", "-")
            look.append(moved)
        if lead > 0:
            look.append(f"trim=start_frame={round(lead * rate)}")
        if lead > 0 or not own_sound:
            look.append(f"setpts=(PTS-STARTPTS)/{c.speed:g}")
        if c.frame:
            cut, aspect = c.frame(dw, dh)
            look.append(cut)
        look.append(canvas_filter(w, h, aspect))
        picture = f"[cv]{','.join(look)}"
        if c.title:
            path, secs, cuts = c.title
            end = min(secs, n / FPS)
            args += ["-loop", "1", "-framerate", str(FPS), "-t", f"{end:.3f}", "-i", path]
            leaves = f"fade=out:st={max(0, end - TITLE_FADE_S):.3f}:d={TITLE_FADE_S}:alpha=1"
            if not cuts:
                picture += (f"[under];[{k}:v]format=rgba,fade=in:st=0:d={TITLE_FADE_S}:alpha=1,{leaves}[words];"
                            f"[under][words]overlay=eof_action=pass")
            else:  # the player draws the same (linesOf in desktop/src/player/film.ts)
                lines = list(zip(cuts, cuts[1:]))
                picture += f"[u0];[{k}:v]format=rgba,split={len(lines)}" + "".join(f"[p{i}]" for i in range(len(lines)))
                for i, (top, bottom) in enumerate(lines):
                    at = i * LINE_EVERY_S
                    y = f"{top}+{h * LINE_RISE:g}*pow(1-clip((t-{at:g})/{LINE_S:g},0,1),4)"
                    picture += (f";[p{i}]crop=iw:{bottom - top}:0:{top},fade=in:st={at:g}:d={LINE_FADE_S:g}:alpha=1,{leaves}[w{i}];"
                                f"[u{i}][w{i}]overlay=y='{y}':eof_action=pass" + (f"[u{i + 1}]" if i < len(lines) - 1 else ""))
        graph = (";".join(chains) + f";{picture},fps={FPS},tpad=stop_mode=clone:stop_duration=1,trim=end_frame={n},"
                 f"format=yuv420p,{BT709}[v];"
                 f"[ca]{f'atrim=start={lead:.4f},asetpts=PTS-STARTPTS,' if lead > 0 and own_sound else ''}"
                 f"apad=whole_len={n * 48000 // FPS},atrim=end_sample={n * 48000 // FPS}[a]")
        ff.ffmpeg(*args, "-filter_complex", graph, "-map", "[v]", "-map", "[a]", *encode, "-g", str(FPS * 2),
                  "-r", str(FPS), "-c:a", "pcm_s16le", out)
    finally:
        trf.unlink(missing_ok=True)


def render_opening(c: Clip, out: Path, w: int, h: int, encode: list[str]) -> None:
    """The opening title ahead of a clip, as one more piece of the film. It has no sound of its own."""
    n = round(c.before * FPS)
    ff.feed(c.opening(w, h, n), w, h, FPS, "-f", "lavfi", "-t", f"{n / FPS + 0.1:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex",
            f"[0:v]scale={TV},setsar=1,format=yuv420p,{BT709}[v];[1:a]atrim=end_sample={n * 48000 // FPS}[a]",
            "-map", "[v]", "-map", "[a]", *encode, "-g", str(FPS * 2), "-r", str(FPS), "-c:a", "pcm_s16le", out)


# Films are levelled to one loudness, so they play as loud as other videos on a phone or a TV (Apple's -16 LUFS,
# peaks kept under -1.5 dBTP). Two passes: measure the mix, then apply one fixed gain (linear), so the levelling
# doesn't pump.
TARGET_LUFS = -16.0
TARGET_TP = -1.5
TARGET_LRA = 11.0


def mix(video: Path, music: Path | None, out: Path, duration: float, natural: float, duck: bool,
        music_level: float = 0.3, duck_ratio: float = 8, level: bool = True, tag: tuple = ()) -> None:
    fade = max(0.0, duration - 2.0)
    music_chain = (f"[1:a]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{duration:.3f},"
                   f"volume={music_level}")
    natural_chain = f"[0:a]volume={natural}"
    if music is None:
        graph = f"{natural_chain}[pre]"
    elif duck:
        # key the ducking off the clips' sound at full level, so speech and laughter pull the music down
        # even when the natural level is set low
        graph = (f"[0:a]asplit[nraw][key];[nraw]volume={natural}[n];{music_chain}[m];"
                 f"[m][key]sidechaincompress=threshold=0.02:ratio={duck_ratio:g}:attack=20:release=500[md];"
                 f"[md][n]amix=inputs=2:normalize=0[pre]")
    else:
        graph = f"{natural_chain}[n];{music_chain}[m];[m][n]amix=inputs=2:normalize=0[pre]"
    inputs = ["-i", video, *(["-stream_loop", "-1", "-i", music] if music else [])]
    norm = f"loudnorm=I={TARGET_LUFS:g}:TP={TARGET_TP:g}:LRA={TARGET_LRA:g}"
    tail = f"afade=t=out:st={fade:.3f}:d=2"
    if level:
        got = ff.loudness(*inputs, "-filter_complex", f"{graph};[pre]{norm}:print_format=json[a]",
                          "-map", "[a]", "-t", f"{duration:.3f}", "-f", "null", "-")
        if got["input_i"] not in ("-inf", "inf") and float(got["input_i"]) > -70:
            tail = (f"{norm}:measured_I={got['input_i']}:measured_TP={got['input_tp']}:"
                    f"measured_LRA={got['input_lra']}:measured_thresh={got['input_thresh']}:"
                    f"offset={got['target_offset']}:linear=true,aresample=48000,{tail}")
    ff.ffmpeg(*inputs, "-filter_complex", f"{graph};[pre]{tail}[a]",
              "-map", "0:v", "-map", "[a]", "-c:v", "copy", *tag, "-c:a", "aac", "-b:a", "256k",
              "-t", f"{duration:.3f}", "-movflags", "+faststart", out)


def run_render(cfg: Config, plan_path: Path, music: Path | None, *, width: int = 1280, height: int = 720,
               natural: float = 1.0, duck: bool = True, snap: bool = True, music_level: float = 0.3,
               beat_times: np.ndarray | None = None, duck_ratio: float = 8,
               originals: dict[str, Original] | None = None, encode: list[str] | None = None,
               extras: list[dict] | None = None, fitted: list[Clip] | None = None) -> dict:
    """Render the plan over `music`, or with only its own sound (None, for clips that are `fitted`). Pass `beat_times` when the music's beats are known, `fitted` when the clips are on
    the beat already and the music was made to their length (engine.music.Music.lay),
    `originals` (by take) to cut from the original videos, `encode` for the ffmpeg video encoder arguments, and
    `extras` for what the person did to each clip, in order: Clip's color, title, frame and opening."""
    run_dir = cfg.run_dir
    plan = json.loads(read_text(plan_path))
    takes = {t.id: t for t in load_takes(run_dir)}
    clips = [replace(c) for c in fitted] if fitted else clips_from_plan(plan, run_dir)  # an opening's length comes with its picture, in extras
    for c, extra in zip(clips, extras or []):
        for k, v in extra.items():
            if not (fitted and k == "before"):  # it ends on a beat by now
                setattr(c, k, v)
    t0 = time.monotonic()
    planned_total = sum(c.before + c.length for c in clips)
    if fitted or not snap:
        beat_times = np.zeros(0)
    elif beat_times is None:
        beat_times, _ = beat_mod.track(music, cfg.beat_tracker, cfg.models_dir)
    if not fitted:
        fit_to_beats(clips, extend_beats(beat_times, float(ff.probe(music)["format"]["duration"]), planned_total + 30))
    total = sum(c.before + c.length for c in clips)
    logs.info("render: %d clips, %.1f min planned -> %.1f min on beats (%d beats, %d snapped, mean shift %.2fs)",
              len(clips), planned_total / 60, total / 60, len(beat_times), sum(c.snapped for c in clips),
              float(np.mean([abs(c.shift) for c in clips])) if clips else 0.0)

    out_dir = run_dir / "render" / plan_path.stem
    clip_dir = out_dir / "clips"
    shutil.rmtree(out_dir, ignore_errors=True)  # what an export that stopped left behind
    clip_dir.mkdir(parents=True)
    encode = encode or encoder_args(cfg.proxy_encoder)
    parts = len(clips) + sum(c.before > 0 for c in clips)
    steps = parts + max(1, len(clips) // 20)  # the mix at the end takes a little while too
    logs.progress("clips", 0, steps)
    pool = ThreadPoolExecutor(AT_ONCE)
    try:
        jobs = [pool.submit(render_clip, takes[c.take], (originals or {}).get(c.take), run_dir, c,
                            clip_dir / f"{i:04d}.mov", width, height, encode, cfg) for i, c in enumerate(clips, 1)]
        jobs += [pool.submit(render_opening, c, clip_dir / f"{i:04d}-opening.mov", width, height, encode)
                 for i, c in enumerate(clips, 1) if c.before]
        for n, job in enumerate(as_completed(jobs), 1):
            job.result()
            logs.progress("clips", n, steps)  # raises when the export is stopped
            if n % 25 == 0 or n == len(jobs):
                logs.info("  %d/%d clips cut", n, len(jobs))
    finally:
        pool.shutdown(cancel_futures=True)  # stopped or failed: the clips under way finish, no more start
    listing = out_dir / "clips.txt"
    names = [x for i, c in enumerate(clips, 1) for x in ([f"{i:04d}-opening.mov"] if c.before else []) + [f"{i:04d}.mov"]]
    listing.write_text("".join(f"file '{(clip_dir / x).resolve().as_posix()}'\n" for x in names), encoding="utf-8")
    logs.progress("mix", parts, steps)
    joined, tag = out_dir / "joined.mov", ("-tag:v", "hvc1") if "hvc1" in encode else ()
    ff.ffmpeg("-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", *tag, joined)
    shutil.rmtree(clip_dir)
    final = run_dir / "render" / f"{plan_path.stem}.mp4"
    done = out_dir / "film.mp4"  # the last export stays whole until this one is finished
    mix(joined, music, done, total, natural, duck, music_level, duck_ratio, tag=tag)
    logs.progress("mix", steps, steps)
    replace_file(done, final)
    shutil.rmtree(out_dir)

    real = float(ff.probe(final)["format"]["duration"])
    report = {"clips": len(clips), "planned_s": round(planned_total, 2), "fitted_s": round(total, 2),
              "rendered_s": round(real, 2), "snapped": sum(c.snapped for c in clips),
              "beats": int(len(beat_times)), "seconds": round(time.monotonic() - t0, 1),
              "timeline": [{f.name: getattr(c, f.name) for f in fields(c) if f.name not in ("frame", "opening")} for c in clips]}
    write_text(run_dir / "render" / f"{plan_path.stem}.report.json", json.dumps(report, indent=1))
    logs.info("rendered %.1f min in %.0fs", real / 60, report["seconds"])
    return report


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--plan", help="plan file (default: plan.json in the run folder)")
    p.add_argument("--music", required=True, help="one music track")
    p.add_argument("--natural", type=float, default=1.0, help="level of the clips' own sound (0-1, default 1)")
    p.add_argument("--music-level", type=float, default=0.3, help="level of the music (0-1, default 0.3)")
    p.add_argument("--no-duck", action="store_true", help="don't duck music under natural sound")
    p.add_argument("--no-snap", action="store_true", help="keep planned lengths, ignore beats")
    p.add_argument("--size", default="1280x720", help="canvas, e.g. 1280x720 or 1920x1080")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    w, h = (int(x) for x in a.size.lower().split("x"))
    plan_path = Path(a.plan) if a.plan else cfg.run_dir / "plan.json"
    run_render(cfg, plan_path, Path(a.music), width=w, height=h, natural=a.natural, duck=not a.no_duck, music_level=a.music_level,
               snap=not a.no_snap)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
