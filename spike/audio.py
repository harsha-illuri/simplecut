"""Stage 2b: listen to each take: sound events and speech, per segment.

    uv run python -m spike.audio [--config local.toml] [--whisper small|none] [--local-debug]

Reads takes.json, shots.jsonl and the proxies' sound (needs `uv sync --extra audio`).
Writes audio.jsonl in the run folder, one line per kept segment:

    {"id", "loudness_db", "events": [{"tag", "start", "end", "score"}],
     "speech": [{"start", "end", "text"}], "voice": [{"start", "end"}], "language"}

with times in seconds from the start of the segment. The planner reads it next
to the catalogue: laughter, singing or a child's voice marks a real moment, and
its times tell the planner where to put in and out points.

- Sound events: AST (Audio Spectrogram Transformer, AudioSet's 527 classes),
  slid along the take in 2 s windows every second, then grouped into tags
  such as laughter, singing, cheering, crying, child_voice, waves and music.
- Speech: faster-whisper with voice-activity filtering, so music and wind
  aren't turned into words, in the --languages given (default English).
  Speech it can't transcribe confidently in them stays a "speech" event.
  One entry per sentence, or per stretch between pauses.
- Voice: when anyone is speaking, in any language (the same voice-activity
  model), so cuts can stay out of speech nobody transcribed.

Both run locally; only their weights are downloaded once. Results are cached
per take. Console output: counts and timings only. Events and transcripts go
to audio.jsonl, and to debug.log with --local-debug.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path
from typing import Callable

import numpy as np

from spike.files import read_text, write_text, writing
from spike import ff, logs
from spike.config import Config, load_config
from spike.ingest import load_takes
from spike.shots import load_segments
from spike.system import WINDOWS

AUDIO_VERSION = 3
SR = 16000
WINDOW_S = 2.0
HOP_S = 1.0

# Our tags, from AudioSet class names. A tag's score is the highest of its classes.
TAGS: dict[str, list[str]] = {
    "laughter": ["Laughter", "Baby laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle"],
    "singing": ["Singing", "Child singing", "Choir", "Male singing", "Female singing", "Chant"],
    "cheering": ["Cheering", "Applause", "Clapping", "Whoop", "Crowd"],
    "crying": ["Crying, sobbing", "Baby cry, infant cry", "Whimper"],
    "child_voice": ["Child speech, kid speaking", "Babbling", "Children shouting"],
    "speech": ["Speech", "Conversation", "Narration, monologue"],
    "music": ["Music"],
    "waves": ["Ocean", "Waves, surf"],
    "water": ["Water", "Splash, splatter", "Stream", "Waterfall"],
    "wind": ["Wind", "Wind noise (microphone)"],
    "vehicle": ["Vehicle", "Car", "Train", "Rail transport", "Bus", "Motor vehicle (road)"],
    "birds": ["Bird", "Bird vocalization, bird call, bird song"],
}
THRESHOLDS: dict[str, float] = {
    "laughter": 0.15, "singing": 0.2, "cheering": 0.2, "crying": 0.2, "child_voice": 0.2, "speech": 0.4,
    "music": 0.3, "waves": 0.3, "water": 0.3, "wind": 0.4, "vehicle": 0.3, "birds": 0.3,
}
TAG_NAMES = list(TAGS)

Tagger = Callable[[list[np.ndarray]], np.ndarray]  # windows -> (n_windows, n_tags) scores
Transcriber = Callable[[np.ndarray], tuple[list[dict], str | None]]  # audio -> (speech parts, language)


# --- models --------------------------------------------------------------------

class ASTTagger:
    MODEL = "MIT/ast-finetuned-audioset-10-10-0.4593"

    def __init__(self, device: str | None = None, batch: int = 16, models_dir: Path | None = None):
        from spike import gpu
        torch = gpu.torch(models_dir)
        from transformers import ASTFeatureExtractor, ASTForAudioClassification

        from spike.models import ensure

        self.torch = torch
        self.batch = batch
        self.device = device or ("mps" if torch.backends.mps.is_available() else gpu.device())
        files = ensure("sound", models_dir)  # from here on nothing asks Hugging Face
        self.fe = ASTFeatureExtractor.from_pretrained(files)
        self.model = ASTForAudioClassification.from_pretrained(files, use_safetensors=True).eval()
        self.model.to(self.device)
        labels = self.model.config.id2label
        self.index = {tag: [i for i, name in labels.items() if name in names] for tag, names in TAGS.items()}
        missing = [t for t, idx in self.index.items() if not idx]
        if missing:
            raise RuntimeError(f"AudioSet classes not found for tags: {missing}")

    @property
    def name(self) -> str:
        return self.MODEL

    def __call__(self, windows: list[np.ndarray]) -> np.ndarray:
        out = []
        for i in range(0, len(windows), self.batch):
            feats = self.fe(windows[i:i + self.batch], sampling_rate=SR, return_tensors="pt")["input_values"]
            with self.torch.no_grad():
                p = self.torch.sigmoid(self.model(feats.to(self.device)).logits).float().cpu().numpy()
            out.append(np.stack([p[:, idx].max(axis=1) for idx in self.index.values()], axis=1))
        return np.concatenate(out) if out else np.zeros((0, len(TAGS)), dtype=np.float32)


PAUSE_S = 0.5  # a silence this long between words ends a line, full stop or not


def sentences(words: list[tuple[float, float, str]]) -> list[dict]:
    """Timed words as one entry per sentence, or per stretch between pauses."""
    out: list[dict] = []
    open_ = False
    for a, b, w in words:
        if open_ and a - out[-1]["end"] < PAUSE_S:
            out[-1]["end"] = b
            out[-1]["text"] += w
        else:
            out.append({"start": a, "end": b, "text": w})
        open_ = not w.rstrip(" \"'”’)").endswith((".", "?", "!", "…", "。", "？", "！"))
    return [{"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "text": s["text"].strip()}
            for s in out if s["text"].strip()]


MIN_LOGPROB = -1.0  # whisper's average log-probability per line; below this it is usually guessing


class WhisperTranscriber:
    """Speech in the allowed languages only. Family speech often mixes languages, and Whisper then
    mislabels English (as Japanese, say) or writes noise in a language nobody spoke. So: detect; if the
    language isn't allowed or detection is unsure, transcribe again in the first allowed language; keep
    only lines Whisper is reasonably sure of. Dropped speech still shows up as a "speech" event."""

    def __init__(self, size: str = "small", languages: tuple[str, ...] = ("en",), models_dir: Path | None = None):
        from faster_whisper import WhisperModel

        from spike.models import ensure

        self.size = size
        self.languages = tuple(languages)
        # its libraries would find an NVIDIA card on Windows, and then miss the CUDA 12 files that are not in them
        self.model = WhisperModel(str(ensure("speech", models_dir)) if size == "small" else size, device="cpu" if WINDOWS else "auto", compute_type="int8")

    @property
    def name(self) -> str:
        return f"faster-whisper-{self.size}-{'+'.join(self.languages)}"

    def _run(self, audio: np.ndarray, language: str | None):
        parts, info = self.model.transcribe(audio, vad_filter=True, beam_size=5, language=language,
                                            condition_on_previous_text=False, word_timestamps=True)
        return list(parts), info

    def __call__(self, audio: np.ndarray) -> tuple[list[dict], str | None]:
        parts, info = self._run(audio, None)
        language = info.language
        if language not in self.languages or info.language_probability < 0.5:
            language = self.languages[0]
            parts, info = self._run(audio, language)
        out: list[dict] = []
        for p in parts:
            if p.text.strip() and p.no_speech_prob < 0.6 and p.avg_logprob >= MIN_LOGPROB:
                out += sentences([(w.start, w.end, w.word) for w in getattr(p, "words", None) or []] or [(p.start, p.end, p.text)])
        return out, (language if out else None)

    def voice(self, audio: np.ndarray) -> list[dict]:
        """When anyone speaks, in any language."""
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        opts = VadOptions(min_silence_duration_ms=300, speech_pad_ms=50)
        return [{"start": round(s["start"] / SR, 2), "end": round(s["end"] / SR, 2)}
                for s in get_speech_timestamps(audio, opts)]


# --- signal --------------------------------------------------------------------

def windows_of(audio: np.ndarray) -> tuple[list[np.ndarray], np.ndarray]:
    """2 s windows every second; returns the windows and their centres in seconds."""
    w, h = int(WINDOW_S * SR), int(HOP_S * SR)
    if len(audio) == 0:
        return [], np.zeros(0)
    starts = list(range(0, max(1, len(audio) - w + h), h)) or [0]
    wins = [audio[s:s + w] if len(audio[s:s + w]) == w else np.pad(audio[s:s + w], (0, w - len(audio[s:s + w])))
            for s in starts]
    centres = np.array([s / SR + WINDOW_S / 2 for s in starts])
    return wins, centres


def events_from_scores(scores: np.ndarray, centres: np.ndarray, duration: float) -> list[dict]:
    """Runs of windows above a tag's threshold become one event each, with the run's top score."""
    events = []
    for k, tag in enumerate(TAG_NAMES):
        above = scores[:, k] >= THRESHOLDS[tag] if len(scores) else np.zeros(0, bool)
        i = 0
        while i < len(above):
            if not above[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(above) and above[j + 1]:
                j += 1
            events.append({"tag": tag, "start": round(max(0.0, centres[i] - HOP_S / 2), 2),
                           "end": round(min(duration, centres[j] + HOP_S / 2), 2),
                           "score": round(float(scores[i:j + 1, k].max()), 3)})
            i = j + 1
    return sorted(events, key=lambda e: (e["start"], e["tag"]))


def loudness_db(audio: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(audio)))) if len(audio) else 0.0
    return round(20 * np.log10(max(rms, 1e-6)), 1)


def clip_to(items: list[dict], start: float, end: float) -> list[dict]:
    """Items (take times) that overlap [start, end], as times within that span."""
    out = []
    for it in items:
        a, b = max(it["start"], start), min(it["end"], end)
        if b - a > 0.05:
            out.append({**it, "start": round(a - start, 2), "end": round(b - start, 2)})
    return out


# --- stage ---------------------------------------------------------------------

def take_key(take, tagger_name: str, transcriber_name: str) -> str:
    raw = f"{AUDIO_VERSION}|{take.key}|{tagger_name}|{transcriber_name}|{WINDOW_S}|{HOP_S}|{sorted(THRESHOLDS.items())}"
    return hashlib.sha1(raw.encode()).hexdigest()[:20]


def run_audio(cfg: Config, tagger: Tagger | None = None, transcriber: Transcriber | None = None,
              whisper: str = "small", languages: tuple[str, ...] = ("en",)) -> list[dict]:
    run_dir = cfg.run_dir
    takes = {t.id: t for t in load_takes(run_dir)}
    segments = load_segments(run_dir)
    cache_dir = run_dir / "cache" / "audio"
    cache_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    tagger_name = getattr(tagger, "name", "custom-tagger") if tagger else ASTTagger.MODEL
    transcriber_name = (getattr(transcriber, "name", "custom-transcriber") if transcriber
                        else "none" if whisper == "none" else f"faster-whisper-{whisper}-{'+'.join(languages)}")
    wanted = sorted({s.take for s in segments})
    keys = {tid: take_key(takes[tid], tagger_name, transcriber_name) for tid in wanted}
    todo = [tid for tid in wanted if not (cache_dir / f"{keys[tid]}.json").exists()]
    logs.info("audio: %d takes, %d cached, %d to listen to", len(wanted), len(wanted) - len(todo), len(todo))
    if todo and tagger is None:
        tagger = ASTTagger(models_dir=cfg.models_dir)
    if todo and transcriber is None and whisper != "none":
        transcriber = WhisperTranscriber(whisper, languages, cfg.models_dir)

    for n, tid in enumerate(todo, 1):
        logs.progress("audio", n - 1, len(todo))
        take = takes[tid]
        audio = ff.read_audio(run_dir / take.proxy, sr=SR)
        duration = len(audio) / SR
        wins, centres = windows_of(audio)
        events = events_from_scores(tagger(wins), centres, duration) if wins else []
        speech, language = transcriber(audio) if (transcriber and len(audio)) else ([], None)
        voice = transcriber.voice(audio) if len(audio) and hasattr(transcriber, "voice") else None
        # per-second loudness, so each segment gets its own
        sec = [loudness_db(audio[i * SR:(i + 1) * SR]) for i in range(int(np.ceil(duration)))]
        write_text(cache_dir / f"{keys[tid]}.json", json.dumps(
            {"take": tid, "duration": duration, "events": events, "speech": speech, "voice": voice,
             "language": language, "loudness": sec}))
        if n % 10 == 0 or n == len(todo):
            logs.info("  %d/%d takes, %.0fs so far", n, len(todo), time.monotonic() - t0)

    per_take = {tid: json.loads(read_text(cache_dir / f"{keys[tid]}.json")) for tid in wanted}
    records = []
    for seg in segments:
        d = per_take[seg.take]
        loud = d["loudness"][int(seg.start):max(int(seg.start) + 1, int(np.ceil(seg.end)))]
        rec = {"id": seg.id, "loudness_db": round(float(np.mean(loud)), 1) if loud else None,
               "events": clip_to(d["events"], seg.start, seg.end),
               "speech": clip_to(d["speech"], seg.start, seg.end), "language": d["language"]}
        if d.get("voice") is not None:
            rec["voice"] = clip_to(d["voice"], seg.start, seg.end)
        records.append(rec)
        logs.content("audio %s: %s", seg.id, json.dumps({k: rec[k] for k in ("events", "speech")}))
    with writing(run_dir / "audio.jsonl") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    with_tag = Counter(tag for r in records for tag in {e["tag"] for e in r["events"]})
    logs.info("audio: %d segments in %.0fs; segments with %s; speech in %d",
              len(records), time.monotonic() - t0,
              ", ".join(f"{t} {with_tag[t]}" for t in TAG_NAMES if with_tag[t]) or "no events",
              sum(1 for r in records if r["speech"]))
    return records


def load_audio(run_dir: Path) -> dict[str, dict]:
    path = run_dir / "audio.jsonl"
    if not path.exists():
        return {}
    return {r["id"]: r for r in (json.loads(l) for l in read_text(path).splitlines() if l.strip())}


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    p.add_argument("--whisper", default="small", help="faster-whisper size (tiny, base, small, medium, "
                                                      "large-v3) or none to skip speech (default small)")
    p.add_argument("--languages", default="en",
                   help="languages to transcribe, comma-separated Whisper codes (default en); speech in "
                        "others is kept only as a speech event")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    run_audio(cfg, whisper=a.whisper, languages=tuple(x.strip() for x in a.languages.split(",") if x.strip()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
