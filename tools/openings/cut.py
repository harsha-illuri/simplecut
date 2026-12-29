"""Cuts a painted picture into its empty background and the separate things in front of it, and writes an opening.

    uv run python tools/openings/cut.py PICTURES_4K [key ...]

A picture has one plain background color, so what differs from it is a thing. Light falls off across paper, so the
background is fitted as a smooth surface first. Each thing keeps a soft edge with the background's color taken out of
it, and the background is rebuilt behind it with its own grain. Where things stand decides how they move, unless
themes.py says otherwise, and the largest calm rectangle is where the words go.
"""
import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[2])]
from engine.openings.pieces import FONTS, H, W, calm, cut, full, moves
from themes import ORDER, PAPERS, S, TUNE

ART = Path(__file__).parents[2] / "engine" / "openings" / "art"


def make(job: tuple[str, str]) -> str:
    key, src = job
    cv2.setNumThreads(2)
    name, group, _, _, ink, face, loose, air = S[key]
    tune = dict(TUNE.get(key, {}))
    im = cv2.imread(src)
    im = full(im)
    plate, parts, alpha = cut(im, **tune.pop("cut", {}))
    gone = tune.pop("drop", [])  # things that shouldn't be there: [x, y] near their middle, as parts of the frame
    parts = [p for p in parts if not any(np.hypot((p["x"] + p["w"] / 2) / W - x, (p["y"] + p["h"] / 2) / H - y) < 0.08 for x, y in gone)]
    out = ART / key
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    Image.fromarray(plate[..., ::-1]).save(out / "plate.webp", quality=82, method=6)
    whole = Image.fromarray(plate[..., ::-1])
    for p in parts:
        whole.paste(Image.fromarray(p["pic"]), (p["x"], p["y"]), Image.fromarray(p["pic"][..., 3]))
    whole.resize((480, 270), Image.Resampling.LANCZOS).save(out / "thumb.webp", quality=80, method=6)
    how, listed, bursts = tune.pop("parts", {}), [], tune.get("bursts")
    tune.pop("bursts", None)
    for i, p in enumerate(parts):
        does = how.get(i) or moves(p, loose)
        Image.fromarray(p["pic"]).save(out / f"{i}.webp", quality=84, alpha_quality=90, method=6)
        entry = {"file": f"{i}.webp", "x": p["x"], "y": p["y"], "w": p["w"], "h": p["h"], "moves": does}
        if does == "burst" and bursts:
            cx, cy = p["x"] + p["w"] / 2, p["y"] + p["h"] / 2
            b = min(bursts, key=lambda b: (b[0] * W - cx) ** 2 + (b[1] * H - cy) ** 2)
            entry["center"] = [round(b[0] * W), round(b[1] * H)]
        listed.append(entry)
    style = "paper" if key in PAPERS else "painted"
    text = {"font": face, **FONTS[face]}
    note = {"name": name, "group": group, "order": ORDER[key], "style": style, "box": calm(alpha, parts), "ink": ink, **text, "behind": style == "painted", "air": air, **tune, "parts": listed}
    (out / "about.json").write_text(json.dumps(note, indent=1) + "\n", encoding="utf-8")
    size = sum(f.stat().st_size for f in out.iterdir()) / 1e6
    return f"{key}: {len(parts)} pieces, {size:.1f} MB, " + " ".join(f"{i}:{p['moves']}" for i, p in enumerate(listed[:14]))


if __name__ == "__main__":
    src, keys = Path(sys.argv[1]), sys.argv[2:]
    jobs = [(k, str(src / f"{k}.png")) for k in (keys or S) if (src / f"{k}.png").exists()]
    with ProcessPoolExecutor(4) as pool:
        for line in pool.map(make, jobs):
            print(line, flush=True)
