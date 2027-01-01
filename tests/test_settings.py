"""Settings: the store, machines and fallback, storage, privacy, and their API."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_llama import FakeLlama
from engine.api import create_app
from engine.jobs import Runner
from engine.library import Library
from engine.machines import has_model
from engine.settings import CHOICES, Settings, SettingsError, where
from spike.config import Config, Endpoint
from spike.system import MAC


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


DEAD = f"http://127.0.0.1:{free_port()}"  # nothing listens here


@pytest.fixture
def lib(tmp_path):
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


def client(lib, runner=None):
    c = TestClient(create_app(lib, runner or Runner(lib, keep_awake=False), "t"), base_url="http://127.0.0.1")
    c.headers["X-SimpleCut-Token"] = "t"
    return c


# --- the store -------------------------------------------------------------------------

def test_machines_are_imported_from_local_toml_once_with_the_named_one_first(tmp_path):
    base = Config(endpoints=[Endpoint("desktop", "http://192.168.1.40:8080", model="q"),
                             Endpoint("mac", "http://127.0.0.1:8080", model="q")], default_endpoint="desktop")
    s = Settings(tmp_path, base, first_machine="mac")
    assert [(m["id"], m["name"], m["where"]) for m in s.machines()] == [
        ("mac", "This Mac" if MAC else "This PC", "this_mac"), ("desktop", "Desktop", "home")]
    s.remove_machine("mac")
    again = Settings(tmp_path, base, first_machine="mac")  # the file wins after the first import
    assert [m["id"] for m in again.machines()] == ["desktop"]
    again.remove_machine("desktop")
    assert Settings(tmp_path, base).machines() == []  # removing them all doesn't bring local.toml's back


def test_changes_are_validated_and_all_or_nothing(tmp_path):
    s = Settings(tmp_path, Config())
    s.update({"tonight": "02:30", "film": {"music_level": 0.5}})
    assert s.tonight() == (2, 30) and s.get("film", "music_level") == 0.5
    s.update({"export": {"resolution": "4k", "format": "hevc", "bitrate": 40}})
    assert s.get("export") == {"resolution": "4k", "format": "hevc", "bitrate": 40}
    s.update({"export": {"bitrate": None}})
    assert s.get("export", "bitrate") is None
    bad = [{"nope": 1}, {"export": {"resolution": "8k"}}, {"export": {"bitrate": 0}}, {"export": {"bitrate": "fast"}}, {"tonight": "25:00"}, {"film": {"duck": "loud"}}, {"film": {"min_minutes": 0}},
           {"film": {"min_minutes": 12, "max_minutes": 8}}, {"keep_awake": "yes"},
           {"export_folder": "relative/path"}, {"export_folder": str(tmp_path / "missing")},
           {"advanced": {"proxy_encoder": "magic"}}, {"tonight": "03:00", "film": {"duck": "loud"}}]
    for patch in bad:
        with pytest.raises(SettingsError):
            s.update(patch)
    assert s.tonight() == (2, 30)  # the last one changed nothing
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["tonight"] == "02:30" and saved["film"]["music_level"] == 0.5


def test_local_toml_locks_what_it_sets(tmp_path):
    base = Config(proxy_encoder="libx264", explicit=frozenset({"proxy_encoder"}))
    s = Settings(tmp_path, base)
    assert s.locked == ["proxy_encoder"]
    with pytest.raises(SettingsError, match="local.toml"):
        s.update({"advanced": {"proxy_encoder": CHOICES["proxy_encoder"][0]}})
    s.update({"advanced": {"shot_detector": "transnetv2"}})
    cfg = s.config(base)
    assert cfg.proxy_encoder == "libx264" and cfg.shot_detector == "transnetv2"


def test_export_folder_defaults_and_changes(tmp_path):
    s = Settings(tmp_path, Config())
    assert s.public()["export_folder_is_default"]
    s.update({"export_folder": str(tmp_path)})
    assert s.export_folder() == tmp_path and not s.public()["export_folder_is_default"]
    s.update({"export_folder": None})
    assert s.public()["export_folder_is_default"]


def test_an_outside_address_needs_confirming_and_keys_are_never_written(tmp_path):
    s = Settings(tmp_path, Config())
    with pytest.raises(SettingsError, match="outside your home network"):
        s.add_machine({"name": "Sam's PC", "url": "http://sam-pc.example.net:8080", "model": "q"})
    m = s.add_machine({"name": "Sam's PC", "url": "sam-pc.example.net:8080", "model": "q", "remote": True})
    assert m["where"] == "outside" and m["remote"] and m["url"] == "http://sam-pc.example.net:8080"
    home = s.add_machine({"name": "Desktop", "url": "http://192.168.1.40:8080", "model": "q", "remote": True})
    assert not home["remote"]  # remote only means something for an outside address
    s.set_key(m["id"], "sk-secret-123")
    assert s.machine(m["id"])["key"] and s.config(Config()).endpoints[0].api_key == "sk-secret-123"
    assert "sk-secret-123" not in (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert [x["id"] for x in s.order_machines([home["id"], m["id"]])] == [home["id"], m["id"]]
    with pytest.raises(SettingsError):
        s.order_machines([home["id"]])
    assert where("http://100.101.1.2:8080") == "home"  # Tailscale counts as home


def test_has_model():
    assert has_model(["anything.gguf"], "qwen4")  # one model: llama.cpp serves it whatever it's called
    assert has_model(["qwen3:32b", "llava:latest"], "llava")
    assert not has_model(["qwen3:32b", "llava:latest"], "gemma3")


# --- machines and fallback ---------------------------------------------------------------

def test_work_goes_to_the_first_machine_that_answers(lib):
    with FakeLlama(lambda p, i: json.dumps({"what": "test bars"}), models=("q", "other")) as fake:
        lib.settings.add_machine({"name": "Desktop", "url": DEAD, "model": "q"})
        lib.settings.add_machine({"name": "This Mac", "url": fake.url, "model": "q"})
        lib.settings.add_machine({"name": "Spare", "url": fake.url, "model": "missing-model"})
        listed = lib.machines.list(fresh=True)
        states = [(m["name"], m["state"]) for m in listed["machines"]]
        assert states == [("Desktop", "unreachable"), ("This Mac", "connected"), ("Spare", "model_missing")]
        assert lib.machines.active() == listed["active"] == listed["machines"][1]["id"]
        t = lib.machines.test(listed["active"])
        assert t["answers"] and t["model_installed"] and t["seconds_per_shot"] is not None
        sent = fake.requests[-1]
        assert sent["model"] == "q" and sum(p.get("type") == "image_url" for p in sent["messages"][0]["content"]) == 3
        dead = lib.machines.test(listed["machines"][0]["id"])
        assert not dead["answers"] and dead["error"] == "unreachable"


def test_check_says_where_an_address_is_without_saving_it(lib):
    with FakeLlama(lambda p, i: "{}", models=("a", "b")) as fake:
        ok = lib.machines.check(fake.url.replace("http://", ""))
    assert ok["answers"] and ok["models"] == ["a", "b"] and ok["where"] == "this_mac" and not ok["encrypted"]
    out = lib.machines.check("https://gpu.invalid")
    assert out["where"] == "outside" and out["encrypted"] and not out["answers"]
    assert lib.settings.machines() == []


# --- storage and privacy ---------------------------------------------------------------------

def test_storage_counts_by_kind_and_clears_previews(lib, tmp_path):
    e = lib.create_event("Trip")
    d = lib.event_dir(e["id"])
    (d / "proxies").mkdir()
    (d / "proxies" / "a.mp4").write_bytes(b"x" * 5000)
    (d / "faces").mkdir()
    (d / "faces" / "f1.jpg").write_bytes(b"x" * 300)
    (d / "catalog.jsonl").write_bytes(b"x" * 700)
    card = tmp_path / "card"
    card.mkdir()
    (card / "clip.mp4").write_bytes(b"x" * 99999)
    lib.add_sources(e["id"], [str(card)])
    c = client(lib)
    u = c.get("/storage").json()
    assert u["kinds"]["previews"] == 5000 and u["kinds"]["faces"] == 300 and u["kinds"]["analysis"] == 700
    assert u["events"][0]["previews"] == 5000 and u["events"][0]["missing_sources"] == []  # links aren't counted
    card.rename(tmp_path / "unplugged")
    assert c.get("/storage").json()["events"][0]["missing_sources"] == [str(card)]
    assert c.post("/storage/clear", json={"what": "previews"}).json()["freed"] == 5000
    assert not (d / "proxies").exists() and (d / "catalog.jsonl").exists()


def test_forget_all_faces(lib):
    e = lib.create_event("Trip")
    d = lib.event_dir(e["id"])
    (d / "faces").mkdir()
    (d / "faces" / "f1.jpg").write_bytes(b"x")
    (d / "clusters.json").write_text("[]", encoding="utf-8")
    lib.people.create("Mia")
    c = client(lib)
    assert c.get("/privacy").json()["faces"] == {"people": 1, "pictures": 1}
    assert c.post("/people/forget").json() == {"people": 1, "pictures": 1}
    assert not (d / "faces").exists() and not (d / "clusters.json").exists() and lib.people.people() == []


def test_privacy_lists_machines_models_and_debug_logs(lib):
    lib.settings.add_machine({"name": "Sam's PC", "url": "https://gpu.example.net", "model": "q", "remote": True})
    e = lib.create_event("Trip")
    (lib.event_dir(e["id"]) / "debug.log").write_text("descriptions", encoding="utf-8")
    c = client(lib)
    p = c.get("/privacy").json()
    assert p["machines"][0]["where"] == "outside"
    assert {m["id"] for m in p["models"]} - {"nvidia"} == {"faces", "sound", "speech", "beats", "shots", "things"}
    assert p["debug_logs"]["count"] == 1
    assert c.delete("/privacy/debug-logs").json() == {"deleted": 1}
    assert c.get("/privacy").json()["debug_logs"]["count"] == 0


def test_downloads_switch_blocks_model_downloads(lib, tmp_path, monkeypatch):
    from spike.config import DownloadBlocked
    from spike import models
    monkeypatch.setattr(models, "_earlier", lambda mid: None)
    lib.settings.update({"allow_downloads": False})
    try:
        with pytest.raises(DownloadBlocked):
            models.ensure("faces", tmp_path / "models")
    finally:
        lib.settings.update({"allow_downloads": True})
    import os
    assert "HF_HUB_OFFLINE" not in os.environ


# --- the API ------------------------------------------------------------------------------------

def test_settings_api(lib, tmp_path):
    c = client(lib)
    s = c.get("/settings").json()
    assert s["tonight"] == "01:00" and s["faces"]["enabled"] and "machines" not in s
    r = c.patch("/settings", json={"tonight": "03:15", "faces": {"matching": "strict"}})
    assert r.status_code == 200 and r.json()["tonight"] == "03:15"
    assert lib.settings.thresholds() == (0.65, 0.55)
    assert c.patch("/settings", json={"tonight": "9pm"}).status_code == 422
    m = c.post("/machines", json={"name": "Desktop", "url": "http://192.168.1.40:8080", "model": "q"})
    assert m.status_code == 201
    mid = m.json()["id"]
    assert c.post("/machines", json={"name": "X", "url": "https://api.example.com", "model": "q"}).status_code == 422
    assert c.patch(f"/machines/{mid}", json={"name": "Big desktop"}).json()["name"] == "Big desktop"
    assert c.put(f"/machines/{mid}/key", json={"key": "k"}).status_code == 204
    assert c.get("/machines").json()["machines"][0]["key"] is True
    assert c.delete(f"/machines/{mid}").status_code == 204
    assert c.get("/health").json()["late_started"] == 0


def test_tonight_follows_settings(lib):
    from datetime import datetime
    runner = Runner(lib, keep_awake=False)
    lib.settings.update({"tonight": "03:30"})
    e = lib.create_event("Trip")
    (lib.root.parent / "card").mkdir()
    lib.add_sources(e["id"], [str(lib.root.parent / "card")])
    job = runner.analyze(e["id"], "tonight")
    at = datetime.fromtimestamp(job["not_before"])
    assert (at.hour, at.minute) == (3, 30)


def test_late_jobs_are_counted_at_start(lib):
    e = lib.create_event("Trip")
    (lib.root.parent / "card").mkdir()
    lib.add_sources(e["id"], [str(lib.root.parent / "card")])
    Runner(lib, keep_awake=False).analyze(e["id"], when=1.0)  # due long ago, as if SimpleCut was closed then
    assert Runner(lib, keep_awake=False).late_started == 1


def test_faces_stage_is_skipped_when_off(lib):
    from engine.jobs import stage_faces
    lib.settings.update({"faces": {"enabled": False}})
    e = lib.create_event("Trip")
    assert stage_faces(lib.event_config(e["id"]), e, lib) == {"skipped": "face recognition is off"}


def test_music_folders_are_watched_and_unwatched(lib, media, tmp_path):
    import shutil
    folder = tmp_path / "songs"
    folder.mkdir()
    shutil.copy(media["root"] / "music.wav", folder / "one.wav")
    c = client(lib)
    assert c.post("/music", json={"paths": [str(folder)]}).status_code == 201
    assert c.get("/music/folders").json() == [{"path": str(folder.resolve()), "connected": True, "tracks": 1}]
    shutil.copy(media["root"] / "music.wav", folder / "two.wav")
    assert c.post("/music/folders/rescan", json={}).json() == {"added": 1}
    assert c.request("DELETE", "/music/folders", json={"path": str(folder.resolve())}).json() == {"removed": 2}
    assert c.get("/music/folders").json() == [] and lib.music.tracks() == []


def test_the_app_opens_with_a_machine_that_is_gone(tmp_path):
    from argparse import Namespace

    from engine.__main__ import open_library
    from spike.config import ConfigError

    a = Namespace(config=str(tmp_path / "none.toml"), library=str(tmp_path / "library"), endpoint="gone", cmd="serve")
    assert open_library(a).settings.machines() == []
    a.endpoint, a.cmd = "gone", "events"  # a command that names a machine still hears that it's wrong
    with pytest.raises(ConfigError):
        open_library(a)


def test_linux_uses_an_nvidia_card_for_previews(tmp_path, monkeypatch):
    from engine import settings
    monkeypatch.setattr(settings, "LINUX", True)
    monkeypatch.setattr(settings, "nvidia", lambda: (120, 1300))
    s = Settings(tmp_path, Config())
    assert s.config(Config()).proxy_encoder == "h264_nvenc"
    s.update({"advanced": {"proxy_encoder": "libx264"}})
    assert s.config(Config()).proxy_encoder == "libx264", "the person's choice"
    monkeypatch.setattr(settings, "nvidia", lambda: None)
    assert Settings(tmp_path / "other", Config()).config(Config()).proxy_encoder == "libx264"
