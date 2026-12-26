"""Quiet logging.

Console output is counts, timings and error *types* only. Anything that
describes footage (descriptions, transcripts, names, model output, plan
reasons) goes through content(), which writes only when --local-debug is set,
and then only to <run_dir>/debug.log. It never leaves the computer.
"""

from __future__ import annotations

import argparse
import functools
import logging
import sys
import traceback
from pathlib import Path

_log = logging.getLogger("spike")
_content = logging.getLogger("spike.content")
_content.propagate = False
_debug_path: Path | None = None


def setup(run_dir: Path | None = None, local_debug: bool = False, verbose: bool = False) -> None:
    global _debug_path
    _log.handlers.clear()
    _content.handlers.clear()
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
    _log.addHandler(console)
    _log.setLevel(logging.DEBUG if verbose else logging.INFO)
    _content.setLevel(logging.CRITICAL + 1)
    _debug_path = None
    if local_debug and run_dir is not None:
        run_dir.mkdir(parents=True, exist_ok=True)
        _debug_path = run_dir / "debug.log"
        fh = logging.FileHandler(_debug_path, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        _content.addHandler(fh)
        _content.setLevel(logging.DEBUG)
        _log.info("local debug log enabled (content goes to the run folder only)")


class Stopped(Exception):
    """Raised inside a stage when whoever runs it asked it to stop (pause or cancel)."""


_progress_hook = None


def set_progress_hook(fn) -> None:
    """fn(stage, done, total) is called as stages make progress; done and total are None for a bare
    check. It may raise Stopped to end the stage early (caches keep what was finished)."""
    global _progress_hook
    _progress_hook = fn


def progress(stage: str, done: int | None = None, total: int | None = None) -> None:
    """Report progress, or with no counts just give the runner a chance to stop the stage."""
    if _progress_hook is not None:
        _progress_hook(stage, done, total)


def info(msg: str, *args) -> None:
    """Counts, timings, stage names. Never footage content."""
    _log.info(msg, *args)


def warn(msg: str, *args) -> None:
    _log.warning(msg, *args)


def content(msg: str, *args) -> None:
    """Footage-derived text. Dropped unless --local-debug; then file only."""
    _content.debug(msg, *args)


def add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", help="path to local.toml (default ./local.toml or $SIMPLECUT_CONFIG)")
    p.add_argument(
        "--local-debug",
        action="store_true",
        help="write content-bearing debug output to <run>/debug.log (never printed)",
    )
    p.add_argument("-v", "--verbose", action="store_true")


def quiet_main(fn):
    """Run a CLI main so a crash prints only the exception type and location.

    Exception messages can quote model output or file names, so the message
    and full traceback go to the debug file only.
    """

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except KeyboardInterrupt:
            print("interrupted", file=sys.stderr)
            return 130
        except SystemExit:
            raise
        except BaseException as e:  # noqa: BLE001
            tb = traceback.extract_tb(e.__traceback__)
            where = f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "?"
            print(f"error: {type(e).__name__} at {where}", file=sys.stderr)
            if _debug_path is not None:
                content("crash:\n%s", "".join(traceback.format_exception(e)))
                print("details in the run folder's debug.log", file=sys.stderr)
            else:
                print("rerun with --local-debug for details in the run folder", file=sys.stderr)
            return 1

    return wrapper
