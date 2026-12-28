"""PyTorch, and whether it can use an NVIDIA card. The PyTorch that comes with the app for Windows works on the
processor only; with such a card, SimpleCut also downloads the one made for it (NVIDIA in spike/models.py)."""

from __future__ import annotations

import functools
import sys
from pathlib import Path

from spike import logs, models
from spike.config import default_models_dir


def torch(models_dir: Path | None = None):
    """`import torch`, the NVIDIA one when it's here. Import what builds on it after this. Once one is loaded, a
    download that finishes later is used from the next start on."""
    if "torch" not in sys.modules and models.NVIDIA in models.HELPERS:
        if d := models.folder(models_dir or default_models_dir(), models.NVIDIA):
            sys.path.insert(0, str(d / models.NVIDIA.files[0].sha256[:12]))
    import torch
    return torch


@functools.cache
def device() -> str:
    """"cuda" when a card is there and really works: PyTorch also lists ones too old for it."""
    t = torch()
    try:
        if t.cuda.is_available() and float((t.ones(8, device="cuda") * 2).sum()) == 16:
            return "cuda"
    except RuntimeError as e:
        logs.info("the graphics card can't be used (%s)", type(e).__name__)
    return "cpu"
