"""Keeping what matters in the picture when the film has another shape than the footage.

A wide video fills a tall film by showing a third of its width. Which third: a few pictures a second are looked at for people,
faces and animals (YOLOX and YuNet, on this computer); the ones that matter in a clip are followed over its length; and the
window is laid so that they stay inside it. It stands still whenever one place will do. When they move too far for that, it
takes the calmest way that keeps them in. When they don't fit at all (a row of people), it shows more of the picture, and the
rest of the frame is a blurred copy, so nobody is cut off.

Boxes are in parts of the picture, 0 to 1. What comes out is a framing (engine/framing.py): `zoom`, and `path`, a list of
[seconds into the recording, x, y].
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

LOOKS_PER_S = 4
SIDE = 640  # what YOLOX looks at
FACE = "face"
# COCO's numbers for what a film is about, and how much each counts: a person before a dog, a dog before a parked car.
COUNTS = {0: 1.0, 14: 0.6, 15: 0.9, 16: 0.9, 17: 0.8, 18: 0.7, 19: 0.7, 20: 0.9, 21: 0.9, 22: 0.9, 23: 0.9,
          1: 0.3, 2: 0.3, 3: 0.35, 4: 0.5, 5: 0.3, 6: 0.4, 7: 0.3, 8: 0.45, 32: 0.2, 33: 0.4, 37: 0.3, 53: 0.25, 55: 0.5}
ANIMALS = range(14, 24)
SORT = {k: 0 if k == 0 else 1 if k in ANIMALS else 2 for k in COUNTS}  # a dog may look like a cat from behind
SURE = 0.4
ALSO = 0.35  # as important as this next to the most important one: it has to be in the picture too
SAME = 0.7  # as important as the most important one: nobody leaves one of these out
AIR = 0.92  # of the window, for those who matter
STILL_ROOM, MOVE_ROOM = 0.9, 0.6  # how near the window's edge they may come before it has to move; while it moves
FASTEST = 0.7  # windows a second


# --- looking ------------------------------------------------------------------------------

class Eyes:
    """Finds people, faces and animals in a picture."""

    def __init__(self, things: Path, faces: Path):  # read here: OpenCV on Windows can't open every path
        import cv2
        self.net = cv2.dnn.readNetFromONNX(np.fromfile(things, np.uint8))
        self.faces = cv2.FaceDetectorYN.create("onnx", np.fromfile(faces, np.uint8), np.zeros(0, np.uint8), (320, 320), 0.7, 0.3, 50)
        grid, size = [], []
        for step in (8, 16, 32):
            n = SIDE // step
            grid.append(np.stack(np.meshgrid(np.arange(n), np.arange(n)), -1).reshape(-1, 2) * step)
            size.append(np.full((n * n, 1), step))
        self._grid, self._step = np.concatenate(grid), np.concatenate(size)

    def see(self, frame: np.ndarray) -> list[list]:
        """[what, left, top, right, bottom, how sure] for each thing in a BGR picture."""
        import cv2
        h, w = frame.shape[:2]
        s = SIDE / max(h, w)
        pad = np.full((SIDE, SIDE, 3), 114, np.float32)
        small = cv2.resize(frame, (round(w * s), round(h * s)))
        pad[:small.shape[0], :small.shape[1]] = small
        self.net.setInput(pad.transpose(2, 0, 1)[None])
        got = self.net.forward()[0]
        kinds = np.array(list(COUNTS))
        of = got[:, 5 + kinds] * got[:, 4:5]
        best = of.argmax(1)
        sure = of[np.arange(len(of)), best]
        keep = sure > SURE
        mid, size = (got[keep, :2] * self._step[keep] + self._grid[keep]) / s, np.exp(got[keep, 2:4]) * self._step[keep] / s
        at = np.concatenate([mid - size / 2, size], 1)
        out = []
        for i in np.array(cv2.dnn.NMSBoxesBatched(at.tolist(), sure[keep].tolist(), [SORT[int(kinds[b])] for b in best[keep]], SURE, 0.5)).reshape(-1) if keep.any() else ():
            x, y, bw, bh = at[i]
            out.append([int(kinds[best[keep][i]]), *_within(x / w, y / h, (x + bw) / w, (y + bh) / h), round(float(sure[keep][i]), 2)])
        self.faces.setInputSize((w, h))
        _, rows = self.faces.detect(frame)
        for r in rows if rows is not None else ():
            out.append([FACE, *_within(r[0] / w, r[1] / h, (r[0] + r[2]) / w, (r[1] + r[3]) / h), round(float(r[-1]), 2)])
        return out


def _within(*box: float) -> list[float]:
    return [round(float(min(1, max(0, v))), 4) for v in box]


# --- who matters -----------------------------------------------------------------------------------

@dataclass
class Track:
    """One thing followed through a clip: picture number -> its whole box, and the part that must show."""
    kind: int
    whole: dict[int, tuple] = field(default_factory=dict)
    must: dict[int, tuple] = field(default_factory=dict)
    sure: list[float] = field(default_factory=list)
    face: int = 0


def _overlap(a: tuple, b: tuple) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    area = lambda r: (r[2] - r[0]) * (r[3] - r[1])  # noqa: E731
    return w * h / (area(a) + area(b) - w * h)


def _near(a: tuple, b: tuple, since: int) -> float:
    """1 in the same place, 0 too far to be the same thing. Small things move further for their size."""
    size = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1])
    far = np.hypot(a[0] + a[2] - b[0] - b[2], a[1] + a[3] - b[1] - b[3]) / 2
    return max(_overlap(a, b), 1 - far / (0.5 * size + 0.05 * since ** 0.5))


def _people(boxes: list[list]) -> list[tuple[int, tuple, tuple, float, bool]]:
    """(what, whole box, the part that must show, how sure, has a face) with each face given to its person."""
    faces, out = [b for b in boxes if b[0] == FACE], []
    for b in sorted((b for b in boxes if b[0] != FACE), key=lambda b: (b[3] - b[1]) * (b[4] - b[2])):
        x0, y0, x1, y1 = box = tuple(b[1:5])
        its = None
        if b[0] == 0:
            inside = [f for f in faces if x0 <= (f[1] + f[3]) / 2 <= x1 and y0 <= (f[2] + f[4]) / 2 <= y0 + 0.6 * (y1 - y0)]
            if inside:
                its = max(inside, key=lambda f: f[3] - f[1])
                faces.remove(its)
            w, h = x1 - x0, y1 - y0
            must = _around(its) if its else (x0 + 0.2 * w, y0, x1 - 0.2 * w, y0 + 0.4 * h)
        else:
            w, h = x1 - x0, y1 - y0
            must = (x0 + 0.15 * w, y0 + 0.05 * h, x1 - 0.15 * w, y1 - 0.2 * h)  # a big dog: not all of it has to show
        out.append((b[0], box, must, b[5], its is not None))
    for f in faces:  # so close that the rest of them wasn't seen as a person; a small one is a knot in a log
        if f[5] < 0.85 or f[3] - f[1] < 0.06:
            continue
        w, h = f[3] - f[1], f[4] - f[2]
        out.append((0, tuple(_within(f[1] - w, f[2] - 0.5 * h, f[3] + w, f[4] + 3 * h)), _around(f), f[5], True))
    return out


def _around(f: list) -> tuple:
    w, h = f[3] - f[1], f[4] - f[2]
    return tuple(_within(f[1] - 0.35 * w, f[2] - 0.6 * h, f[3] + 0.35 * w, f[4] + 0.3 * h))


def follow(seen: list[list[list]]) -> list[Track]:
    """Put the boxes of one picture after another together into things that last."""
    tracks: list[Track] = []
    for i, boxes in enumerate(seen):
        free = [t for t in tracks if i - max(t.whole) <= LOOKS_PER_S * 1.5]
        for kind, whole, must, sure, face in sorted(_people(boxes), key=lambda p: -p[3]):
            near = lambda t: _near(t.whole[max(t.whole)], whole, i - max(t.whole))  # noqa: B023, E731
            t = max((t for t in free if SORT[t.kind] == SORT[kind]), key=near, default=None)
            if t is None or near(t) < 0.15:
                t = Track(kind)
                tracks.append(t)
            else:
                free.remove(t)
            t.whole[i], t.must[i] = whole, must
            t.sure.append(sure)
            t.face += face
    return tracks


def weight(t: Track) -> float:
    boxes = np.array(list(t.whole.values()))
    size = float(np.mean(np.sqrt((boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1]))))
    middle = 1 - abs(float(np.mean(boxes[:, 0] + boxes[:, 2])) / 2 - 0.5)
    return COUNTS[t.kind] * size * float(np.mean(t.sure)) * middle * (1.3 if t.face * 3 > len(boxes) else 1)


def _each(t: Track, boxes: dict[int, tuple], pictures: int) -> np.ndarray:
    """A box for every picture from the first to the last it was seen in, steadied a little; not a number outside."""
    at = sorted(boxes)
    out = np.full((pictures, 4), np.nan)
    n = np.arange(at[0], at[-1] + 1)
    for k in range(4):
        line = np.interp(n, at, [boxes[i][k] for i in at])
        wide = np.pad(line, 2, mode="edge")
        out[n, k] = np.median([wide[j:j + len(line)] for j in range(5)], axis=0)  # one odd box doesn't count
    return out


def _edges(whole: np.ndarray, must: np.ndarray, there: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For every picture: the edges of what must show, and the middle of all of it. Not a number when that's nothing."""
    gone = (there <= 0)[..., None]
    lows, highs = (np.where(gone, far, b) for b, far in ((must[:, :, :2], np.inf), (must[:, :, 2:], -np.inf)))
    low, high = lows.min(0), highs.max(0)
    with np.errstate(invalid="ignore"):  # nothing there at all: that's what `none` is for
        middle = np.where(gone, np.inf, whole[:, :, :2]).min(0) / 2 + np.where(gone, -np.inf, whole[:, :, 2:]).max(0) / 2
    none = ~(there > 0).any(0)
    for x in (low, high, middle):
        x[none] = np.nan
    return low, high, middle


# --- where the window goes -----------------------------------------------------------------------------

def _calmest(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """The smoothest line that stays between two others."""
    x = np.clip(np.full(len(lo), (lo.max() + hi.min()) / 2), lo, hi)
    for _ in range(1500):  # each point goes to the middle of its neighbors, as far as it may
        for first in (0, 1):
            wide = np.concatenate([x[1:2], x, x[-2:-1]])
            x[first::2] = np.clip((wide[:-2] + wide[2:]) / 2, lo, hi)[first::2]
    k = np.hanning(LOOKS_PER_S + 3)[1:-1]
    pad = len(k) // 2
    return np.convolve(np.pad(x, pad, mode="edge"), k / k.sum(), "valid")


def _way(low: np.ndarray, high: np.ndarray, aim: np.ndarray, window: float) -> np.ndarray:
    """The window's middle for every picture, along one side of the recording: `low` and `high` are the edges of what must show."""
    a, b = window / 2, 1 - window / 2
    none = np.isnan(low)
    if b - a < 1e-3 or none.all():
        return np.full(len(low), 0.5 if none.all() else min(b, max(a, 0.5)))
    lo, hi = np.where(none, a, np.clip(high - window / 2, a, b)), np.where(none, b, np.clip(low + window / 2, a, b))
    both = (lo + hi) / 2
    lo, hi = np.minimum(lo, np.where(lo > hi, both, lo)), np.maximum(hi, np.where(lo > hi, both, hi))
    want = np.clip(np.where(none, both, aim), lo, hi)
    near = lambda s: (want - (want - lo) * s, want + (hi - want) * s)  # noqa: E731
    l, h = near(STILL_ROOM)
    l, h = np.where(none, a, l), np.where(none, b, h)
    if l.max() <= h.min():
        return np.full(len(low), min(h.min(), max(l.max(), float(np.median(want[~none])))))
    l, h = near(MOVE_ROOM)
    return _calmest(np.where(none, a, l), np.where(none, b, h))


def unsure(seen: list[list[list]]) -> bool:
    """Whether nobody was in sight for most of it, so that someone else has to say what it's about."""
    n, there = len(seen), set()
    for t in follow(seen):
        if SORT[t.kind] < 2 and len(t.whole) >= min(LOOKS_PER_S, n):
            there |= set(t.whole)
    return len(there) < 0.4 * n


def frame(seen: list[list[list]], times: list[float], picture: float, film: float, spots: list[list[float]] | None = None) -> dict:
    """How to frame a clip: `picture` and `film` are width over height. `spots`: what it's about when nobody is in sight for
    long, as a box in its first picture and one in its last."""
    fill = max(picture / film, film / picture)
    if fill < 1.01:
        return {}
    n = len(seen)
    chosen = [t for t in follow(seen) if len(t.whole) >= min(3, n)]
    if unsure(seen):
        chosen = [t for t in chosen if len(t.whole) >= 0.25 * n and not spots]
        if spots:
            first, last = (np.array(spots[i], float) for i in (0, -1))
            boxes = {i: tuple(first + (last - first) * i / max(1, n - 1)) for i in range(n)}
            chosen.append(Track(14, boxes, {i: (x0 + 0.15 * (x1 - x0), y0, x1 - 0.15 * (x1 - x0), y1) for i, (x0, y0, x1, y1) in boxes.items()}, [1.0]))
    if not chosen:
        return {"zoom": round(fill * 100, 1), "path": [[round(times[0], 2), 0, 0]], "why": "middle"}
    chosen = sorted(chosen, key=weight, reverse=True)[:12]
    heavy = np.array([weight(t) for t in chosen])
    whole, must = (np.array([_each(t, getattr(t, k), n) for t in chosen]) for k in ("whole", "must"))
    there = np.where(np.isnan(whole[:, :, 0]), 0, heavy[:, None])
    there[there < ALSO * there.max(0)] = 0  # what matters is decided moment by moment: first the dog, then who follows it
    side = 0 if picture > film else 1  # the side there's too much of
    share = 1 / fill  # of that side, when the picture fills the frame
    while True:
        low, high, aim = _edges(whole, must, there)
        needs = float(np.nan_to_num(np.nanpercentile(high[:, side] - low[:, side], 90))) / AIR
        least = np.where(there.any(0), np.where(there > 0, there, np.inf).min(0) / np.maximum(there.max(0), 1e-9), np.inf)
        if needs <= share * 1.25 or least.min() >= SAME:
            break
        there[there < SAME * there.max(0)] = 0  # rather than shrink the picture, leave out who matters less
    window = min(1.0, max(share, needs))
    if window < share * 1.08:
        window = share
    widest = min(1.0, window * 1.5)
    while True:
        # of the other side, all shows; a window that is wider than the frame's shape leaves room for the blurred copy
        ways = [np.full(n, 0.5), np.full(n, 0.5)]
        ways[side] = _way(low[:, side], high[:, side], aim[:, side], window)
        speed = np.abs(np.diff(ways[side])).max(initial=0) * LOOKS_PER_S
        if speed <= FASTEST * window or window >= widest:
            break
        window = min(widest, window * 1.15)
    room = (1 - window) / 2
    to = lambda way: np.round((way - 0.5) / room * 100, 1) + 0.0 if room > 1e-4 else np.zeros(n)  # noqa: E731
    along = to(ways[side])
    path = [[round(t, 2), *((float(v), 0) if side == 0 else (0, float(v)))] for t, v in zip(times, along)]
    return {"zoom": round(100 * fill * share / window, 1), "path": _fewer(path), "why": "follows" if np.ptp(along) > 0.5 else "still"}


def _fewer(path: list[list]) -> list[list]:
    """Only the points where the line bends."""
    out = path[:1]
    for i in range(1, len(path) - 1):
        (t0, x0, y0), (t, x, y), (t1, x1, y1) = out[-1], path[i], path[i + 1]
        k = (t - t0) / max(1e-6, t1 - t0)
        if abs(x0 + (x1 - x0) * k - x) + abs(y0 + (y1 - y0) * k - y) > 0.3:
            out.append(path[i])
    if len(path) > 1 and path[-1][1:] != out[0][1:] or len(out) > 1:
        out.append(path[-1])
    return out
