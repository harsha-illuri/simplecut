"""Music: what a track is like, which tracks go under which chapters, and the music bed render mixes in.

  analyse()      tempo (from the beat tracker), loudness, and a mood: upbeat, warm or calm
  read_tags()    title, artist and license from the file's tags or a license file beside it
  suggest()      one track that outlasts the film, or a track per run of chapters, matched to the tone
  extent()       where a track starts to fade away, and where its sound is really over
  pieces()       where each track plays in the film, and from where in the track; a track that's too short plays again
  build_bed()    the pieces joined with crossfades into one track as long as the film
  bed_beats()    the beat grid of the bed, for snapping cuts

Music files are the user's own or royalty-free downloads; nothing is sent anywhere.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from spike.files import read_text
from spike import beats as beat_mod
from spike import ff

AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".aif", ".aiff", ".flac", ".ogg", ".opus"}
XFADE_S = 2.0
LAST_S = 20.0  # a track that plays again does so for at least this long: a few seconds more would sound like a mistake
LICENSE_RE = re.compile(r"\bCC0\b|\bCC[- ]BY(?:[- ](?:SA|NC|ND))*(?:[- ]\d\.\d)?|public domain", re.I)
# the story's tone -> moods that suit it, best first
TONE_MOODS = {"upbeat, warm": ["upbeat", "warm", "calm"], "sentimental": ["warm", "calm", "upbeat"],
              "calm": ["calm", "warm", "upbeat"]}


def find_tracks(paths: list[Path]) -> list[Path]:
    out = []
    for p in paths:
        if p.is_dir():
            out += sorted(f for f in p.rglob("*") if f.suffix.lower() in AUDIO_EXT and not f.name.startswith("."))
        elif p.suffix.lower() in AUDIO_EXT:
            out.append(p)
    return list(dict.fromkeys(out))


def read_tags(path: Path) -> dict:
    """Title, artist, duration and license. The license comes from the tags (copyright, comment, license) or
    from a LICENSE / *.txt file in the track's folder that names a Creative Commons license or the public domain."""
    info = ff.probe(path)
    tags = {k.lower(): str(v) for k, v in (info.get("format", {}).get("tags") or {}).items()}
    license = None
    for key in ("license", "copyright", "comment", "tcop", "description"):
        m = LICENSE_RE.search(tags.get(key, ""))
        if m:
            license = m.group(0)
            break
    if license is None:
        for f in sorted(path.parent.iterdir()):
            if f.is_file() and (f.suffix.lower() in (".txt", ".md") or f.stem.upper().startswith("LICEN")) \
                    and f.stat().st_size < 200_000:
                m = LICENSE_RE.search(read_text(f))
                if m:
                    license = m.group(0)
                    break
    norm = None
    if license:
        u = re.sub(r"[\s-]+", "-", license.upper())
        norm = ("CC0" if u == "CC0" else "Public domain" if u.startswith("PUBLIC") else
                re.sub(r"-(\d\.\d)$", r" \1", "CC BY" + u[5:]))
    return {"title": tags.get("title") or path.stem.replace("_", " ").replace("-", " ").strip(),
            "artist": tags.get("artist") or tags.get("album_artist") or "",
            "license": norm, "duration": float(info["format"]["duration"])}


def analyse(path: Path, tracker: str, models_dir: Path | None = None) -> dict:
    """Beats, tempo, loudness and mood."""
    beat_times, _ = beat_mod.track(path, tracker, models_dir)
    bpm = float(60 / np.median(np.diff(beat_times))) if len(beat_times) > 3 else 0.0
    while bpm > 160:  # trackers sometimes count eighth notes
        bpm /= 2
    signal = ff.read_audio(path, sr=11025)
    rms = float(np.sqrt(np.mean(signal ** 2))) if len(signal) else 0.0
    loud = 20 * np.log10(rms + 1e-9)  # dBFS
    return {"beats": [round(float(b), 3) for b in beat_times], "bpm": round(bpm, 1), "loudness": round(loud, 1),
            "mood": mood(bpm, loud), "extent": extent(signal, 11025)}


def extent(signal: np.ndarray, sr: int) -> tuple[float, float]:
    """(where the track starts to fade away for good, where its sound is over), in seconds. Many tracks end in a long
    fade and some seconds of silence; playing on into those leaves a hole in the film's music."""
    n, hop = len(signal), max(1, sr // 4)
    if n < sr * 2:
        return n / sr, n / sr
    power = np.concatenate([[0.0], np.cumsum(np.asarray(signal, np.float64) ** 2)])
    starts = np.arange(0, n - sr + 1, hop)  # one second each, four a second
    level = 10 * np.log10((power[starts + sr] - power[starts]) / sr + 1e-12)
    usual = float(np.median(level[level > -60])) if (level > -60).any() else -60.0
    after = lambda floor: (min(n, starts[np.nonzero(level > floor)[0][-1]] + sr) if (level > floor).any() else n) / sr
    over = after(max(usual - 35, -58))
    fades = after(usual - 9)
    return round(fades if fades > over / 2 else over, 2), round(over, 2)  # a long quiet part isn't an ending


def mood(bpm: float, loudness: float) -> str:
    """A rough label from tempo and level: good enough to match a track to the story's tone."""
    if bpm >= 108 and loudness > -20:
        return "upbeat"
    if bpm and bpm < 86 or loudness < -24:
        return "calm"
    return "warm"


def suggest(chapters: list[tuple[str, float]], tracks: list[dict], tone: str = "") -> tuple[dict, str]:
    """Settings for a film from the library: one track if one that suits the tone outlasts the film, otherwise a
    track per run of chapters (each track covering as many chapters as it lasts). Returns (settings, why)."""
    if not tracks:
        return {"mode": "one", "tracks": {}}, "Add music to the library to choose a track."
    moods = TONE_MOODS.get(tone, TONE_MOODS["upbeat, warm"])
    rank = {m: i for i, m in enumerate(moods)}
    ordered = sorted(tracks, key=lambda t: (rank.get(t.get("mood") or "", 9), -t["duration"], t["title"]))
    runtime = sum(s for _, s in chapters)
    top = rank.get(ordered[0].get("mood") or "", 9)
    best = [t for t in ordered if rank.get(t.get("mood") or "", 9) == top]
    long_enough = [t for t in best if t["duration"] >= runtime * 1.02]  # cuts move onto beats: a film ends up a little longer
    label = ordered[0].get("mood") or "suitable"
    if long_enough:
        t = long_enough[-1]  # the shortest that still covers the film
        return ({"mode": "one", "tracks": {"*": t["id"]}},
                f"{t['title']} runs {_mmss(t['duration'])}, "
                + ("longer than the film" if t["duration"] > runtime + 5 else "about as long as the film")
                + ", so it plays throughout.")
    if len(tracks) == 1:
        t = tracks[0]
        return ({"mode": "one", "tracks": {"*": t["id"]}},
                f"{t['title']} is shorter than the film, so it repeats. Add more music to vary it by chapter.")
    out, current, left, used = {}, None, 0.0, []
    for name, secs in chapters:
        if current is None or left < secs * 0.8:
            pool = [t for t in ordered if t["id"] not in used] or ordered
            current = next((t for t in pool if t["duration"] >= secs), pool[0])
            used.append(current["id"])
            left = current["duration"]
        out[name] = current["id"]
        left -= secs
    longest = max((t["duration"] for t in best), default=0)
    why = (f"The film runs {_mmss(runtime)} and no single {label} track is longer than {_mmss(longest)}, so I matched "
           f"a track to each chapter, with crossfades between them.")
    return {"mode": "chapters", "tracks": out}, why


def _mmss(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"


def passes(length: float, fades: float, over: float, last: bool, end_on_music: bool = False, xfade: float = XFADE_S
           ) -> list[tuple[float, float]]:
    """How a track fills `length` seconds: [(from where in the track, how long)]. One that's too short plays again,
    crossfading before it fades away. The film's last pass may use the track's own ending, and with end_on_music it does."""
    again = max(fades - xfade, fades / 2, 1.0)
    full, least = (over if last else again), min(LAST_S, again / 2)
    out, left = [], length
    while left > full + 0.02:
        take = min(again, left - least)
        out.append((0.0, take))
        left -= take
    return [*out, (max(0.0, over - left) if last and end_on_music else 0.0, left)]


def pieces(chapters: list[tuple[str, float]], settings: dict, tracks: dict[str, dict], end_on_music: bool = False,
           xfade: float = XFADE_S) -> list[dict]:
    """Where each track plays: [{track, chapters, at, length, offset}], consecutive chapters on one track joined. They
    cover the whole film: a track too short for its part is there more than once. With end_on_music the last piece starts
    far enough into its track that the track's own ending is the film's."""
    runs: list[dict] = []
    for name, secs in chapters:
        tid = settings["tracks"].get("*") if settings.get("mode") == "one" else settings["tracks"].get(name)
        if tid not in tracks:
            tid = None
        if runs and runs[-1]["track"] == tid:
            runs[-1]["length"] += secs
            runs[-1]["chapters"].append(name)
        else:
            runs.append({"track": tid, "chapters": [name], "length": secs})
    out, at = [], 0.0
    for i, r in enumerate(runs):
        if r["track"] and r["length"] > 0:
            t, start = tracks[r["track"]], at
            for offset, length in passes(r["length"], t.get("fades", t["duration"]), t.get("over", t["duration"]), i == len(runs) - 1, end_on_music, xfade):
                out.append({"track": r["track"], "chapters": r["chapters"], "at": round(start, 3), "length": round(length, 3), "offset": round(offset, 3)})
                start += length
        at += r["length"]
    return out


def build_bed(pieces_: list[dict], paths: dict[str, Path], out: Path, length: float, xfade: float = XFADE_S) -> None:
    """The film's music as one stereo 48 kHz WAV, `length` seconds long: every piece where it plays, each running on
    while the next one fades in over it, and silence where a chapter has no music."""
    args: list = []
    graph = []
    for i, p in enumerate(pieces_):
        args += ["-i", paths[p["track"]]]
        ends = p["at"] + p["length"]
        on = xfade if ends < length - 0.05 else 0.0
        graph.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,"
                     f"atrim=start={p['offset']:.3f}:end={p['offset'] + p['length'] + on:.3f},asetpts=PTS-STARTPTS"
                     + (f",afade=t=in:d={xfade:.3f}" if p["at"] > 0 and xfade else "")
                     + (f",afade=t=out:st={p['length']:.3f}:d={on:.3f}" if on else "")
                     + f",adelay={round(p['at'] * 1000)}:all=1[p{i}]")
    # the silence after the last piece has an end of its own: with an endless apad, a busy PC's ffmpeg sometimes ran past
    # atrim and wrote until the disk was full
    graph.append("".join(f"[p{i}]" for i in range(len(pieces_)))
                 + f"amix=inputs={len(pieces_)}:normalize=0:duration=longest,apad=whole_dur={length:.3f},atrim=end={length:.3f}[bed]")
    ff.ffmpeg(*args, "-filter_complex", ";".join(graph), "-map", "[bed]", "-ar", "48000", "-c:a", "pcm_s16le", out)


def bed_beats(pieces_: list[dict], beats_by_track: dict[str, list[float]], beyond: float = 0.0) -> np.ndarray:
    """The music's beats: each piece's, moved to where it plays. `beyond`: how far past the last piece they go on."""
    out = []
    for i, p in enumerate(pieces_):
        b = np.asarray(beats_by_track.get(p["track"], []), float)
        inside = b[(b >= p["offset"]) & (b < p["offset"] + p["length"] + (beyond if i == len(pieces_) - 1 else 0))]
        out.append(inside - p["offset"] + p["at"])
    return np.concatenate(out) if out else np.zeros(0)
