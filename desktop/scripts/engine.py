"""Puts everything the engine needs on Windows into vendor/engine, as engine.sh does on a Mac: a Python that runs from any
folder (python-build-standalone, which uv fetches), the libraries uv.lock pins, SimpleCut's own code, and ffmpeg.

    uv run --no-project --python 3.12 scripts/engine.py            what ships inside the app
    uv run --no-project --python 3.12 scripts/engine.py ffmpeg     only vendor/ffmpeg, for the tests and for development
"""
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
REPO, VENDOR = DESKTOP.parent, DESKTOP / "vendor"
OUT, FFMPEG = VENDOR / "engine", VENDOR / "ffmpeg"
PYTHON = "cpython-3.12.13-windows-x86_64-none"

# Gyan Doshi's build, which ffmpeg.org links to: GPL-3.0, one file each, with x264, zimg, vid.stab and NVENC
BUILD = "ffmpeg-8.1.2-essentials_build"
URL = f"https://github.com/GyanD/codexffmpeg/releases/download/8.1.2/{BUILD}.zip"
SHA = "db580001caa24ac104c8cb856cd113a87b0a443f7bdf47d8c12b1d740584a2ec"
# Microsoft's C++ runtime, which PyTorch and llama.cpp need and a new computer may not have
RUNTIME = "msvc-runtime==14.51.36231 --hash=sha256:89f70d1a37bb64164cdb09d02dd82d6b1400e1310be2995b4ed5a9f23efe2222"

# What only building against Python or testing the libraries needs
LEFT_OUT = ["include", "libs", "tcl", "Scripts", "BUILD", "pythonw.exe", "DLLs/tcl*.dll", "DLLs/tk*.dll", "DLLs/_tkinter.pyd", "DLLs/_test*.pyd",
            "Lib/EXTERNALLY-MANAGED", *(f"Lib/{d}" for d in ("test", "idlelib", "ensurepip", "tkinter", "turtledemo")),
            *(f"Lib/site-packages/{d}" for d in ("torch/include", "torch/share", "torch/bin", "torch/lib/*.lib", "pip", "pip-*.dist-info", "tests"))]
LONGEST = 170  # letters after "engine\": Windows stops at 260, and a long user name with the folders above takes 88


def ffmpeg() -> None:
    if (FFMPEG / "built-from").is_file() and (FFMPEG / "built-from").read_text() == SHA:
        return
    file = VENDOR / "src" / f"{BUILD}.zip"
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.is_file():
        part = file.with_suffix(".part")
        with urllib.request.urlopen(URL, timeout=60) as r, part.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.replace(file)
    with file.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            f.close()
            file.unlink()
            sys.exit(f"{file.name} isn't the file expected")
    FFMPEG.mkdir(exist_ok=True)
    with zipfile.ZipFile(file) as z:
        for inside, name in {"bin/ffmpeg.exe": "ffmpeg.exe", "bin/ffprobe.exe": "ffprobe.exe", "LICENSE": "LICENSE-ffmpeg", "README.txt": "README-ffmpeg.txt"}.items():
            (FFMPEG / name).write_bytes(z.read(f"{BUILD}/{inside}"))
    (FFMPEG / "built-from").write_text(SHA)


def remove(path: Path) -> None:
    shutil.rmtree(path) if path.is_dir() else path.unlink()


def engine() -> None:
    def run(*args: object, **more: object) -> None:
        subprocess.run([str(a) for a in args], check=True, **more)

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "bin").mkdir(parents=True)
    run("uv", "python", "install", "-q", "--install-dir", VENDOR / "python", "--no-bin", "--no-registry", PYTHON)
    home, python = OUT / "python", OUT / "python" / "python.exe"
    shutil.copytree(VENDOR / "python" / PYTHON, home)
    (home / "Lib/EXTERNALLY-MANAGED").unlink(missing_ok=True)

    needs = VENDOR / "requirements.txt"
    run("uv", "export", "-q", "--project", REPO, "--frozen", "--no-dev", "--extra", "ml", "--extra", "audio", "--no-emit-project", "-o", needs)
    needs.write_text(needs.read_text("utf-8") + RUNTIME + "\n", "utf-8")
    run("uv", "pip", "install", "-q", "--python", python, "--require-hashes", "--link-mode", "copy", "-r", needs)

    for name in ("engine", "spike"):
        shutil.copytree(REPO / name, OUT / name)
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        shutil.copy2(FFMPEG / name, OUT / "bin")
    (OUT / "licenses").mkdir()
    for name in ("LICENSE-ffmpeg", "README-ffmpeg.txt"):
        shutil.copy2(FFMPEG / name, OUT / "licenses")

    for pattern in LEFT_OUT:
        for path in list(home.glob(pattern)):
            remove(path)
    for path in [*OUT.rglob("__pycache__"), *OUT.rglob("*.pyi")]:
        remove(path)

    # Compile now: the app's own folder is not the place to write later. Unchecked, because copying changes the files' times.
    subprocess.run([str(python), "-m", "compileall", "-qq", "-j", "0", "--invalidation-mode", "unchecked-hash", str(home / "Lib"), str(OUT / "engine"), str(OUT / "spike")],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # some libraries carry files that aren't meant to compile
    run(python, "-B", "-c", "import engine.api, torch, cv2, transnetv2_pytorch, beat_this, faster_whisper, transformers", cwd=OUT,
        env={k: os.environ[k] for k in ("SYSTEMROOT", "TEMP", "USERPROFILE") if k in os.environ} | {"PATH": f"{OUT / 'bin'};{os.environ['SYSTEMROOT']}\\System32"})
    files = [p for p in OUT.rglob("*") if p.is_file()]
    longest = max((str(p.relative_to(OUT)) for p in files), key=len)
    if len(longest) > LONGEST:
        sys.exit(f"this path is too long for Windows: {longest}")
    print(f"{sum(p.stat().st_size for p in files) / 1e6:.0f} MB in {len(files)} files, the longest path {len(longest)} letters")


if __name__ == "__main__":
    ffmpeg()
    if sys.argv[1:] != ["ffmpeg"]:
        engine()
