"""Finding Ollama and LM Studio on this computer, and putting their best model to work."""

import json

import httpx
import pytest

from engine import apps, machines
from engine.settings import Settings
from spike import system
from spike.config import Config

GB = 10**9
OLLAMA, STUDIO = "http://127.0.0.1:11434", "http://127.0.0.1:1234"


class Fake:
    """Ollama's own answers: a model has little room until an entry with more is made."""

    def __init__(self, models, room=4096, says=True):
        self.models, self.room, self.says, self.made, self.loaded = models, room, says, {}, None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, body = req.url.path, json.loads(req.content or b"{}")
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n, "size": s, **({"capabilities": c} if self.says else {}), **more} for n, s, c, more in self.models]})
        if path == "/api/show":
            return httpx.Response(200, json={"capabilities": next(c for n, _, c, _ in self.models if n == body["model"])})
        if path == "/api/generate":
            self.loaded = body["model"]
            return httpx.Response(200, json={"done": True})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": self.loaded, "context_length": self.made.get(self.loaded, self.room)}]})
        if path == "/api/create":
            self.made[body["model"]] = body["parameters"]["num_ctx"]
            assert body["from"] in [m[0] for m in self.models]
            return httpx.Response(200, json={"status": "success"})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m[0]} for m in self.models]})
        return httpx.Response(404)


SEES = ["completion", "vision", "thinking"]
MODELS = [("molmo3:8b", 7 * GB, SEES, {}), ("qwen3.5:4b", 3 * GB, SEES, {}), ("qwen3.5:9b", 6 * GB, SEES, {}), ("llama4:8b", 6 * GB, ["completion"], {}),
          ("qwen3.8:397b-cloud", 0, SEES, {}), ("qwen3.6:35b", 23 * GB, SEES, {}), ("mine:latest", 9 * GB, SEES, {"remote_host": "https://ollama.com"})]


@pytest.fixture(autouse=True)
def computer(monkeypatch):
    monkeypatch.delenv("SIMPLECUT_LOCAL_APPS", raising=False)
    monkeypatch.setattr(system, "memory", lambda: 64 * 2**30)
    monkeypatch.setattr(apps, "installed", lambda app: False)


def ask(fake) -> httpx.MockTransport:
    def go(req):
        if req.url.port != 11434:
            raise httpx.ConnectError("nobody there")
        return fake(req)
    return httpx.MockTransport(go)


def test_the_best_model_that_sees_and_fits_is_offered(monkeypatch):
    for says in (True, False):  # an older Ollama is asked about each model
        a, = apps.find(ask(Fake(MODELS, says=says)))
        assert (a["id"], a["state"], a["model"], a["models"]) == ("ollama", "ready", "qwen3.5:9b", ["qwen3.5:9b", "qwen3.6:35b"])
    monkeypatch.setattr(system, "memory", lambda: 16 * 2**30)
    assert apps.find(ask(Fake(MODELS)))[0]["model"] == "qwen3.5:9b"
    assert apps.find(ask(Fake(MODELS[:2])))[0]["state"] == "no_model"


def test_another_programs_entry_of_the_same_model_is_passed_over():
    entry = ("doodad-qwen3.5-9b-24k:latest", 6 * GB + 16, SEES, {"details": {"parent_model": "qwen3.5:9b"}})
    a, = apps.find(ask(Fake([entry, *MODELS])))
    assert (a["model"], a["models"]) == ("qwen3.5:9b", ["qwen3.5:9b", "qwen3.6:35b"])
    assert apps.find(ask(Fake([entry])))[0]["model"] == entry[0], "it's the only one left of that model"


def test_gemmas_small_model_is_passed_over_though_its_file_is_big():
    small, large = ("gemma4:e4b", 9.6 * GB, SEES, {}), ("gemma4:12b", 7.6 * GB, SEES, {})
    assert apps.find(ask(Fake([small, large])))[0]["models"] == ["gemma4:12b"]
    assert apps.find(ask(Fake([small])))[0]["state"] == "no_model"
    assert apps.rank("google/gemma-4-e4b", 9 * GB, 64 * GB) is None and apps.rank("google/gemma-4-26b-a4b", 18 * GB, 64 * GB)


def test_an_app_that_is_closed_or_missing(monkeypatch):
    nobody = httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError("no")))
    assert apps.find(nobody) == []
    monkeypatch.setattr(apps, "installed", lambda app: app == "lmstudio")
    assert [(a["name"], a["state"]) for a in apps.find(nobody)] == [("LM Studio", "closed")]


@pytest.mark.skipif(not system.LINUX, reason="where Linux keeps programs")
def test_finding_the_apps_on_linux(tmp_path, monkeypatch):
    monkeypatch.undo()  # the real apps.installed
    monkeypatch.delenv("SIMPLECUT_LOCAL_APPS", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(apps, "FOLDERS", {k: [f for f in v if f[0] != "/"] for k, v in apps.FOLDERS.items()})
    assert not apps.installed("ollama") and not apps.installed("lmstudio")
    (tmp_path / "Applications/LM Studio.app").mkdir(parents=True)
    assert not apps.installed("lmstudio"), "that's a Mac's"
    for f in (tmp_path / "ollama", tmp_path / ".lmstudio/bin/lms"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.touch()
        f.chmod(0o755)
    assert apps.installed("ollama") and apps.installed("lmstudio")


def test_lm_studio():
    def studio(req):
        if req.url.port != 1234:
            raise httpx.ConnectError("no")
        return httpx.Response(200, json={"models": [
            {"type": "llm", "key": "google/gemma-4-26b-a4b", "size_bytes": 18 * GB, "capabilities": {"vision": True}, "loaded_instances": [{"id": "x", "config": {"context_length": 4096}}]},
            {"type": "llm", "key": "deepseek-r1", "size_bytes": 5 * GB, "capabilities": {"vision": False}, "loaded_instances": []},
            {"type": "embedding", "key": "nomic", "size_bytes": 1, "loaded_instances": []}]}) if req.url.path == "/api/v1/models" else httpx.Response(404)
    t = httpx.MockTransport(studio)
    assert [(a["name"], a["model"]) for a in apps.find(t)] == [("LM Studio", "google/gemma-4-26b-a4b")]
    assert apps.room(STUDIO, "google/gemma-4-26b-a4b", t) == 4096


def test_connecting_gives_ollamas_model_room_to_read(tmp_path):
    s, fake = Settings(tmp_path, Config()), Fake(MODELS)
    for d in "bc":
        (tmp_path / d).mkdir()
    m = apps.connect(s, "ollama", transport=ask(fake))
    assert m["model"] == "simplecut-qwen3.5:9b" and fake.made == {"simplecut-qwen3.5:9b": apps.ROOM} and m["where"] == "this_mac"
    assert apps.connect(s, "ollama", transport=ask(fake))["id"] == m["id"] and len(s.machines()) == 1, "once"
    roomy = Fake(MODELS, room=262144)
    assert apps.connect(Settings(tmp_path / "b", Config()), "ollama", "qwen3.6:35b", ask(roomy))["model"] == "qwen3.6:35b" and not roomy.made
    with pytest.raises(ValueError, match="Open it"):
        apps.connect(Settings(tmp_path / "c", Config()), "lmstudio", transport=ask(fake))


def test_models_that_run_on_someone_elses_computer_are_never_listed():
    assert machines.probe(OLLAMA, transport=ask(Fake(MODELS)))["models"] == [m[0] for m in MODELS if "cloud" not in m[0]]
    assert apps.elsewhere("gpt-oss:120b-cloud") and apps.elsewhere("kimi-k2:cloud") and not apps.elsewhere("cloudy:9b")


def test_only_a_model_the_app_offers_can_be_named(tmp_path):
    with pytest.raises(ValueError, match="llama4"):
        apps.connect(Settings(tmp_path, Config()), "ollama", "llama4:8b", ask(Fake(MODELS)))
