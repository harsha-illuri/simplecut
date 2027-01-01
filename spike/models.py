"""The AI models SimpleCut downloads: which files, where they come from, and getting them here whole.

Every file is pinned to one published version and checked against its SHA-256, so what arrives is what was tested.
A download that stops (paused, closed lid, lost Wi-Fi) goes on where it was. Nothing is sent but the request.

They live in ~/Library/Application Support/SimpleCut/models, on Windows in %LOCALAPPDATA%\\SimpleCut\\models, on
Linux in ~/.local/share/SimpleCut/models ($SIMPLECUT_MODELS moves it), not in Caches, which macOS may empty when the disk fills up.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from spike import logs
from spike.config import DownloadBlocked, default_models_dir, downloads_allowed
from spike.system import LINUX, MAC, WINDOWS, nvidia, replace_file

Tick = Callable[[int], None]  # bytes that just arrived; may raise logs.Stopped
CHUNK = 1 << 20
TRIES = 6  # tries in a row that bring nothing before giving up
transport: httpx.BaseTransport | None = None  # tests put a stand-in for the internet here


class DownloadFailed(RuntimeError):
    pass


@dataclass(frozen=True)
class File:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    host: str
    license: str
    files: tuple[File, ...]
    memory: int = 0  # vision models: bytes of memory the computer needs
    note: str = ""
    unpack: bool = False  # its one file is a Python wheel, unpacked once it is here (spike/gpu.py uses it)

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


def _hf(repo: str, revision: str, *files: tuple[str, int, str]) -> tuple[File, ...]:
    return tuple(File(n, f"https://huggingface.co/{repo}/resolve/{revision}/{n}", s, h) for n, s, h in files)


_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models"
_AST = ("MIT/ast-finetuned-audioset-10-10-0.4593", "f826b80d28226b62986cc218e5cec390b1096902")
_WHISPER = ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120")

# What every library needs, whichever computer runs the vision model.
HELPERS = (
    Model("faces", "Face models (OpenCV Zoo)", "github.com", "MIT, Apache-2.0", (
        File("face_detection_yunet_2023mar.onnx", f"{_ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
             232589, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
        File("face_recognition_sface_2021dec.onnx", f"{_ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
             38696353, "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"))),
    Model("things", "Automatic framing (YOLOX)", "github.com", "Apache-2.0", (
        File("yolox_s.onnx", "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
             35858002, "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063"),)),
    Model("beats", "Beat tracking (Beat This)", "cloud.cp.jku.at", "MIT", (
        File("beat_this-final0.ckpt", "https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt",
             81058141, "8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331"),)),
    Model("sound", "Sound events (AST)", "huggingface.co", "BSD-3-Clause", _hf(
        *_AST,
        ("config.json", 26763, "a93d525511d77e8ecc933d09674b85099815bbbb417c228a4edd655e252fb9ff"),
        ("preprocessor_config.json", 297, "8d04ba5a9c6fca5d39d0de2b1fd05ecf79deb589fbba279728bbebac39934231"),
        ("model.safetensors", 346404948, "ae0c1e2ad4e1381d851fa9bf298ba13ebc9c5a914cdee2dbe427a6583869924d"))),
    Model("speech", "Speech (faster-whisper)", "huggingface.co", "MIT", _hf(
        *_WHISPER,
        ("config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
        ("tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
        ("vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913"),
        ("model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"))),
)

# PyTorch made for NVIDIA cards does the analysis about twenty times faster. It is too big to come with the app, so only
# PCs with such a card get it: from the RTX 20 and GTX 16 series on, with a driver for CUDA 13. The version is the one
# uv.lock has; a test compares them. On Linux, install.sh chooses a PyTorch for the card instead.
NVIDIA = Model("nvidia", "Faster analysis on NVIDIA cards (PyTorch)", "download.pytorch.org", "BSD-3-Clause, NVIDIA CUDA EULA", (
    File("torch-2.15.0+cu132-cp312-cp312-win_amd64.whl",
         "https://download.pytorch.org/whl/cu132/torch-2.15.0%2Bcu132-cp312-cp312-win_amd64.whl",
         2108273925, "14424b1514fc10a8a2352710234869c9af86a9223b582c3767b7512ec038f979"),), unpack=True)
if WINDOWS and (card := nvidia()) and card[0] >= 75 and card[1] >= 1300:
    HELPERS += (NVIDIA,)

# The model that looks at the footage and plans films, for the llama.cpp server inside SimpleCut. Smallest first.
# In each: the weights, then the part that sees (mmproj).
VISION = (
    Model("qwen3.5-9b", "Qwen3.5 9B", "huggingface.co", "Apache-2.0", _hf(
        "unsloth/Qwen3.5-9B-GGUF", "3885219b6810b007914f3a7950a8d1b469d598a5",
        ("Qwen3.5-9B-Q4_K_M.gguf", 5680522464, "03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8"),
        ("mmproj-F16.gguf", 918166080, "f70dc3509053962b0d0d3ee8a7eacebf5d60aa560cad78254ae8698516ae029f")),
        memory=16 * 2**30, note="Good for most films, and quicker"),
    Model("qwen3.6-35b-a3b", "Qwen3.6 35B", "huggingface.co", "Apache-2.0", _hf(
        "unsloth/Qwen3.6-35B-A3B-GGUF", "a483e9e6cbd595906af30beda3187c2663a1118c",
        ("Qwen3.6-35B-A3B-UD-Q4_K_M.gguf", 22134528992, "ac0e2c1189e055faa36eff361580e79c5bd6f8e76bffb4ce547f167d53e31a61"),
        ("mmproj-F16.gguf", 899283680, "8971ee4f331ff0a4c609374f32984b3d4e6dc086c0aa35f1d637fad1829e887f")),
        memory=48 * 2**30, note="A little better at choosing moments, but slower"),
)


# Paints the pictures behind titles, for those who want it: the painter, what reads its instructions, what turns its answer
# into a picture, what makes that 4K, and the program that runs them (engine/painter.py). Its maker publishes no stable
# releases, so one build is pinned here and changes with SimpleCut.
_SD = "https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1352-400a530/sd-master-400a530-bin-"
PAINTER = Model("painter", "Titles AI (Z-Image Turbo)", "huggingface.co", "Apache-2.0, BSD-3-Clause, MIT", (
    *_hf("leejet/Z-Image-Turbo-GGUF", "c61c0e422dc8b541b7548cf33a4ef8302b0f8085",
         ("z_image_turbo-Q4_0.gguf", 3683370944, "2bc57986874c84f7ec6d02d9d7070a53b0029954a0e38a6e1342eb91095572f5")),
    *_hf("unsloth/Qwen3-4B-Instruct-2507-GGUF", "a06e946bb6b655725eafa393f4a9745d460374c9",
         ("Qwen3-4B-Instruct-2507-Q4_K_M.gguf", 2497281120, "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597")),
    File("vae.safetensors", "https://huggingface.co/Tongyi-MAI/Z-Image-Turbo/resolve/f332072aa78be7aecdf3ee76d5c247082da564a6/vae/diffusion_pytorch_model.safetensors",
         167666902, "f5b59a26851551b67ae1fe58d32e76486e1e812def4696a4bea97f16604d40a3"),
    File("RealESRGAN_x4plus_anime_6B.pth", "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
         17938799, "f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da"),
    File("program.zip", f"{_SD}win-vulkan-x64.zip", 23999917, "8deed846e8ca3d3aff009f64bbde37b23719b9484e8fd091382640bfecce694a") if WINDOWS else
    File("program.zip", f"{_SD}Linux-Ubuntu-24.04-x86_64-vulkan.zip", 40653433, "62a5d3f3913ec80cda499c2d2bd52e6d2e49eff6aa021dfbb2a5aa2bb8193d61") if LINUX else
    File("program.zip", f"{_SD}Darwin-macOS-26.7.3-arm64.zip", 49982121, "102e391f5a3cebfba1c31aa78d00bf3f26a6f5fcb013e5100797234af396a904")),
    memory=16 * 2**30)


def by_id(model_id: str) -> Model:
    m = next((m for m in (*HELPERS, *VISION, PAINTER) if m.id == model_id), None)
    if m is None:
        raise KeyError(model_id)
    return m


# --- where they are -------------------------------------------------------------

def _hub(repo: str) -> Path:
    home = os.environ.get("HF_HOME")
    return (Path(home) / "hub" if home else Path("~/.cache/huggingface/hub").expanduser()) / f"models--{repo.replace('/', '--')}"


def _earlier(model_id: str) -> tuple[Path, Path] | None:
    """Where earlier versions of SimpleCut, or the libraries themselves, put a model: (its folder, what to delete)."""
    if model_id == "faces" and MAC:
        d = Path("~/Library/Caches/SimpleCut/models").expanduser()
        return d, d
    if model_id == "beats":
        torch = Path(os.environ.get("TORCH_HOME") or "~/.cache/torch").expanduser() / "hub" / "checkpoints"
        return torch, torch / "beat_this-final0.ckpt"
    if model_id in ("sound", "speech"):
        repo, revision = _AST if model_id == "sound" else _WHISPER
        return _hub(repo) / "snapshots" / revision, _hub(repo)
    return None


def _whole(d: Path, m: Model) -> bool:
    if m.unpack:
        return (d / m.files[0].sha256[:12]).is_dir()
    try:
        return all((d / f.name).stat().st_size == f.size for f in m.files)
    except OSError:
        return False


def folder(models_dir: Path, m: Model) -> Path | None:
    """The folder that has all of a model's files, or None."""
    own = models_dir / m.id
    if _whole(own, m):
        return own
    before = _earlier(m.id)
    return before[0] if before and _whole(before[0], m) else None


def here(models_dir: Path, m: Model) -> int:
    """Bytes of it already on this computer, a half-finished download included."""
    if folder(models_dir, m):
        return m.size
    total = 0
    for f in m.files:
        for p in (models_dir / m.id / f.name, models_dir / m.id / f"{f.name}.part"):
            if p.exists():
                total += min(p.stat().st_size, f.size)
                break
    return total


def remove(models_dir: Path, m: Model) -> int:
    """Delete it wherever it is. Returns the bytes freed."""
    freed = here(models_dir, m)
    shutil.rmtree(models_dir / m.id, ignore_errors=True)
    before = _earlier(m.id)
    if before:
        if before[1].is_dir():
            shutil.rmtree(before[1], ignore_errors=True)
        else:
            before[1].unlink(missing_ok=True)
    return freed


def forget_parts(models_dir: Path, m: Model) -> None:
    """Delete what a cancelled download left."""
    d = models_dir / m.id
    if d.is_dir() and not _whole(d, m):
        shutil.rmtree(d, ignore_errors=True)


# --- getting them ---------------------------------------------------------------

_locks: dict[str, threading.Lock] = {}
_locks_lock = threading.Lock()


def _lock(path: Path) -> threading.Lock:
    with _locks_lock:
        return _locks.setdefault(str(path), threading.Lock())


def ensure(model_id: str, models_dir: Path | None = None) -> Path:
    """The folder with a model's files, downloaded now if they aren't here yet."""
    m, models_dir = by_id(model_id), models_dir or default_models_dir()
    found = folder(models_dir, m)
    if found:
        return found
    if not downloads_allowed():
        raise DownloadBlocked({"faces": "face", "beats": "beat tracking"}.get(m.id, m.id))
    logs.info("%s: downloading the model (once)", m.id)
    # Not a stage's own progress, only its chance to pause or cancel.
    return fetch(m, models_dir, lambda _: logs.progress(m.id))


def fetch(m: Model, models_dir: Path, tick: Tick = lambda n: None) -> Path:
    d = models_dir / m.id
    for f in m.files:
        download(f.url, d / f.name, f.size, f.sha256, tick)
    if m.unpack:
        _unpack(d, m.files[0], tick)
    return d


def _unpack(d: Path, f: File, tick: Tick) -> None:
    """Into a folder named after the file's checksum, which is there only when all of it is. An older version goes."""
    new = d / "new"
    for old in d.iterdir():
        if old.is_dir():
            shutil.rmtree(old, ignore_errors=True)
    with zipfile.ZipFile(d / f.name) as z:
        for part in z.infolist():
            if not part.filename.startswith(("torch/include/", "torch/share/")) and not part.filename.endswith(".lib"):  # for building with it
                z.extract(part, new)
                tick(0)
    replace_file(new, d / f.sha256[:12])
    (d / f.name).unlink(missing_ok=True)


def download(url: str, to: Path, size: int, sha256: str, tick: Tick = lambda n: None,
             client: httpx.Client | None = None) -> Path:
    """One file, carrying on from a `.part` left earlier, checked, and only then given its name."""
    part = to.with_name(to.name + ".part")
    with _lock(to):  # an analysis may need a model the download is already fetching
        if to.exists() and to.stat().st_size == size:
            return to
        to.parent.mkdir(parents=True, exist_ok=True)
        http = client or httpx.Client(timeout=httpx.Timeout(60, connect=20), follow_redirects=True, transport=transport)
        try:
            drops = 0
            while (have := part.stat().st_size if part.exists() else 0) < size:
                try:
                    _more(http, url, part, have, size, tick)
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    if code < 500 and code not in (408, 429):
                        raise DownloadFailed(f"{httpx.URL(url).host} no longer has this file (error {code})") from None
                except httpx.HTTPError:
                    pass
                now = part.stat().st_size if part.exists() else 0
                if now >= size:
                    break
                drops = 1 if now > have else drops + 1  # in a row, with nothing arriving between them
                if drops >= TRIES:
                    raise DownloadFailed(f"the connection to {httpx.URL(url).host} kept dropping. Resume carries on "
                                         "from where it stopped")
                _pause(min(2 ** drops, 30), tick)
        finally:
            if client is None:
                http.close()
        if part.stat().st_size != size or _sha256(part, tick) != sha256:
            part.unlink()
            raise DownloadFailed("a file arrived damaged and was deleted. Resume downloads it again")
        replace_file(part, to)
    return to


def _more(http: httpx.Client, url: str, part: Path, have: int, size: int, tick: Tick) -> None:
    with http.stream("GET", url, headers={"Accept-Encoding": "identity", **({"Range": f"bytes={have}-"} if have else {})}) as r:
        r.raise_for_status()
        again = have and r.status_code != 206  # the server sends it all again
        if again:
            tick(-have)
        got = 0 if again else have
        with part.open("wb" if again or not have else "ab") as f:
            for chunk in r.iter_raw():  # as it arrives: a buffer would be lost when the connection drops
                got += len(chunk)
                if got > size:
                    f.truncate(0)
                    raise DownloadFailed(f"{httpx.URL(url).host} sent a different file than expected")
                f.write(chunk)
                tick(len(chunk))


def _pause(seconds: float, tick: Tick) -> None:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        tick(0)
        time.sleep(0.2)


def _sha256(path: Path, tick: Tick) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK * 8):
            h.update(chunk)
            tick(0)
    return h.hexdigest()
