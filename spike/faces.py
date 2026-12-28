"""Faces: find the faces in every kept segment and describe each as a 128-number SFace embedding.

For each segment, three frames from its proxy go through OpenCV's YuNet detector; every clear face (score
0.85+, 36 px+) is aligned and embedded with SFace. Writes, in the run folder:

  faces.jsonl   one row per face: segment, take, time, box, score, embedding (base64 float16)
  faces/        a 112 px aligned crop per face, for naming people in the app (never logged or uploaded)
  clusters.json the event's faces grouped into likely-same-person clusters (see cluster())

Segments already processed are skipped, so a run resumes. Both models are small ONNX files from OpenCV Zoo,
downloaded once (spike/models.py). Logs carry counts only.

    uv run python -m spike.faces
"""

from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path

import numpy as np

from spike import logs
from spike.config import Config, load_config
from spike.files import read_text, write_text
from spike.ingest import load_takes
from spike.models import by_id, ensure
from spike.shots import load_segments

MIN_SCORE = 0.85
MIN_FACE_PX = 36
SAMPLES = (0.2, 0.5, 0.8)  # where in each segment to look
SAME_PERSON = 0.35  # mean pairwise SFace cosine for two groups to be one person (OpenCV: 0.363 per pair)
MINOR_FACES = 5  # a group smaller than this, in under 3 segments, is probably a passer-by


def encode(v: np.ndarray) -> str:
    return base64.b64encode(np.asarray(v, np.float16).tobytes()).decode()


def decode(s: str) -> np.ndarray:
    v = np.frombuffer(base64.b64decode(s), np.float16).astype(np.float32)
    return v / (np.linalg.norm(v) or 1.0)


class FaceModels:
    def __init__(self, cfg: Config):
        import cv2
        self.cv2 = cv2
        # as bytes: OpenCV can't open a file whose folder has an accent in its name on Windows
        yunet, sface = (np.fromfile(ensure("faces", cfg.models_dir) / f.name, np.uint8) for f in by_id("faces").files)
        none = np.zeros(0, np.uint8)
        self.detector = cv2.FaceDetectorYN.create("onnx", yunet, none, (320, 320), MIN_SCORE, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create("onnx", sface, none)

    def faces(self, frame: np.ndarray) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
        """(detection row, unit embedding, aligned 112 px crop) for each clear face in a BGR frame."""
        h, w = frame.shape[:2]
        self.detector.setInputSize((w, h))
        _, rows = self.detector.detect(frame)
        out = []
        for row in rows if rows is not None else []:
            if row[-1] < MIN_SCORE or min(row[2], row[3]) < MIN_FACE_PX:
                continue
            crop = self.recognizer.alignCrop(frame, row)
            emb = self.recognizer.feature(crop).reshape(-1).astype(np.float32)
            out.append((row, emb / (np.linalg.norm(emb) or 1.0), crop))
        return out


def find_faces(cfg: Config, models: FaceModels | None = None) -> dict:
    """Detect and embed faces in every kept segment not done yet; then cluster the event's faces."""
    import cv2
    run_dir = cfg.run_dir
    takes = {t.id: t for t in load_takes(run_dir)}
    segs = load_segments(run_dir)
    out_file, crops, done_file = run_dir / "faces.jsonl", run_dir / "faces", run_dir / "faces-done.json"
    crops.mkdir(exist_ok=True)
    done = set(json.loads(read_text(done_file))) if done_file.exists() else set()
    todo = [s for s in segs if s.id not in done and s.take in takes]
    t0 = time.monotonic()
    found = 0
    if todo:
        models = models or FaceModels(cfg)
        by_take: dict[str, list] = {}
        for s in todo:
            by_take.setdefault(s.take, []).append(s)
        n = 0
        with out_file.open("a", encoding="utf-8") as out:
            for take_id, ss in by_take.items():
                cap = cv2.VideoCapture(str(run_dir / takes[take_id].proxy))
                try:
                    for s in ss:
                        k = 0
                        for frac in SAMPLES:
                            t = s.start + (s.end - s.start) * frac
                            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
                            ok, frame = cap.read()
                            if not ok:
                                continue
                            for row, emb, crop in models.faces(frame):
                                fid = f"{s.id}#{k}"
                                k += 1
                                cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(crops / f"{fid}.jpg")  # not imwrite: accents, as above
                                out.write(json.dumps({"id": fid, "segment": s.id, "take": take_id, "t": round(t, 2),
                                                      "box": [round(float(x), 1) for x in row[:4]],
                                                      "score": round(float(row[-1]), 3), "emb": encode(emb)}) + "\n")
                                found += 1
                        done.add(s.id)
                        n += 1
                        logs.progress("faces", n, len(todo))
                    out.flush()
                    write_text(done_file, json.dumps(sorted(done)))
                finally:
                    cap.release()
    faces = load_faces(run_dir)
    clusters = cluster(faces)
    write_text(run_dir / "clusters.json", json.dumps(clusters, indent=1))
    summary = {"segments": len(segs), "looked_at": len(todo), "faces": len(faces), "new_faces": found,
               "clusters": len(clusters), "minor": sum(c["minor"] for c in clusters),
               "with_faces": len({f["segment"] for f in faces}), "seconds": round(time.monotonic() - t0, 1)}
    logs.info("faces: %d segments looked at, %d faces in %d segments, %d clusters (%d minor), %.0fs",
              summary["looked_at"], summary["faces"], summary["with_faces"], summary["clusters"], summary["minor"],
              summary["seconds"])
    return summary


def load_faces(run_dir: Path) -> list[dict]:
    f = run_dir / "faces.jsonl"
    return [json.loads(line) for line in read_text(f).splitlines() if line.strip()] if f.exists() else []


def cluster(faces: list[dict], threshold: float = SAME_PERSON) -> list[dict]:
    """Group faces that look like the same person: average-linkage clustering on cosine similarity, merging the
    closest pair of groups while their mean pairwise similarity is at least `threshold`. Two faces seen in the
    same frame are never the same person, so groups that share a frame never merge. With unit embeddings, the
    mean pairwise similarity of groups A and B is sum(A) . sum(B) / (|A| |B|), so each group is just its sum.
    Deterministic for the same faces. Groups are sorted by size and named c1, c2, ...; each lists its faces
    (best first), segments, and centroid, and whether it looks like a passer-by."""
    if not faces:
        return []
    embs = np.stack([decode(f["emb"]) for f in faces]).astype(np.float64)
    n = len(faces)
    sums = embs.copy()
    sizes = np.ones(n)
    frames = [{(f["segment"], f["t"])} for f in faces]
    members = [[i] for i in range(n)]
    alive = np.ones(n, bool)
    sim = embs @ embs.T
    for i in range(n):  # faces from one frame
        for j in range(i + 1, n):
            if frames[i] & frames[j]:
                sim[i, j] = sim[j, i] = -np.inf
    np.fill_diagonal(sim, -np.inf)
    while True:
        k = int(np.argmax(sim))
        a, b = divmod(k, n)
        if not np.isfinite(sim[a, b]) or sim[a, b] < threshold:
            break
        a, b = min(a, b), max(a, b)
        sums[a] += sums[b]
        sizes[a] += sizes[b]
        frames[a] |= frames[b]
        members[a] += members[b]
        alive[b] = False
        sim[b, :] = sim[:, b] = -np.inf
        row = (sums @ sums[a]) / (sizes * sizes[a])
        for j in np.nonzero(alive)[0]:
            if j != a and frames[a] & frames[j]:
                row[j] = -np.inf
        row[~alive] = -np.inf
        row[a] = -np.inf
        sim[a, :] = sim[:, a] = row
    groups = [(members[i], sums[i]) for i in np.nonzero(alive)[0]]
    groups.sort(key=lambda g: (-len(g[0]), min(faces[i]["id"] for i in g[0])))
    out = []
    for c, (idx, total) in enumerate(groups, 1):
        idx = sorted(idx, key=lambda i: (-faces[i]["score"] * faces[i]["box"][2], faces[i]["id"]))
        segs = sorted({faces[i]["segment"] for i in idx})
        out.append({"id": f"c{c}", "faces": [faces[i]["id"] for i in idx], "segments": segs,
                    "centroid": encode(total / np.linalg.norm(total)),
                    "minor": len(idx) < MINOR_FACES and len(segs) < 3})
    return out


@logs.quiet_main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    logs.add_common_args(p)
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    logs.setup(cfg.run_dir, a.local_debug, a.verbose)
    find_faces(cfg)
    return 0
