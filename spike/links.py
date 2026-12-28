"""Links from an event's sources folder to the person's own videos.

On a Mac they are symbolic links. Windows lets only administrators and developers make those, and its other kinds
can't reach a file on another drive, so there a link is a small text file that holds the real path:
sources/DCIM/GX010042.MP4.simplecut-link. Everything else says sources/DCIM/GX010042.MP4 on both, and asks `real`
before it opens the file.
"""

from __future__ import annotations

from pathlib import Path

from spike.system import WINDOWS

ENDING = ".simplecut-link"


def _note(at: Path) -> Path:
    return at.with_name(at.name + ENDING)


def is_link(at: Path) -> bool:
    return _note(at).is_file() if WINDOWS else at.is_symlink()


def link(at: Path, target: Path) -> None:
    """A new link; there must not be one already."""
    if WINDOWS:
        with _note(at).open("x", encoding="utf-8") as f:
            f.write(str(target))
    else:
        at.symlink_to(target, target_is_directory=target.is_dir())


def unlink(at: Path) -> None:
    """Remove the link if there is one. What it points to stays."""
    if WINDOWS:
        _note(at).unlink(missing_ok=True)
    elif at.is_symlink():
        at.unlink()


def real(path: Path) -> Path:
    """The file to open for a path that may go through a link."""
    if not WINDOWS or path.exists():
        return path
    for p in (path, *path.parents):
        try:
            return Path(_note(p).read_text(encoding="utf-8")) / path.relative_to(p)
        except (OSError, ValueError):  # no link here (a drive has no name to add an ending to)
            continue
    return path


def name_of(note: Path) -> Path | None:
    """The path a link's own file on Windows stands for, or None for any other file."""
    return note.with_name(note.name[:-len(ENDING)]) if WINDOWS and note.name.endswith(ENDING) else None
