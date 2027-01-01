"""AI models and the built-in llama.cpp: downloads that resume and are checked, updates that can fail safely, and
analyses that wait for the first model. A stand-in internet and a stand-in server throughout."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import textwrap
import threading
import time
import zipfile
from pathlib import Path

import httpx
import pytest

from engine import llama as ll
from engine.jobs import Runner
from engine.library import Library, LibraryError
from engine.settings import BUILTIN
from spike import logs, models
from spike.config import Config, DownloadBlocked
from spike.system import MAC, WINDOWS

GB = 2**30
ROOT = Path(__file__).resolve().parents[1]


class Net:
    """Files by address, served with ranges; `cut` breaks each answer off after that many bytes."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.cut: int | None = None
        self.ranges = True
        self.asked: list[tuple[str, str | None]] = []
        self.gate: threading.Event | None = None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        url, rng = str(req.url), req.headers.get("range")
        self.asked.append((url, rng))
        if self.gate and not self.gate.wait(10):
            return httpx.Response(504)
        if url not in self.files:
            return httpx.Response(404)
        data, start = self.files[url], 0
        if rng and self.ranges:
            start = int(rng[6:-1])
        body = data[start:]
        if self.cut is not None and len(body) > self.cut:
            net = self

            class Broken(httpx.SyncByteStream):
                def __iter__(self):
                    yield body[:net.cut]
                    raise httpx.ReadError("dropped")
            return httpx.Response(206 if start else 200, stream=Broken())
        return httpx.Response(206 if start else 200, stream=httpx.ByteStream(body))


def model(net: Net, mid: str, memory: int = 0, names=("weights.gguf", "eyes.gguf"), size: int = 300_000) -> models.Model:
    files = []
    for n in names:
        data = hashlib.sha256(f"{mid}{n}".encode()).digest() * (size // 32)
        url = f"https://files.test/{mid}/{n}"
        net.files[url] = data
        files.append(models.File(n, url, len(data), hashlib.sha256(data).hexdigest()))
    return models.Model(mid, mid.title(), "files.test", "MIT", tuple(files), memory=memory)


@pytest.fixture
def net(monkeypatch) -> Net:
    n = Net()
    monkeypatch.setattr(models, "transport", httpx.MockTransport(n))
    monkeypatch.setattr(models, "_pause", lambda s, tick: tick(0))
    monkeypatch.setattr(models, "_earlier", lambda mid: None)
    monkeypatch.setattr(models, "HELPERS", tuple(model(n, h) for h in ("faces", "beats", "sound", "speech")))
    monkeypatch.setattr(models, "VISION", (model(n, "little", 16 * GB), model(n, "large", 48 * GB)))
    monkeypatch.setattr(ll, "memory", lambda: 64 * GB)
    monkeypatch.setattr(ll, "supported", lambda: True)
    return n


# --- downloads -------------------------------------------------------------------

def test_the_real_catalogue_is_pinned():
    for m in (*models.HELPERS, *models.VISION, models.PAINTER):
        for f in m.files:
            assert f.url.startswith("https://") and len(f.sha256) == 64 and f.size > 0
            assert "huggingface.co" not in f.url or "/resolve/main/" not in f.url, "a model could change under us"
    assert [m.memory for m in models.VISION] == sorted(m.memory for m in models.VISION)


def test_a_dropped_download_goes_on_where_it_was(net, tmp_path):
    m, seen = models.VISION[0], []
    net.cut = 100_000
    d = models.fetch(m, tmp_path, seen.append)
    assert models.folder(tmp_path, m) == d and sum(seen) == m.size
    assert [r for u, r in net.asked if u == m.files[0].url][:2] == [None, "bytes=100000-"]
    assert not list(d.glob("*.part"))


def test_a_server_without_ranges_starts_over(net, tmp_path):
    m, seen = models.VISION[0], []
    (tmp_path / "little").mkdir()
    (tmp_path / "little" / "weights.gguf.part").write_bytes(b"x" * 5000)
    net.ranges = False
    models.fetch(m, tmp_path, seen.append)
    assert (tmp_path / "little" / "weights.gguf").read_bytes() == net.files[m.files[0].url]
    assert sum(seen) == m.size - 5000


def test_a_damaged_or_missing_file_is_never_used(net, tmp_path):
    m = models.VISION[0]
    good = net.files[m.files[0].url]
    net.files[m.files[0].url] = b"y" + good[1:]
    with pytest.raises(models.DownloadFailed, match="damaged"):
        models.fetch(m, tmp_path)
    assert models.here(tmp_path, m) == 0
    net.files[m.files[0].url] = good + b"more"
    with pytest.raises(models.DownloadFailed, match="different file"):
        models.fetch(m, tmp_path)
    del net.files[m.files[0].url]
    with pytest.raises(models.DownloadFailed, match="404"):
        models.fetch(m, tmp_path)


def test_two_who_need_a_model_download_it_once(net, tmp_path):
    ts = [threading.Thread(target=models.ensure, args=("faces", tmp_path)) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(net.asked) == 2


def test_blocked_downloads_say_so(net, tmp_path, monkeypatch):
    monkeypatch.setenv("SIMPLECUT_NO_DOWNLOADS", "1")
    with pytest.raises(DownloadBlocked):
        models.ensure("sound", tmp_path)
    assert not net.asked


def test_models_from_earlier_versions_are_used_and_removed(net, tmp_path, monkeypatch):
    old = tmp_path / "old"
    models.fetch(models.HELPERS[0], old)
    monkeypatch.setattr(models, "_earlier", lambda mid: (old / mid, old / mid))
    assert models.ensure("faces", tmp_path / "new") == old / "faces" and len(net.asked) == 2
    models.remove(tmp_path / "new", models.HELPERS[0])
    assert not (old / "faces").exists()


# --- llama.cpp ---------------------------------------------------------------------

SERVER = """\
#!{python}
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
SEES = {sees}
a = sys.argv
assert os.environ["LLAMA_API_KEY"] not in a and a[a.index("--host") + 1] == "127.0.0.1" and "--offline" in a
class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def say(self, code, d):
        b = json.dumps(d).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self): self.say(200, {{}})
    def do_POST(self):
        p = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("Authorization") != "Bearer " + os.environ["LLAMA_API_KEY"]: return self.say(401, {{}})
        import base64
        url = p["messages"][0]["content"][1]["image_url"]["url"]
        import cv2, numpy as np
        b, g, r = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(",")[1]), np.uint8), 1)[0, 0]
        c = ("blue" if b > r else "red") if SEES else "green"
        self.say(200, {{"choices": [{{"message": {{"content": json.dumps({{"colour": c}})}}}}]}})
HTTPServer(("127.0.0.1", int(a[a.index("--port") + 1])), H).serve_forever()
"""


def publish(net: Net, name: str, build: str, sees: bool = True, digest: str | None = None) -> None:
    buf = io.BytesIO()
    data = SERVER.format(python=sys.executable, sees=sees).encode()
    if WINDOWS:  # setuptools' little program that runs the script beside it, in a Python that ends when that program does
        import setuptools
        data = (f"#!{sys._base_executable}\nimport os, sys, threading, time\nsys.path[:0] = {[str(ROOT), *sys.path]!r}\n"
                "from spike.system import alive\ndef watch():\n    while alive(os.getppid()): time.sleep(0.1)\n    os._exit(1)\n"
                "threading.Thread(target=watch, daemon=True).start()\n").encode() + data.split(b"\n", 1)[1]
        with zipfile.ZipFile(buf, "w") as z:
            z.write(Path(setuptools.__file__).parent / "cli-64.exe", "llama-server.exe")
            z.writestr("llama-server-script.py", data)
    else:
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo(f"llama-{build}/llama-server")
            info.size, info.mode = len(data), 0o755
            tar.addfile(info, io.BytesIO(data))
    packed, file = buf.getvalue(), f"llama-{build}-{ll.FILE}"
    net.files[f"{ll.DOWNLOADS}/{build}/{file}"] = packed
    net.files[f"{ll.DOWNLOADS}/{name}/nightly-tag.txt"] = f"{build}\n".encode()
    net.files[f"{ll.API}/latest"] = json.dumps({"tag_name": name}).encode()
    net.files[f"{ll.API}/tags/{build}"] = json.dumps({"assets": [{"name": file, "size": len(packed), "digest":
        digest or "sha256:" + hashlib.sha256(packed).hexdigest()}]}).encode()


@pytest.fixture
def lib(net, tmp_path) -> Library:
    logs.setup(None)
    publish(net, "v1.0.0", "b100")
    lib = Library(tmp_path / "library", Config(models_dir=tmp_path / "models"))
    lib.llama.transport = httpx.MockTransport(net)
    yield lib
    lib.llama.stop()


def installed(lib) -> Runner:
    r = Runner(lib, keep_awake=False)
    r.download(["little"])
    r.run_until_idle()
    assert [j["state"] for j in r.jobs()] == ["done", "done"], [j["error"] for j in r.jobs()]
    return r


def test_download_then_test_then_work(lib):
    r = installed(lib)
    assert lib.llama.build == "b100"
    m = lib.settings.machine(BUILTIN)
    assert m["model"] == "little" and m["where"] == "this_mac"
    assert lib.machines.active() == BUILTIN
    assert all(models.folder(lib.base.models_dir, h) for h in models.HELPERS)
    first = lib.llama._running
    with lib.llama.lease("little") as run:
        assert run == first, "still warm from its test"
    with pytest.raises(ValueError):
        lib.settings.update_machine(BUILTIN, {"url": "https://elsewhere.example"})
    assert r.download([]) is None, "nothing left to get"


def test_the_built_in_ai_goes_after_machines_already_there(lib):
    lib.settings.add_machine({"name": "Desktop", "url": "http://192.168.1.2:8080", "model": "q"})
    installed(lib)
    assert [m["id"] for m in lib.settings.machines()][-1] == BUILTIN


def test_an_update_that_sees_takes_over(lib, net):
    r = installed(lib)
    publish(net, "v1.1.0", "b200")
    lib.llama._note(looked=0)
    assert r.look_for_update()
    r.run_until_idle()
    assert lib.llama.build == "b200" and lib.llama.state()["release"] == "v1.1.0"
    lib.llama._note(looked=0)
    assert not r.look_for_update() and not lib.llama.due(), "once a day"


def test_an_update_that_cannot_see_is_dropped(lib, net):
    r = installed(lib)
    publish(net, "v1.1.0", "b200", sees=False)
    lib.llama._note(looked=0)
    assert r.look_for_update()
    r.run_until_idle()
    assert r.jobs()[-1]["state"] == "done" and lib.llama.build == "b100"
    assert not (lib.llama.dir / "b200").exists()
    lib.llama._note(looked=0)
    assert not r.look_for_update(), "a build that failed isn't tried again"


def test_a_build_that_does_not_match_its_checksum_is_refused(lib, net):
    publish(net, "v1.0.0", "b100", digest="sha256:" + "0" * 64)
    r = Runner(lib, keep_awake=False)
    r.download(["little"])
    r.run_until_idle()
    assert r.jobs()[-1]["state"] == "failed" and "damaged" in r.jobs()[-1]["error"]
    assert lib.llama.build is None and not lib.settings.machines()


def test_offline_checks_change_nothing(lib, net):
    r = installed(lib)
    net.files.clear()
    lib.llama._note(looked=0)
    assert not r.look_for_update() and lib.llama.build == "b100" and not lib.llama.due()


def test_the_ai_gives_its_memory_back_when_nobody_uses_it(lib, monkeypatch):
    installed(lib)
    lib.llama.stop()
    monkeypatch.setattr(ll, "IDLE_S", 0.5)
    with lib.llama.lease("little"):
        server = lib.llama._proc
        with lib.llama.lease("little"):
            pass
        time.sleep(1)
        assert server.poll() is None, "one of two is done; the other still needs it"
    with lib.llama.lease("little"):  # soon again: the same one, and the wait starts over
        assert lib.llama._proc is server
        time.sleep(1)
        assert server.poll() is None
    server.wait(10)
    assert not (lib.llama.dir / "server.json").exists() or lib.llama._proc is None


def test_starting_simplecut_stops_an_ai_left_by_a_crash(lib, monkeypatch):
    swept = []
    monkeypatch.setattr(lib.llama, "sweep", lambda: swept.append(True))
    r = Runner(lib)
    r.start()
    r.stop()
    assert swept


def test_a_server_left_by_a_crash_is_stopped(lib):
    installed(lib)
    lib.llama.stop()
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    if WINDOWS:
        sleep = [str(Path(os.environ["SystemRoot"]) / "System32" / "ping.exe"), "-n", "60", "127.0.0.1"]
        inside = [str(shutil.copy(sleep[0], lib.llama.dir / "ping.exe")), *sleep[1:]]
    else:
        sleep, inside = ["/bin/sleep", "60"], [f"{lib.llama.dir}/sleep", "60"]
    p = subprocess.Popen(sleep, executable=None if WINDOWS else "/bin/sleep", stdout=subprocess.DEVNULL)
    try:
        # A number that now belongs to another program is left alone.
        (lib.llama.dir / "server.json").write_text(json.dumps({"pid": p.pid, "engine": dead.pid}), encoding="utf-8")
        lib.llama.sweep()
        assert p.poll() is None
    finally:
        p.kill()
        p.wait()
    p = subprocess.Popen(inside, executable=None if WINDOWS else "/bin/sleep", stdout=subprocess.DEVNULL)
    (lib.llama.dir / "server.json").write_text(json.dumps({"pid": p.pid, "engine": dead.pid}), encoding="utf-8")
    lib.llama.sweep()
    assert p.wait(5) != 0


# --- jobs ----------------------------------------------------------------------------

def event(lib, tmp_path) -> dict:
    (tmp_path / "footage").mkdir(exist_ok=True)
    e = lib.create_event("Trip")
    lib.add_sources(e["id"], [str(tmp_path / "footage")])
    return e


def test_an_analysis_waits_for_the_first_model(lib, net, tmp_path):
    ran: list[str] = []

    def stage(name):
        def run(cfg, target, lib_, options=None):
            ran.append(name)
            if name == "describe":
                ep = cfg.endpoint()
                assert ep.name == BUILTIN and httpx.get(f"{ep.url}/health", trust_env=False).status_code == 200 and ep.api_key
            return {}
        return run
    r = Runner(lib, {n: stage(n) for n in ("ingest", "shots", "audio", "faces", "describe")}, keep_awake=False)
    e = event(lib, tmp_path)
    net.gate = threading.Event()  # the internet is slow
    r.start()
    try:
        r.download(["little"])
        job = r.analyze(e["id"])
        for _ in range(100):
            if ran == ["ingest", "shots", "audio", "faces"] and r.job(job["id"])["state"] == "queued":
                break
            time.sleep(0.05)
        assert ran == ["ingest", "shots", "audio", "faces"], "everything that needs no AI goes ahead"
        assert r.job(job["id"])["state"] == "queued"
        net.gate.set()
        for _ in range(400):
            if r.job(job["id"])["state"] in ("done", "failed"):
                break
            time.sleep(0.05)
        assert r.job(job["id"])["state"] == "done", r.job(job["id"])["error"]
        assert ran[-1] == "describe"
    finally:
        net.gate.set()
        r.stop()
    assert lib.llama._proc is None, "it stops with the engine"


def test_no_ai_at_all_says_what_to_do(lib, tmp_path):
    ok = lambda *a, **k: {}  # noqa: E731
    r = Runner(lib, {**{n: ok for n in ("ingest", "shots", "audio", "faces")}, "describe": lambda cfg, *a: cfg.endpoint()},
               keep_awake=False)
    job = r.analyze(event(lib, tmp_path)["id"])
    r.run_until_idle()
    assert "Settings › Machines" in r.job(job["id"])["error"]


def test_pause_keeps_what_arrived_and_cancel_deletes_it(lib, net):
    r = Runner(lib, keep_awake=False)
    job = r.download(["little"])
    part = lib.base.models_dir / "little" / "weights.gguf.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(net.files[models.VISION[0].files[0].url][:1000])
    r.pause(job["id"])
    assert part.exists()
    with pytest.raises(LibraryError, match="already"):
        r.download(["large"])
    r.cancel(job["id"])
    assert not part.exists()


def test_a_model_too_big_for_this_computer_is_refused(lib, monkeypatch):
    monkeypatch.setattr(ll, "memory", lambda: 16 * GB)
    r = Runner(lib, keep_awake=False)
    with pytest.raises(LibraryError, match="48 GB" if MAC else "24 GB"):
        r.download(["large"])
    assert ll.suggested().id == "little" and ll.suggested(8 * GB) is None and ll.suggested(64 * GB).id == "little", "good enough for most films"


def test_the_api(lib):
    from fastapi.testclient import TestClient

    from engine.api import create_app
    r = Runner(lib, keep_awake=False)
    c = TestClient(create_app(lib, r, "t"), base_url="http://127.0.0.1", headers={"X-SimpleCut-Token": "t"})
    s = c.get("/models").json()
    assert s["suggested"] == "little" and s["using"] is None and not any(m["downloaded"] for m in s["vision"])
    assert c.post("/models/download", json={"vision": "little"}).status_code == 201
    assert c.post("/models/download", json={"vision": "large"}).status_code == 409
    assert c.delete("/models/little").status_code == 409, "not while it's being fetched"
    r.run_until_idle()
    s = c.get("/models").json()
    assert s["using"] == "little" and s["job"] is None and s["problem"] is None
    ids = {m["id"] for m in c.get("/privacy").json()["models"]}
    assert ids == {"faces", "beats", "sound", "speech", "little", "llama", "shots"}
    assert c.delete("/models/little").json()["freed"] == models.VISION[0].size
    assert c.get("/machines").json()["machines"] == [] and c.get("/models").json()["using"] is None
    assert c.post("/storage/clear", json={"what": "models"}).json()["freed"] > 0
    assert not any(h["downloaded"] for h in c.get("/models").json()["helpers"])
