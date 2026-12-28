"""Writing files another part of SimpleCut may be reading at that moment: they see the old one or the new one, whole."""

from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from spike.system import WINDOWS, replace_file


@contextmanager
def writing(path: Path):
    """Like `path.open("w", encoding="utf-8")`, but the file appears under its name only once it's complete."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            yield f
        replace_file(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_text(path: Path, text: str) -> None:
    with writing(path) as f:
        f.write(text)


def read_text(path: Path) -> str:
    """A file written like that. Windows refuses to open one at the very moment it is replaced."""
    for _ in range(20 if WINDOWS else 0):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            time.sleep(0.01)
    return path.read_text(encoding="utf-8")
