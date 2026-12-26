"""Beat tracking: Beat This (ml extra) or a small onset-based fallback."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from spike import ff

SR = 22050
HOP = 256


def beats_beat_this(path: Path, models_dir: Path | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Beats and downbeats in seconds. Downloads the Beat This checkpoint on first use."""
    import torch
    from beat_this.inference import Audio2Beats

    from spike.models import by_id, ensure
    checkpoint = ensure("beats", models_dir) / by_id("beats").files[0].name
    device = "cuda" if torch.cuda.is_available() else "cpu"
    signal = ff.read_audio(path, sr=SR)
    a2b = Audio2Beats(checkpoint_path=str(checkpoint), device=device, dbn=False)
    beats, downbeats = a2b(signal, SR)
    return np.asarray(beats, float), np.asarray(downbeats, float)


def onset_envelope(signal: np.ndarray) -> np.ndarray:
    n = len(signal) // HOP
    if n < 4:
        return np.zeros(0)
    frames = signal[: n * HOP].reshape(n, HOP)
    energy = np.log1p(100 * (frames**2).mean(axis=1))
    flux = np.maximum(0, np.diff(energy, prepend=energy[0]))
    return flux / (flux.max() or 1)


def beats_onset(path: Path, bpm_range: tuple[float, float] = (60, 180)) -> tuple[np.ndarray, np.ndarray]:
    """Tempo from the autocorrelation of an energy-flux envelope, phase from its peaks.

    Good enough for steady music and the click-track fixture; use Beat This for real songs.
    """
    signal = ff.read_audio(path, sr=SR)
    env = onset_envelope(signal)
    if len(env) < 8:
        return np.zeros(0), np.zeros(0)
    fps = SR / HOP
    env0 = env - env.mean()
    ac = np.correlate(env0, env0, "full")[len(env0) - 1 :]
    lo, hi = int(fps * 60 / bpm_range[1]), int(fps * 60 / bpm_range[0])
    lags = np.arange(lo, hi + 1)
    # Log-Gaussian tempo prior around 120 BPM resolves half/double-tempo ties.
    prior = np.exp(-0.5 * (np.log2((60 * fps / lags) / 120.0) / 0.9) ** 2)
    lag = lo + int(np.argmax(np.maximum(ac[lo : hi + 1], 0) * prior))
    # Refine the period with a sub-frame parabola fit.
    if lo < lag < hi:
        y0, y1, y2 = ac[lag - 1], ac[lag], ac[lag + 1]
        denom = y0 - 2 * y1 + y2
        period = lag + (0.5 * (y0 - y2) / denom if denom else 0.0)
    else:
        period = float(lag)
    last = len(env) - 1
    phases = [env[np.minimum(np.round(np.arange(p, len(env), period)).astype(int), last)].sum()
              for p in np.arange(0, period, 1.0)]
    phase = float(np.argmax(phases))
    frames = np.arange(phase, len(env), period)
    # Onsets rise just before the energy frame; nudge each beat to the local peak.
    beats = []
    for f in frames:
        i = int(round(f))
        a, b = max(0, i - 2), min(len(env), i + 3)
        beats.append((a + int(np.argmax(env[a:b]))) / fps)
    beats = np.unique(np.maximum(np.array(beats) - HOP / SR / 2, 0.0))
    return beats, beats[::4]


def track(path: Path, method: str, models_dir: Path | None = None) -> tuple[np.ndarray, np.ndarray]:
    if method == "beat_this":
        return beats_beat_this(path, models_dir)
    if method == "onset":
        return beats_onset(path)
    raise ValueError(f"unknown beat tracker {method!r}")
