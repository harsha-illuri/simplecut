"""Stand-in downloads for the app's UI tests: SIMPLECUT_MODELS_FAKE=1 swaps every model for a few made-up megabytes
that arrive slowly, and llama.cpp for a server that is never started. Nothing touches the internet."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import replace
from pathlib import Path

import httpx

from spike import models

from engine import llama as real

MB = 1_000_000
PIECE = bytes(range(256)) * 400


def _body(name: str, size: int) -> bytes:
    seed = hashlib.sha256(name.encode()).digest()
    return (seed + PIECE * (size // len(PIECE) + 1))[:size]


class _Slow(httpx.SyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    def __iter__(self):
        for i in range(0, len(self.data), 200_000):
            time.sleep(0.05)
            yield self.data[i:i + 200_000]


def _serve(req: httpx.Request) -> httpx.Response:
    _, name, size = req.url.path.split("/")
    data = _body(name, int(size))
    start = int(req.headers.get("range", "bytes=0-")[6:-1])
    return httpx.Response(206 if start else 200, stream=_Slow(data[start:]))


def _small(m: models.Model, size: int) -> models.Model:
    name = f"{m.id}.bin"
    data = _body(name, size)
    return replace(m, files=(models.File(name, f"https://models.test/{name}/{size}", size, hashlib.sha256(data).hexdigest()),))


class FakeLlama(real.Llama):
    def newer(self):
        self.looked()
        return None if self.build else real.Release("v9.9.9", "b99999", "https://models.test/llama", 1, "0" * 64)

    def fetch(self, rel, tick=lambda n: None):
        (self.dir / rel.build).mkdir(parents=True, exist_ok=True)
        (self.dir / rel.build / real.SERVER).touch()

    def look(self, model_id, *, build=None, tick=lambda: None):
        time.sleep(0.5)
        return 1.0


def draw(scene: dict, seed: int, out: Path, tick) -> None:
    """A picture with the plain background and the things at its edges that the painter is asked for."""
    import cv2
    import numpy as np
    for _ in range(8):
        time.sleep(0.1)
        tick()
    rng = np.random.default_rng(seed)
    im = np.full((928, 1664, 3), rng.integers(40, 120, 3), np.uint8)
    for x in (120, 1540):
        cv2.circle(im, (x, 780), 110, tuple(int(v) for v in rng.integers(150, 255, 3)), -1, cv2.LINE_AA)
    cv2.imencode(".png", im)[1].tofile(out)  # not imwrite: accents (engine/painter.py)


def llama(models_dir: Path) -> FakeLlama:
    if models.transport is None:
        models.transport = httpx.MockTransport(_serve)
        models.HELPERS = tuple(_small(m, MB) for m in models.HELPERS if not m.unpack)
        models.PAINTER = _small(models.PAINTER, 3 * MB)
        models.VISION = tuple(_small(m, (4 + 2 * i) * MB) for i, m in enumerate(models.VISION))
        models._earlier = lambda model_id: None  # this computer's real models don't count
        gb = os.environ.get("SIMPLECUT_MEMORY_FAKE")
        if gb:
            real.memory = lambda: int(gb) * 2**30
    return FakeLlama(models_dir)
