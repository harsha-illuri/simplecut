"""Writing files another part of SimpleCut may be reading at that moment: they see the old one or the new one, whole."""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def writing(path: Path):
    """Like `path.open("w")`, but the file appears under its name only once it's complete."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with tmp.open("w") as f:
            yield f
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_text(path: Path, text: str) -> None:
    with writing(path) as f:
        f.write(text)
