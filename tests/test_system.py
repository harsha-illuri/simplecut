"""What Windows and a Mac do differently: links to footage, replacing open files, other programs, the graphics card."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading
import time
import tomllib
import zipfile
from pathlib import Path

import pytest

from engine import llama
from spike import links, models, system
from spike.ingest import find_media

windows = pytest.mark.skipif(not system.WINDOWS, reason="only Windows works this way")


def test_links_lead_to_files_and_folders(tmp_path):
    card, home = tmp_path / "Zoë's card", tmp_path / "sources"
    (card / "DCIM").mkdir(parents=True)
    (card / "DCIM" / "a.mp4").write_bytes(b"abc")
    home.mkdir()
    links.link(home / "card", card)
    links.link(home / "b.mp4", card / "DCIM" / "a.mp4")
    links.link(home / "gone.mp4", tmp_path / "away.mp4")
    found = find_media(home)[0]
    assert [f.relative_to(home).as_posix() for f in found] == ["b.mp4", "card/DCIM/a.mp4"]
    assert all(links.real(f).read_bytes() == b"abc" for f in found)
    links.link(home / "card again", card)
    assert len(find_media(home)[0]) == 2  # a folder linked twice counts once
    with pytest.raises(FileExistsError):
        links.link(home / "card", card)
    links.unlink(home / "card")
    links.unlink(home / "card")
    assert not links.is_link(home / "card") and (card / "DCIM" / "a.mp4").exists()


@windows
def test_a_file_someone_reads_is_replaced_when_they_finish(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("new", encoding="utf-8")
    b.write_text("old", encoding="utf-8")
    reading = b.open(encoding="utf-8")
    threading.Timer(0.3, reading.close).start()
    system.replace_file(a, b)
    assert b.read_text(encoding="utf-8") == "new"


def test_programs_that_run_and_ended():
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert system.alive(p.pid) and system.alive(os.getpid()) and "python" in system.program(p.pid).lower()
        system.end(p.pid)
        p.wait(10)
        assert not system.alive(p.pid)
    finally:
        p.kill()
        p.stdin.close()


@windows
def test_what_the_engine_started_ends_with_it():
    code = ("import subprocess, sys, time\nfrom spike.system import children_end_with_me\nchildren_end_with_me()\n"
            "print(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']).pid, flush=True)\ntime.sleep(60)")
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=Path(__file__).parents[1])
    child = int(p.stdout.readline())
    assert system.alive(child)
    p.kill()
    p.wait()
    p.stdout.close()
    for _ in range(50):
        if not system.alive(child):
            return
        time.sleep(0.1)
    system.end(child)
    pytest.fail("it kept running")


def test_names_a_file_can_have():
    assert system.file_name("Lake: day/1", "Film") == "Lake- day-1" and system.file_name(" ./ ", "Film") != ""
    assert system.file_name("...", "Film") == "Film"
    if system.WINDOWS:
        assert system.file_name('What? "Us" <3|*', "Film") == "What- -Us- -3-" and system.file_name("Aux", "Film") == "Aux -"


@windows
@pytest.mark.parametrize("ram, card, fit", [(16, 8188, 1), (32, 16303, 1), (64, 24564, 2), (48, 6144, 0), (8, 16303, 0), (64, 128, 0)])
def test_a_pcs_graphics_memory_decides(monkeypatch, ram, card, fit):
    monkeypatch.setattr(system, "memory", lambda: ram * 2**30)
    monkeypatch.setattr(system, "graphics_memory", lambda: card * 2**20)
    assert sum(llama.memory() >= m.memory for m in models.VISION) == fit
    assert llama.suggested() == (models.VISION[0] if fit else None), "the smaller one first, wherever it fits"


def test_this_computer_can_be_asked():
    assert system.memory() > 2**30 and system.graphics_memory() >= 0 and system.on_battery() in (True, False)
    system.nvidia()
    assert system.nvidia_free() >= 0
    if awake := system.stay_awake():
        awake.terminate()


def test_the_nvidia_pytorch_is_the_version_the_lock_has():
    lock = tomllib.loads((Path(__file__).parents[1] / "uv.lock").read_text(encoding="utf-8"))
    version = next(p["version"] for p in lock["package"] if p["name"] == "torch")
    assert models.NVIDIA.files[0].name.startswith(f"torch-{version}+cu")


def test_a_downloaded_wheel_is_unpacked_once_and_an_old_one_goes(tmp_path):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name in ("torch/__init__.py", "torch/include/big.h", "torch/lib/x.lib", "torch/lib/x.dll"):
            z.writestr(name, name)
    f = models.File("t.whl", "https://files.test/t.whl", len(data.getvalue()), "ab" * 32)
    m = models.Model("nvidia", "n", "h", "l", (f,), unpack=True)
    d = tmp_path / "nvidia"
    (d / "older").mkdir(parents=True)
    (d / f.name).write_bytes(data.getvalue())
    assert models.folder(tmp_path, m) is None and models.here(tmp_path, m) == m.size
    models.fetch(m, tmp_path)
    assert models.folder(tmp_path, m) == d and [x.name for x in d.iterdir()] == ["abababababab"]
    assert sorted(x.name for x in d.rglob("*") if x.is_file()) == ["__init__.py", "x.dll"]
    models.remove(tmp_path, m)
    assert not d.exists()
