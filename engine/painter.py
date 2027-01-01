"""Paints the picture behind a title from what a film shows, on this computer: Z-Image Turbo, run by stable-diffusion.cpp.

It's a download of its own that nobody has to have (models.PAINTER); without it, titles take one of the pictures that come
with SimpleCut. The program runs for one picture and ends, so nothing stays in memory. A picture takes about a minute on a
recent Mac: painted at 1664x928, made 4K by Real-ESRGAN, and cut into pieces that move (engine/openings/pieces.py).
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Callable

from spike import logs, models, system
from spike.system import MAC, WINDOWS, nvidia_free, replace_file

from engine import llama, openings

W, H, STEPS = 1664, 928, 8
LONGEST_S = 900.0
OLDEST_MACOS = 26  # what the program is made for
# A PC's card has memory of its own, and Windows lets programs ask for more than there is: painting then takes many minutes
# instead of seconds, for the other program too. So it paints in little memory (a second or two slower on an empty card) and waits
# for that much: Ollama lets go of the model that thought of the titles five minutes after its last work.
CARD_GB = 3
CARD_ROOM = 5_000_000_000  # what painting in that takes, with what Windows and the driver add
WAIT_S = 400.0
KEEP = 60  # pictures no film uses, for choosing again

STYLES = {
    "painted": "Modern flat gouache illustration, like a mid-century travel poster and a contemporary picture book. Bold simplified flat shapes without outlines, matte paint, dry brush texture, fine paper grain, restrained harmonious palette.",
    "paper": "Paper craft illustration: things made of matte cut paper with crisp edges, each throwing a soft real shadow on the background.",
}
ALWAYS = ("The background is one single flat uniform {}, completely empty and even from edge to edge, with no gradient, no clouds and no horizon, "
          "and it fills most of the picture. Elegant, minimal composition with generous empty space in the middle for a title. "
          "No text, no letters, no numbers, no people, no frame, no border.")
# how the lettering feels -> its typeface
LETTERS = {"warm": "Fraunces", "playful": "Bricolage", "bold": "Anton", "classic": "Young_Serif", "elegant": "Instrument_Serif", "dramatic": "Gloock"}


class PaintError(RuntimeError):
    pass


class NoRoom(PaintError):
    """Another program has the graphics card's memory, and kept it."""


def _pretend() -> bool:
    """The app's UI tests: nothing real is downloaded or run (engine/models_fake.py)."""
    return os.environ.get("SIMPLECUT_MODELS_FAKE") == "1"


def supported() -> bool:
    return _pretend() or llama.supported() and (not MAC or int(platform.mac_ver()[0].split(".")[0] or 0) >= OLDEST_MACOS)


def fits() -> bool:
    return supported() and llama.memory() >= models.PAINTER.memory


def ready(models_dir: Path) -> bool:
    return fits() and models.folder(models_dir, models.PAINTER) is not None


def program(d: Path) -> Path:
    """The program out of its zip, unpacked once; an older build goes."""
    f = models.PAINTER.files[-1]
    home = d / f"program-{f.sha256[:12]}"
    if not home.exists():
        tmp = d / "program.new"
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(d / f.name) as z:
            z.extractall(tmp)
        for old in d.glob("program-*"):
            shutil.rmtree(old, ignore_errors=True)
        replace_file(tmp, home)
    exe = next(home.rglob("sd-cli.exe" if WINDOWS else "sd-cli"), None)
    if exe is None:
        raise PaintError("the painter's program is missing from its download")
    if not WINDOWS:
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


def _run(exe: Path, args: list[str], tick: Callable[[], None]) -> None:
    """Run it to the end. `tick` may raise to stop it."""
    env = dict(os.environ)
    if WINDOWS:  # Microsoft's C++ runtime comes with our Python (engine/llama.py)
        env["PATH"] = os.pathsep.join([sys.base_prefix, env.get("PATH", "")])
        env["GGML_VK_DISABLE_COOPMAT2"] = "1"  # with it, most pictures came out all white on an RTX 5080; it's no faster
    with tempfile.TemporaryFile() as out:
        p, t0 = system.start_ai([str(exe), *args], stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, cwd=exe.parent), time.monotonic()
        try:
            while p.poll() is None:
                tick()
                if time.monotonic() - t0 > LONGEST_S:
                    raise PaintError("the painter took too long")
                time.sleep(0.2)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
        if p.returncode:
            out.seek(0)
            logs.content("the painter failed:\n%s", out.read()[-4000:].decode(errors="replace"))
            raise PaintError(f"the painter stopped (code {p.returncode})")


def wait_for_room(tick: Callable[..., None]) -> None:
    """Until an NVIDIA card has the memory to paint. Others don't say (0), and a Mac shares its own. `tick` hears that it's waiting."""
    t0, told = time.monotonic(), False
    while 0 < nvidia_free() < CARD_ROOM:
        if time.monotonic() - t0 > WAIT_S:
            raise NoRoom("another program is using the graphics card's memory")
        if not told:
            logs.info("title pictures: waiting for the graphics card's memory")
            told = True
        tick("waits")
        time.sleep(1)


def words(scene: dict) -> str:
    return " ".join((STYLES[scene["style"]], scene["things"].strip().rstrip(".") + ".", ALWAYS.format(scene["background"].strip())))


def draw(models_dir: Path, scene: dict, seed: int, out: Path, tick: Callable[..., None] = lambda *_: None) -> None:
    """The painted picture as a file, at 4K or a little more."""
    if _pretend():
        from engine import models_fake
        return models_fake.draw(scene, seed, out, tick)
    d = models.folder(models_dir, models.PAINTER)
    if d is None:
        raise PaintError("the painter isn't downloaded")
    exe, (paint, reads, picture, larger) = program(d), (str(d / f.name) for f in models.PAINTER.files[:4])
    small = out.with_name("small.png")
    wait_for_room(tick)
    _run(exe, ["--diffusion-model", paint, "--llm", reads, "--vae", picture, "--diffusion-fa", "--cfg-scale", "1", "--steps", str(STEPS),
               "-W", str(W), "-H", str(H), "--seed", str(seed), "--disable-image-metadata", "-p", words(scene), "-o", str(small),
               *(["--max-vram", str(CARD_GB)] if not MAC else [])], tick)
    if not small.exists():
        raise PaintError("the painter made no picture")
    try:
        _run(exe, ["-M", "upscale", "--upscale-model", larger, "-i", str(small), "-o", str(out)], tick)
    except PaintError:  # a little soft at 4K is better than no picture
        logs.warn("the painted picture couldn't be made larger")
    if not out.exists():
        replace_file(small, out)


def make(models_dir: Path, folder: Path, scene: dict, name: str, tick: Callable[..., None] = lambda *_: None) -> str:
    """Paint a picture for a title into the library's folder of its own pictures. Returns its key."""
    import cv2
    import numpy as np

    from engine.openings import pieces
    seed = int.from_bytes(os.urandom(4), "big") >> 1
    key = f"own-{hashlib.sha1(f'{seed}{words(scene)}'.encode()).hexdigest()[:12]}"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix="new-") as tmp:
        painted = Path(tmp) / "picture.png"
        draw(models_dir, scene, seed, painted, tick)
        im = cv2.imdecode(np.fromfile(painted, np.uint8), cv2.IMREAD_COLOR)  # not imread: on Windows it can't open a folder with accents in its name
        if im is None or float(im.std()) < 3:  # one color all over: a graphics driver's mistake, not a picture
            raise PaintError("the painter made an empty picture")
        tick()
        made = Path(tmp) / key
        pieces.write(im, made, name=name, group=openings.OWN_GROUP, style=scene["style"], face=LETTERS[scene["letters"]],
                     air=scene["air"] if scene["air"] != "none" else None)
        replace_file(made, folder / key)
    openings.add(key)
    return key


def tidy(root: Path) -> None:
    """Forget the oldest pictures that no film and no suggestion mentions."""
    folder = root / "titles"
    for left in folder.glob("new-*"):  # from a crash; nothing else is painting
        shutil.rmtree(left, ignore_errors=True)
    mine = sorted(folder.glob("own-*"), key=lambda d: -d.stat().st_mtime)
    if len(mine) <= KEEP:
        return
    said = "".join(f.read_text(encoding="utf-8", errors="replace") for f in (root / "projects").rglob("*.json"))
    for d in mine[KEEP:]:
        if d.name not in said:
            openings.forget(d.name)
            shutil.rmtree(d, ignore_errors=True)
