"""A clip's color: what the sliders, looks and Auto mean, as one table of colors (a 3D LUT).

This is the only place that knows. The preview, the thumbnails and the export all use the table made here, so what
you see is what's exported. A slot in the plan carries {"color": {name: -100..100, "look": name, "auto": bool}}.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from spike.files import read_text
from spike import ff
from spike.system import replace_file

VERSION = 1  # part of a table's file name: change it when the math changes
SIZE = 33
LIGHT = ("exposure", "contrast", "highlights", "shadows", "whites", "blacks")
TONE = ("temperature", "tint", "vibrance", "saturation", "hue")
SLIDERS = LIGHT + TONE
LOOKS: dict[str, dict] = {
    "warm": {"temperature": 28, "tint": 4, "contrast": 8, "vibrance": 12},
    "cool": {"temperature": -26, "contrast": 8, "vibrance": 6},
    "vivid": {"contrast": 22, "vibrance": 38, "saturation": 8, "whites": 10},
    "soft": {"contrast": -22, "blacks": 22, "highlights": -18, "saturation": -12, "temperature": 6},
    "film": {"contrast": 14, "blacks": 38, "highlights": -22, "saturation": -14, "split": 1},
    "bw": {"saturation": -100, "contrast": 24, "blacks": -8},
}
WEIGHTS = np.array([0.2126, 0.7152, 0.0722], np.float32)


def clean(values: dict) -> dict:
    """Only what we know, inside its range, and nothing that does nothing."""
    out = {}
    for k, v in values.items():
        if k in SLIDERS:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not np.isfinite(v):
                raise ValueError(f"{k} must be a number")
            if v := int(round(max(-100, min(100, v)))):
                out[k] = v
        elif k == "look":
            if v is not None and v not in LOOKS:
                raise ValueError(f"there is no look called {v!r}")
            if v:
                out[k] = v
        else:
            raise ValueError(f"unknown color setting {k!r}")
    return out


def of(slot: dict) -> dict:
    """What a clip in the plan is colored with, without the bookkeeping."""
    return clean({k: v for k, v in (slot.get("color") or {}).items() if k in SLIDERS or k == "look"})


def _grade(rgb: np.ndarray, v: dict) -> np.ndarray:
    a = lambda k: v.get(k, 0) / 100  # noqa: E731
    x = rgb
    if v.get("exposure") or v.get("temperature") or v.get("tint"):
        light = np.power(x, 2.2)
        gain = np.exp2(np.array([0.35 * a("temperature") + 0.1 * a("tint"), -0.2 * a("tint"),
                                 -0.35 * a("temperature") + 0.1 * a("tint")], np.float32))
        gain = gain / float(gain @ WEIGHTS) * 2 ** (2 * a("exposure"))
        # brighter: a shoulder, so white stays white instead of everything near it burning out; darker: plain light
        up = light * gain * (1 + light / gain) / (1 + light * gain)
        x = np.power(np.where(gain >= 1, up, light * gain), 1 / 2.2)
    if s := a("shadows"):
        x = x + (1.6 if s > 0 else 0.9) * s * x * (1 - x) ** 3
    if h := a("highlights"):
        x = x + (0.9 if h > 0 else 1.6) * h * (1 - x) * x ** 3
    x = x + 0.12 * a("blacks") * (1 - x) ** 4 + 0.12 * a("whites") * x ** 4
    x = np.clip(x, 0, 1)
    if c := a("contrast"):
        x = x + (0.9 if c > 0 else 0.6) * c * (x * x * (3 - 2 * x) - x)
    luma = (x @ WEIGHTS)[..., None]
    if v.get("hue"):
        t = np.radians(60 * a("hue"))
        y = np.array([[0.299, 0.587, 0.114], [0.596, -0.274, -0.322], [0.211, -0.523, 0.312]])
        turn = np.array([[1, 0, 0], [0, np.cos(t), -np.sin(t)], [0, np.sin(t), np.cos(t)]])
        x = x @ (np.linalg.inv(y) @ turn @ y).T.astype(np.float32)
    amount = 1 + a("saturation")
    if v.get("vibrance"):  # the pale colors most, so skin and what is already strong stay as they are
        amount = amount * (1 + a("vibrance") * (1 - np.clip(x.max(-1) - x.min(-1), 0, 1))[..., None])
    x = luma + (x - luma) * amount
    if v.get("split"):  # a little teal in the shadows, a little orange in the light
        x = x + 0.035 * v["split"] * ((1 - luma) * np.array([-1, 0.2, 0.8]) + luma * np.array([1, 0.1, -1])) * 4 * luma * (1 - luma)
    return np.clip(x, 0, 1).astype(np.float32)


@functools.lru_cache(maxsize=256)
def _table(key: str) -> np.ndarray:
    v = json.loads(key)
    n = np.linspace(0, 1, SIZE, dtype=np.float32)
    b, g, r = np.meshgrid(n, n, n, indexing="ij")  # red runs fastest, as in a .cube file and in a texture
    x = np.stack([r, g, b], -1)
    if any(k in SLIDERS for k in v):
        x = _grade(x, v)
    if v.get("look"):
        x = _grade(x, LOOKS[v["look"]])
    x.flags.writeable = False
    return x


def _key(values: dict) -> str:
    return json.dumps(clean(values), sort_keys=True)


def table(values: dict) -> np.ndarray:
    """33 x 33 x 33 colors, [blue][green][red], for every color there is what it becomes."""
    return _table(_key(values))


_making = threading.Lock()


def cube(values: dict, folder: Path) -> Path:
    """The same table as a .cube file, for ffmpeg."""
    key = _key(values)
    out = folder / f"{hashlib.sha1(f'{VERSION}|{key}'.encode()).hexdigest()[:16]}.cube"
    with _making:  # two at once would replace a file ffmpeg already reads, which Windows refuses
        if not out.exists():
            folder.mkdir(parents=True, exist_ok=True)
            tmp = out.with_suffix(f".{os.getpid()}.{id(key)}.tmp")
            with tmp.open("w", encoding="utf-8") as f:
                f.write(f"LUT_3D_SIZE {SIZE}\n")
                np.savetxt(f, _table(key).reshape(-1, 3), fmt="%.6f")
            replace_file(tmp, out)
    return out


# --- Auto -------------------------------------------------------------------------------

def _towards(have: float, want: float, most: float) -> float:
    return max(-most, min(most, want - have))


def suggest(frames: np.ndarray) -> dict:
    """Gentle corrections that bring a clip's brightness and white near the others'. A dark evening stays an evening
    and a sunset stays warm."""
    if not len(frames):
        return {}
    x = frames.reshape(-1, 3).astype(np.float32) / 255
    luma = x @ WEIGHTS
    low, middle, high = (float(p) for p in np.percentile(luma, (2, 50, 98)))
    if high - low < 0.05:  # a wall, a lens cap: nothing to go by
        return {}
    night = middle < 0.13 or high < 0.45
    stops = 0.5 * 2.2 * np.log2(0.44 / max(middle, 0.02))
    if high > 0.96 and stops > 0:
        stops *= 0.6  # bright parts are at their limit already
    out = {"exposure": _towards(0, stops, 0.2 if night else 0.6) * 50}
    if low > 0.07:
        out["blacks"] = -min(60.0, (low - 0.04) / 0.12 * 70)
    if high < 0.88 and not night:
        out["whites"] = min(50.0, (0.92 - high) / 0.12 * 60)
    grey = x[(luma > 0.2) & (luma < 0.92) & (x.max(-1) - x.min(-1) < 0.22)]
    if len(grey) > 0.12 * len(x) and not night:
        r, g, b = np.power(np.clip(grey, 0.01, 1), 2.2).mean(0)
        blue = float(np.log2(b / r)) / 0.7 * 100 * 0.5
        green = float(np.log2(g / np.sqrt(r * b))) / 0.3 * 100 * 0.4
        out["temperature"] = max(-8.0, min(25.0, blue))
        out["tint"] = max(-12.0, min(12.0, green))
    return clean({k: v for k, v in out.items() if abs(v) >= 4})


def measure(proxy: Path, start: float, end: float) -> dict:
    """What Auto would do to these seconds of a preview."""
    length = max(0.2, end - start)
    return suggest(ff.read_frames(proxy, width=96, height=54, fps=min(5.0, 6 / length), start=start, duration=length))


def fill(plan: dict, project_dir: Path) -> None:
    """Auto for the clips that want it and don't have it yet: new ones, and ones that show another shot now."""
    todo = []
    for ch in plan["chapters"]:
        for sl in ch["slots"]:
            c = sl.get("color")
            if (c is None and plan.get("auto_color")) or (c and c.get("auto") and c.get("of") != sl["shot"]):
                todo.append(sl)
    if not todo:
        return
    proxies = {t["id"]: project_dir / t["proxy"] for t in json.loads(read_text(project_dir / "takes.json"))}

    def one(sl: dict) -> dict | None:
        try:
            return measure(proxies[sl["take"]], sl["take_in"], sl["take_out"])
        except (KeyError, ff.FFmpegError, ValueError):
            return None  # its preview was cleared: leave it as it is, and try at the next change

    with ThreadPoolExecutor(4) as pool:
        for sl, got in zip(todo, pool.map(one, todo)):
            if got is not None:
                look = (sl.get("color") or {}).get("look")
                sl["color"] = {**got, **({"look": look} if look else {}), "auto": True, "of": sl["shot"]}
