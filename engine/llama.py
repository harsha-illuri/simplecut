"""The AI built into SimpleCut: llama.cpp's own server, downloaded and updated separately from the app, running one of
the models in spike/models.py on this computer.

Only llama.cpp's *stable* releases are followed. A new one is downloaded beside the old one, checked against the
checksum GitHub publishes, and asked what it sees in a picture; only then does it take over. One that fails is noted
and not tried again, and the old one stays.

The server runs only while something needs it, and stops a few minutes later to give its memory back. It listens on
127.0.0.1, wants a key made up for that run, and is told never to use the network.

    <models>/llama/state.json        which build is used, when we last looked, builds that failed
    <models>/llama/b13368/...        the build itself
    <models>/llama/server.json       the server that is running, so one left behind by a crash can be stopped
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import httpx

from spike import logs, models, system
from spike.files import read_text, write_text
from spike.system import LINUX, MAC, WINDOWS, replace_file

REPO = "ggml-org/llama.cpp"
API = f"https://api.github.com/repos/{REPO}/releases"
DOWNLOADS = f"https://github.com/{REPO}/releases/download"
LOOK_EVERY_S = 24 * 3600
IDLE_S = 300.0  # the server stays this long after its last work: the next change to a cut then starts at once
START_S = 600.0
CONTEXT = 65536  # the planner sends an event's whole catalog at once; doubled when there's memory to spare


class LlamaError(RuntimeError):
    pass


@dataclass(frozen=True)
class Release:
    name: str  # v1.2.0
    build: str  # b13368
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Running:
    url: str
    key: str
    model: str


# Windows and Linux: Vulkan runs on any maker's graphics card, NVIDIA's too. On one of those, llama.cpp's CUDA build reads as fast
# and writes about a tenth faster, but is a download of 650 MB instead of 30.
FILE = "bin-win-vulkan-x64.zip" if WINDOWS else "bin-ubuntu-vulkan-x64.tar.gz" if LINUX else "bin-macos-arm64.tar.gz"
SERVER = "llama-server.exe" if WINDOWS else "llama-server"


def memory() -> int:
    """The memory a model can have here, in bytes, counted as on a Mac, where programs and graphics share one. A PC's
    graphics card has its own and holds the model alone, so it needs half as much."""
    if not MAC:
        return min(system.memory(), 2 * _whole_gigabytes(system.graphics_memory()))
    return system.memory()


def _whole_gigabytes(n: int) -> int:
    """Drivers keep a little of a card's memory for themselves: 8188 MB is an 8 GB card."""
    return round(n / 2**30) * 2**30


def needs(m: models.Model) -> str:
    """The computer a model needs, in words."""
    return f"a graphics card with {m.memory // 2**31} GB of memory" if not MAC else f"a computer with {m.memory // 2**30} GB of memory"


def suggested(mem: int | None = None) -> models.Model | None:
    """The smallest model, which is good enough for most films and three times as fast to download, or None when this
    is too little memory for it. A bigger one is there for who wants it."""
    mem = memory() if mem is None else mem
    return next((m for m in models.VISION if mem >= m.memory), None)


def supported() -> bool:
    return MAC and platform.machine() == "arm64" or not MAC and platform.machine() in ("AMD64", "x86_64")


class Llama:
    def __init__(self, models_dir: Path, *, transport: httpx.BaseTransport | None = None):
        self.models_dir = Path(models_dir)
        self.dir = self.models_dir / "llama"
        self.transport = transport
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._running: Running | None = None
        self._build: str | None = None
        self._users = 0
        self._timer: threading.Timer | None = None

    # --- which build --------------------------------------------------------------

    def state(self) -> dict:
        try:
            return json.loads(read_text(self.dir / "state.json"))
        except (OSError, ValueError):
            return {}

    def _note(self, **changes) -> None:
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            write_text(self.dir / "state.json", json.dumps({**self.state(), **changes}))

    def binary(self, build: str | None) -> Path | None:
        path = self.dir / build / SERVER if build else None
        return path if path and path.exists() else None

    @property
    def build(self) -> str | None:
        """The build in use, or None before the first download."""
        b = self.state().get("build")
        return b if self.binary(b) else None

    def ready(self, model_id: str) -> bool:
        try:
            return self.build is not None and models.folder(self.models_dir, models.by_id(model_id)) is not None
        except KeyError:
            return False

    def due(self) -> bool:
        return time.time() - self.state().get("looked", 0) > LOOK_EVERY_S

    def looked(self) -> None:
        self._note(looked=time.time())

    def _http(self) -> httpx.Client:
        return httpx.Client(timeout=20, follow_redirects=True, transport=self.transport)

    def latest(self) -> Release:
        """The newest stable release. It names a numbered build, whose files are published under that number."""
        try:
            with self._http() as http:
                def get(url: str):
                    r = http.get(url)
                    r.raise_for_status()
                    return r
                name = str(get(f"{API}/latest").json()["tag_name"])
                if not re.fullmatch(r"[\w.\-]{1,40}", name):
                    raise ValueError("odd release name")
                build = get(f"{DOWNLOADS}/{name}/nightly-tag.txt").text.strip()
                if not re.fullmatch(r"b\d{1,8}", build):
                    raise ValueError("odd build name")
                wanted = f"llama-{build}-{FILE}"
                asset = next(a for a in get(f"{API}/tags/{build}").json()["assets"] if a["name"] == wanted)
                digest = str(asset.get("digest") or "")
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                    raise ValueError("no checksum")
                rel = Release(name, build, f"{DOWNLOADS}/{build}/{wanted}", int(asset["size"]), digest[7:])
        except (httpx.HTTPError, ValueError, KeyError, StopIteration, TypeError) as e:
            raise LlamaError(f"couldn't look up llama.cpp's latest release ({type(e).__name__}). Try again later") from None
        self.looked()
        return rel

    def newer(self) -> Release | None:
        """The latest stable release, unless it's the one in use or one that failed here."""
        rel, s = self.latest(), self.state()
        return None if rel.build == self.build or rel.build in s.get("failed", []) else rel

    def fetch(self, rel: Release, tick: models.Tick = lambda n: None) -> None:
        """Download and unpack a build beside the others. It isn't used until adopt()."""
        if self.binary(rel.build):
            return
        packed = self.dir / f"{rel.build}.{FILE.split('.', 1)[1]}"
        with self._http() as http:
            models.download(rel.url, packed, rel.size, rel.sha256, tick, client=http)
        tmp = self.dir / f".{rel.build}.new"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            if zipfile.is_zipfile(packed):
                with zipfile.ZipFile(packed) as z:
                    z.extractall(tmp)  # keeps every path inside
            else:
                with tarfile.open(packed) as tar:
                    tar.extractall(tmp, filter="data")  # refuses paths and links that lead outside
            inner = tmp if WINDOWS else tmp / f"llama-{rel.build}"  # the zip has no folder of its own
            if not (inner / SERVER).is_file():
                raise LlamaError("the llama.cpp download doesn't have a server in it")
            shutil.rmtree(self.dir / rel.build, ignore_errors=True)
            replace_file(inner, self.dir / rel.build)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            packed.unlink(missing_ok=True)

    def adopt(self, rel: Release) -> None:
        """Use this build from now on, and delete the others."""
        self._note(build=rel.build, release=rel.name)
        for d in self.dir.glob("b*"):
            if d.is_dir() and d.name not in (rel.build, self._build):
                shutil.rmtree(d, ignore_errors=True)

    def reject(self, rel: Release) -> None:
        """Don't use this build, now or later."""
        with self._lock:
            if self._build == rel.build and self._users == 0:
                self._stop()
        self._note(failed=[*self.state().get("failed", []), rel.build][-20:])
        shutil.rmtree(self.dir / rel.build, ignore_errors=True)

    def remove(self) -> int:
        """Delete llama.cpp itself. Returns the bytes freed."""
        self.stop()
        freed = sum(p.lstat().st_size for p in self.dir.rglob("*") if p.is_file() and not p.is_symlink())
        shutil.rmtree(self.dir, ignore_errors=True)
        return freed

    # --- running it -----------------------------------------------------------------

    @contextmanager
    def lease(self, model_id: str, *, build: str | None = None, tick: Callable[[], None] = lambda: None) -> Iterator[Running]:
        """The server, for as long as this lasts; started when it isn't running. `tick` may raise to give up waiting."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            build = build or self.build
            alive = self._proc is not None and self._proc.poll() is None
            if not alive or (self._users == 0 and (self._running.model != model_id or self._build != build)):
                self._stop()
                self._start(model_id, build, tick)
            elif self._running.model != model_id or self._build != build:
                raise LlamaError("the built-in AI is busy with other work. Try again when it's done")
            self._users += 1
            running = self._running
        try:
            yield running
        finally:
            with self._lock:
                self._users -= 1
                if self._users <= 0:
                    self._users = 0
                    self._timer = threading.Timer(IDLE_S, self._idle)
                    self._timer.daemon = True
                    self._timer.start()

    def make_room(self, bytes_: int) -> None:
        """Something else needs memory: an idle server stops now, unless there's plenty for both."""
        with self._lock:
            if self._running and self._users == 0 and memory() < models.by_id(self._running.model).memory + bytes_:
                self._stop()

    def _idle(self) -> None:
        with self._lock:
            if self._users == 0:
                self._stop()

    def _start(self, model_id: str, build: str | None, tick: Callable[[], None]) -> None:
        self.sweep()
        m = models.by_id(model_id)
        program, d = self.binary(build), models.folder(self.models_dir, m)
        if program is None or d is None:
            raise LlamaError("the built-in AI isn't downloaded. Download it in Settings › Machines")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        key = secrets.token_urlsafe(32)
        weights, eyes = (d / f.name for f in m.files)
        context = CONTEXT * (2 if memory() >= 1.5 * m.memory else 1)
        args = [str(program), "-m", str(weights), "--mmproj", str(eyes), "--alias", m.id, "-c", str(context), "--parallel", "1",
                "--host", "127.0.0.1", "--port", str(port), "--offline", "--no-ui", "--no-slots"]
        # The key goes in the environment: other programs can read a command line. Its log has timings, not content.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("LLAMA_", "GGML_", "HF_"))} | {"LLAMA_API_KEY": key}
        if WINDOWS:  # Microsoft's C++ runtime comes with our Python; a new computer may not have it
            env["PATH"] = os.pathsep.join([sys.base_prefix, env.get("PATH", "")])
        log = self.dir / "server.log"
        with log.open("wb") as out:
            self._proc = system.start_ai(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, cwd=self.dir)
        self._running, self._build = Running(f"http://127.0.0.1:{port}", key, model_id), build
        write_text(self.dir / "server.json", json.dumps({"pid": self._proc.pid, "engine": os.getpid()}))
        logs.info("built-in AI: starting %s on llama.cpp %s", model_id, build)
        t0 = time.monotonic()
        try:
            with httpx.Client(timeout=2, trust_env=False) as http:
                while True:
                    tick()
                    if self._proc.poll() is not None:
                        raise LlamaError(f"the built-in AI stopped while starting (code {self._proc.returncode})")
                    if time.monotonic() - t0 > START_S:
                        raise LlamaError("the built-in AI took too long to start")
                    try:
                        if http.get(f"{self._running.url}/health").status_code == 200:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.2)
        except BaseException:
            self._stop()
            raise
        logs.info("built-in AI: ready in %.0fs", time.monotonic() - t0)

    def _stop(self) -> None:
        proc, self._proc = self._proc, None
        self._running = self._build = None
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        (self.dir / "server.json").unlink(missing_ok=True)

    def stop(self) -> None:
        """Stop the server now, whoever is using it: the engine is going away, or its files are."""
        proc = self._proc  # before the lock: a start that's under way holds it, and sees that its server is gone
        if proc is not None and proc.poll() is None:
            proc.terminate()
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self._stop()

    def sweep(self) -> None:
        """Stop a server whose engine crashed: it would keep gigabytes of memory for nothing."""
        path = self.dir / "server.json"
        try:
            left = json.loads(read_text(path))
            pid, owner = int(left["pid"]), int(left["engine"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        if owner != os.getpid() and system.alive(owner):
            return
        if os.path.normcase(system.program(pid)).startswith(os.path.normcase(self.dir)):  # still that server, not something else with its number
            system.end(pid)
        path.unlink(missing_ok=True)

    # --- does it see? ---------------------------------------------------------------

    def look(self, model_id: str, *, build: str | None = None, tick: Callable[[], None] = lambda: None) -> float:
        """Ask it the colour of two plain pictures. Returns seconds per picture; raises when an answer is wrong."""
        from spike.config import Endpoint
        from spike.llm import LocalModel, ModelError, image_part
        colours = ("red", "green", "blue", "white")
        schema = {"type": "object", "properties": {"colour": {"enum": list(colours)}}, "required": ["colour"],
                  "additionalProperties": False}
        seconds = 0.0
        with self.lease(model_id, build=build, tick=tick) as run:
            model = LocalModel(Endpoint(name="builtin", url=run.url, model=model_id, api_key=run.key, extra=EXTRA))
            try:
                for colour in ("blue", "red"):
                    tick()
                    reply = model.chat_json([{"role": "user", "content": [
                        {"type": "text", "text": 'Which colour fills this picture? Reply with JSON: {"colour": ...}.'},
                        image_part(_plain(colour))]}], schema, max_tokens=40, max_attempts=1, schema_name="look")
                    if reply.data["colour"] != colour:
                        raise LlamaError("the built-in AI doesn't see pictures correctly on this computer")
                    seconds += reply.seconds
            except ModelError as e:
                raise LlamaError(f"the built-in AI didn't pass its test ({e})") from None
            finally:
                model.close()
        return round(seconds / 2, 2)


EXTRA = {"chat_template_kwargs": {"enable_thinking": False}}


def _plain(colour: str) -> bytes:
    import cv2
    import numpy as np
    bgr = {"blue": (220, 40, 20), "red": (20, 20, 220)}[colour]
    return cv2.imencode(".jpg", np.full((256, 384, 3), bgr, np.uint8))[1].tobytes()


def make(models_dir: Path) -> Llama:
    if os.environ.get("SIMPLECUT_MODELS_FAKE") == "1":  # the app's UI tests: nothing real is downloaded or run
        from engine import models_fake
        return models_fake.llama(models_dir)
    return Llama(models_dir)
