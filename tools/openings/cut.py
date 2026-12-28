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

sys.path.insert(0, str(Path(__file__).parent))
from themes import ORDER, PAPERS, S, TUNE

ART = Path(__file__).parents[2] / "engine" / "openings" / "art"
W, H = 3840, 2160
SHADE = 300  # how far from a thing its shadow can reach
FONTS = {"Fraunces": dict(weight=600, track=-0.015), "Bricolage": dict(weight=800, track=-0.03, lead=0.9), "Anton": dict(lead=1.08, track=0.005),
         "Gloock": {}, "Young_Serif": {}, "Instrument_Serif": dict(track=-0.015, lead=0.92), "Instrument_Serif_Italic": dict(track=-0.01, lead=0.92)}


def surface(lab: np.ndarray, near: float) -> np.ndarray:
    """The background's color everywhere, from the pixels that are clearly background."""
    small = cv2.resize(lab, (W // 16, H // 16), interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    y, x = np.mgrid[0:h, 0:w] / np.array([h, w]).reshape(2, 1, 1) - 0.5
    terms = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], 2).reshape(-1, 6)
    flat = small.reshape(-1, 3)
    grid = np.round(flat / 6).astype(int)
    _, inv, n = np.unique(grid, axis=0, return_inverse=True, return_counts=True)
    middle = np.median(flat[inv.ravel() == n.argmax()], 0)
    fitted = np.tile(middle, (len(flat), 1))
    for reach in (near * 1.8, near * 1.4, near, near):
        mine = np.linalg.norm(flat - fitted, axis=1) < reach
        k = np.linalg.lstsq(terms[mine], flat[mine], rcond=None)[0]
        fitted = terms @ k
    return cv2.resize(fitted.reshape(h, w, 3).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)


def cut(im: np.ndarray, *, near=12.0, lo=7.0, hi=20.0, small=0.00025, join=21, groups=None):
    f = im.astype(np.float32)
    lab = cv2.cvtColor(f / 255, cv2.COLOR_BGR2LAB)
    base = surface(lab, near)
    calm = cv2.bilateralFilter(lab, 9, 10, 5)
    away = np.linalg.norm((calm - base) * (0.9, 1, 1), axis=2)
    alpha = np.clip((away - lo) / (hi - lo), 0, 1).astype(np.float32)
    # what's inside a thing belongs to it, even where its color is the background's
    n, label, stats, _ = cv2.connectedComponentsWithStats((alpha < 0.5).astype(np.uint8), connectivity=4)
    inside = [i for i in range(1, n) if stats[i][4] < 0.012 * W * H]
    if inside:
        alpha = np.maximum(alpha, cv2.GaussianBlur(np.isin(label, inside).astype(np.float32), (0, 0), 1.2))
    solid = (alpha > 0.5).astype(np.uint8)
    joined = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (join, join)))
    n, label, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    keep = [i for i in range(1, n) if stats[i][4] > small * W * H]
    # the background on its own: the smooth surface with the picture's grain
    ground = np.clip(cv2.cvtColor(base, cv2.COLOR_LAB2BGR) * 255, 1, 254)
    free = cv2.dilate((alpha > 0.02).astype(np.uint8), np.ones((31, 31), np.uint8)) == 0
    grain = (f - cv2.GaussianBlur(f, (0, 0), 6))[free]
    rng = np.random.default_rng(1)
    noise = cv2.GaussianBlur(rng.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 1.4)
    noise *= min(3.0, float(grain.std()) if len(grain) else 1.0) / noise.std()
    plate = np.clip(ground + noise[..., None], 0, 255).astype(np.uint8)
    # every pixel goes to the thing it's nearest
    mine = np.isin(label, keep)
    dist, near_px = cv2.distanceTransformWithLabels((~mine).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    owner = np.zeros(near_px.max() + 1, np.int32)
    owner[near_px[mine]] = label[mine]
    own = owner[near_px]
    # a shadow or a glow goes with the thing that throws it, fading out: no more alpha than its color needs
    shade = cv2.GaussianBlur(f, (0, 0), 5)
    needs = np.maximum((ground - shade) / ground, (shade - ground) / (255 - ground)).max(2)
    strength = np.linalg.norm(cv2.GaussianBlur(lab, (0, 0), 5) - base, axis=2)
    fades = np.clip(1 - dist / SHADE, 0, 1) ** 0.7
    needs = np.clip(needs * 1.05, 0, 1) * np.clip((strength - 1.0) / 3, 0, 1) * fades * (dist > 0)
    alpha = np.where(dist < 24, alpha, 0)
    soft = needs > alpha
    alpha = np.maximum(alpha, needs).astype(np.float32)
    a = alpha[..., None]
    clean = np.clip((np.where(soft[..., None], shade, f) - ground * (1 - a)) / np.maximum(a, 0.004), 0, 255)
    sets = [[i] for i in keep]
    if groups:  # the rays of one firework are one thing
        gather = [[] for _ in groups]
        rest = []
        for i in keep:
            x, y, w, h, area = stats[i]
            d = [np.hypot(x + w / 2 - gx * W, y + h / 2 - gy * H) / (r * H) for gx, gy, r in groups]
            if min(d) < 1 and area < 0.12 * W * H and y + h < H - 8:
                gather[int(np.argmin(d))].append(i)
            else:
                rest.append([i])
        sets = rest + [g for g in gather if g]
    parts = []
    for ids in sets:
        x0, y0 = min(stats[i][0] for i in ids), min(stats[i][1] for i in ids)
        x1, y1 = max(stats[i][0] + stats[i][2] for i in ids), max(stats[i][1] + stats[i][3] for i in ids)
        x0, y0, x1, y1 = max(0, x0 - SHADE), max(0, y0 - SHADE), min(W, x1 + SHADE), min(H, y1 + SHADE)
        shown = alpha[y0:y1, x0:x1] * np.isin(own[y0:y1, x0:x1], ids)
        ys, xs = np.where((shown > 0.012).any(1))[0], np.where((shown > 0.012).any(0))[0]
        x0, y0, x1, y1, shown = x0 + xs[0], y0 + ys[0], x0 + xs[-1] + 1, y0 + ys[-1] + 1, shown[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
        box = np.s_[y0:y1, x0:x1]
        parts.append(dict(pic=np.dstack([clean[box][..., ::-1], shown * 255]).astype(np.uint8), x=int(x0), y=int(y0), w=int(x1 - x0), h=int(y1 - y0),
                          area=sum(int(stats[i][4]) for i in ids) / (W * H), grouped=bool(groups) and any(set(ids) == set(g) for g in gather if g)))
    return plate, sorted(parts, key=lambda p: -p["area"]), alpha


def moves(p: dict, loose: str) -> str:
    left, right, top, bottom = p["x"] < 30, p["x"] + p["w"] > W - 30, p["y"] < 30, p["y"] + p["h"] > H - 30
    if p["grouped"]:
        return "burst"
    if left and right and top:
        return "frame"
    if bottom:
        return "ground"
    if top and loose == "hang" or top and not (left or right):
        return "hang"
    if left or right:
        return "branch" if p["area"] > 0.006 else loose if loose not in ("burst", "still") else "float"
    return loose if loose != "burst" else "still"


def calm(alpha: np.ndarray, parts: list[dict]) -> list[float]:
    """The best empty rectangle: large, near the middle, wider than tall."""
    gw, gh = 64, 36
    full = cv2.resize((alpha > 0.4).astype(np.float32), (gw, gh), interpolation=cv2.INTER_AREA)
    sums = np.pad((full > 0.04).astype(int).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    best, box = -1.0, (0.2, 0.3, 0.6, 0.4)
    for y0 in range(3, gh - 8):
        for y1 in range(y0 + 7, gh - 2):
            for x0 in range(4, gw - 18):
                for x1 in range(x0 + 18, gw - 3):
                    taken = sums[y1, x1] - sums[y0, x1] - sums[y1, x0] + sums[y0, x0]
                    w, h = x1 - x0, y1 - y0
                    if taken > 0.012 * w * h:
                        continue
                    off = abs((x0 + x1) / 2 / gw - 0.5) + 0.7 * abs((y0 + y1) / 2 / gh - 0.47)
                    score = min(w, 44) ** 0.9 * min(h, 19) * (1 - 0.9 * off)
                    if score > best:
                        best, box = score, (x0 / gw, y0 / gh, w / gw, h / gh)
    x, y, w, h = box
    return [round(v, 3) for v in (x + 0.02, y + 0.03, w - 0.04, h - 0.06)]


def make(job: tuple[str, str]) -> str:
    key, src = job
    cv2.setNumThreads(2)
    name, group, _, _, ink, face, loose, air = S[key]
    tune = dict(TUNE.get(key, {}))
    im = cv2.imread(src)
    if im.shape[:2] != (H, W):
        s = max(W / im.shape[1], H / im.shape[0])
        im = cv2.resize(im, (round(im.shape[1] * s), round(im.shape[0] * s)), interpolation=cv2.INTER_LANCZOS4)
        y, x = (im.shape[0] - H) // 2, (im.shape[1] - W) // 2
        im = im[y:y + H, x:x + W]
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
