"""Builds a small library for the app's UI tests: one analysed event and a project with a story and a cut,
over the synthetic fixture clips. No model runs; the analysis files are written by hand.

    .venv/bin/python tests/ui_library.py <library dir>
"""

import functools
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from engine.library import Library  # noqa: E402
from spike import logs  # noqa: E402
from spike.config import Config  # noqa: E402
from spike.ingest import probe_file  # noqa: E402
from spike.system import WINDOWS  # noqa: E402

MEDIA = REPO / "tests" / "fixtures" / "media" / "trip"
CLIPS = [  # take, fixture clip, length, day, focus, what it shows
    ("T001", "osmo/DJI_20260302100000_0001_D.MP4", 24.0, "2026-03-02", "people", "Kids run along the beach"),
    ("T002", "osmo/DJI_20260302103000_0002_D.MP4", 10.0, "2026-03-02", "place", "Waves over the reef"),
    ("T003", "action/GX010042.MP4", 8.0, "2026-03-03", "people", "Everyone laughs at lunch"),
]


def add_faces(d: Path, segments: list[str]) -> None:
    """Two made-up people (random embeddings, plain coloured squares for crops) across the segments."""
    import cv2
    import numpy as np

    from spike.faces import cluster, encode
    rng = np.random.default_rng(3)
    people = [(rng.normal(size=128), (60, 120, 200)), (rng.normal(size=128), (200, 140, 60))]
    (d / "faces").mkdir(exist_ok=True)
    faces = []
    for k, (vec, colour) in enumerate(people):
        for i, seg in enumerate(segments):
            for j in range(2):  # two frames each
                fid = f"{seg}#{k}{j}"
                faces.append({"id": fid, "segment": seg, "take": seg.split(".")[0], "t": float(j), "box": [0, 0, 80, 80],
                              "score": 0.95, "emb": encode(vec + rng.normal(scale=0.3, size=128))})
                cv2.imwrite(str(d / "faces" / f"{fid}.jpg"), np.full((112, 112, 3), colour, np.uint8))
    (d / "faces.jsonl").write_text("".join(json.dumps(f) + "\n" for f in faces), encoding="utf-8")
    (d / "clusters.json").write_text(json.dumps(cluster(faces)), encoding="utf-8")


def same_file(at: Path, clip: Path) -> None:
    """The clip under another name, without a copy where that's possible."""
    if not WINDOWS:
        return at.symlink_to(clip)
    try:
        at.hardlink_to(clip)
    except OSError:  # on another drive
        shutil.copyfile(clip, at)


@functools.cache
def probed(clip: str) -> dict:
    """What ingest writes down about a fixture, as an event that links the fixture folder has it."""
    m = asdict(probe_file(MEDIA, MEDIA / clip, {}))
    return {**m, "path": f"trip/{clip}"}


def build(root: Path, copy_previews: bool = False) -> dict:
    logs.setup(None)
    lib = Library(root, Config())
    (root / "exports").mkdir(exist_ok=True)  # exports stay in the throwaway library, never ~/Movies
    lib.settings.update({"export_folder": str(root / "exports")})
    e = lib.create_event("Fixture trip")
    d = lib.event_dir(e["id"])
    lib.add_sources(e["id"], [str(MEDIA)])  # the fixture folder, linked as sources/trip
    (d / "proxies").mkdir(parents=True, exist_ok=True)
    takes, cat = [], []
    for take, clip, length, day, focus, summary in CLIPS:
        proxy = d / "proxies" / f"{take}.mp4"
        if copy_previews:  # real files, so Settings › Library has previews to clear
            shutil.copyfile(MEDIA / clip, proxy)
        else:
            same_file(proxy, MEDIA / clip)
        takes.append({"id": take, "camera": "Fixture", "created": f"{day}T10:00:00", "duration": length,
                      "parts": [{"path": f"trip/{clip}", "offset": 0.0, "duration": length}], "gps": None,
                      "orientation": "landscape", "hdr": None, "key": take, "proxy": f"proxies/{take}.mp4"})
        # the first recording has two segments, so the cut has unused footage to swap in
        pieces = [(0.0, length / 2, summary), (length / 2, length, "Kids dig in the sand")] if take == "T001" \
            else [(0.0, length, summary)]
        for n, (a, b, text) in enumerate(pieces, 1):
            cat.append({"id": f"{take}.{n:02d}", "take": take, "start": a, "end": b, "duration": b - a,
                        "time": f"{day}T10:0{n}:00+00:00", "stats": {"sharpness": 100.0},
                        "desc": {"summary": text, "brief_fit": 4, "focus": focus, "usable": True, "moment_type": "candid", "setting": "the coast", "place": None, "people": [], "emotion": "calm",
                                 "best_span": {"start": 1.0, "end": 4.0}}})
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")
    (d / "shots.jsonl").write_text("".join(json.dumps({"id": r["id"], "take": r["take"], "start": r["start"], "end": r["end"],
                                                       "kind": "shot", "shot_index": i}) + "\n" for i, r in enumerate(cat)), encoding="utf-8")
    (d / "audio.jsonl").write_text("".join(json.dumps({"id": r["id"], "events": [], "speech": [], "voice": []}) + "\n" for r in cat), encoding="utf-8")
    (d / "media.jsonl").write_text("".join(
        json.dumps({**probed(c[1]), "created": f"{c[3]}T10:00:00+00:00", "duration": c[2], "camera": "Fixture"}) + "\n" for c in CLIPS), encoding="utf-8")
    lib.x("insert into jobs (kind, target, state, created) values ('analyze', ?, 'done', 0)", (e["id"],))
    add_faces(d, [r["id"] for r in cat])

    p = lib.create_project("Fixture film", [e["id"]], "A short fixture film.", 2, 1)
    pd = lib.project_dir(p["id"])
    lib.assemble(p["id"])
    sample = json.loads((REPO / "tests" / "fixtures" / "story.sample.json").read_text(encoding="utf-8"))
    (pd / "story-proposal.json").write_text(json.dumps({k: sample[k] for k in
                                                        ("proposal", "questions", "answers", "notes", "places_ceiling")}), encoding="utf-8")
    lib.answer_story(p["id"], {"chapters": [1, 2], "minutes": [1, 2]})  # chapters Beach and March 3

    def slot(take, a, b, reason):
        return {"role": "moment", "shot": f"{take}.01", "in": a, "out": b, "take": take, "take_in": a, "take_out": b,
                "focus": "people", "reason": reason, "alternates": []}

    first = slot("T001", 1.0, 4.0, "the run")
    first["alternates"] = [{"shot": "T001.02", "in": 1.0, "out": 4.0, "take": "T001", "take_in": 13.0, "take_out": 16.0}]
    plan = {"title": "Fixture film", "must_include_coverage": [{"item": 1, "shot": "T001.01"}],
            "chapters": [
                {"name": "Beach", "slots": [first, slot("T002", 2.0, 4.0, "the reef")]},
                {"name": "March 3", "slots": [slot("T003", 1.0, 3.0, "the laugh")]}],
            "meta": {"model": "fixture", "runtime_s": 7.0, "places_share": 0.29, "people_share": 0.71, "problems": []}}
    (pd / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    add_music(lib, root / "music-files")
    return {"event": e["id"], "project": p["id"]}


def add_music(lib: Library, folder: Path) -> None:
    """Two synthetic click tracks, analysed."""
    from spike import ff
    folder.mkdir(parents=True, exist_ok=True)
    for name, bpm, secs, lic in (("Sunny fixture", 120, 20, "CC0"), ("Calm fixture", 80, 15, "CC BY 4.0")):
        period = 60 / bpm
        ff.ffmpeg("-f", "lavfi", "-i", f"aevalsrc=0.6*sin(2*PI*1000*t)*lt(mod(t\\,{period:.5f})\\,0.03):s=44100:d={secs}",
                  "-metadata", f"title={name}", "-metadata", "artist=Fixture band", "-metadata", f"comment={lic}",
                  "-c:a", "aac", "-b:a", "96k", folder / f"{name}.m4a")
    lib.music.add([str(folder)])
    for t in lib.music.pending():
        lib.music.analyse(t["id"], "onset")


def half_way(root: Path, event: str) -> None:
    """The event as it looks part of the way through describing (paused, so the engine leaves it alone): T001 is
    described, T002 isn't yet, and T003 is too dark to use."""
    d = root / "events" / event
    shots = [json.loads(line) for line in (d / "shots.jsonl").read_text(encoding="utf-8").splitlines()]
    for s in shots:
        s["junk"] = "black" if s["take"] == "T003" else None
    (d / "shots.jsonl").write_text("".join(json.dumps(s) + "\n" for s in shots), encoding="utf-8")
    (d / "catalog.jsonl").unlink()
    (d / "described.txt").write_text("".join(s["id"] + "\n" for s in shots if s["take"] == "T001"), encoding="utf-8")
    stages = [{"name": n, "state": st, "done": None, "total": None, "started": None, "finished": None, "summary": {}}
              for n, st in (("ingest", "done"), ("shots", "done"), ("audio", "done"), ("faces", "done"), ("describe", "pending"))]
    Library(root, Config()).x("update jobs set state = 'paused', started = 1, stages = ? where target = ?",
                              (json.dumps(stages), event))


DAYS = [f"2026-02-{d:02d}" for d in range(16, 29)] + [f"2026-03-{d:02d}" for d in range(1, 5)]
CAMERAS = ["DJI Osmo Pocket 3", "Insta360 X4 Air", "iPhone 17 Pro Max", "GoPro HERO13 Black"]
SAYS = ["Kids run along the beach and jump over the small waves", "Waves over the reef", "Everyone laughs at lunch",
        "A long walk through the old town to the harbour, looking for ice cream", "Turtle"]
CHAPTERS = ["Arriving", "First day at the beach", "The long drive to the volcano and back again", "Snorkelling", "Lunch",
            "A rainy day indoors", "Grandparents arrive", "Sunset", "Birthday", "Going home"]


def busy(root: Path, made: dict) -> None:
    """A library as it looks after a year: long names, many events, films, people, songs, machines and clips, some
    waiting and some failed. For finding what only breaks with real amounts of things."""
    lib = Library(root, Config())
    d0, first = lib.event_dir(made["event"]), lib.project_dir(made["project"])
    lib.people.name(made["event"], "c1", name="Bartholomew Featherstonehaugh")
    lib.people.name(made["event"], "c2", name="Mia")
    big = lib.create_event("Two weeks at the coast with everyone", "trip", "Both families, the grandparents for the second week")
    d = lib.event_dir(big["id"])
    lib.add_sources(big["id"], [str(MEDIA)])
    (d / "proxies").mkdir(parents=True, exist_ok=True)
    takes, cat = [], []
    for i in range(48):
        _, clip, length, *_ = CLIPS[i % 3]
        take, day = f"T{i + 1:03d}", DAYS[i * len(DAYS) // 48]
        same_file(d / "proxies" / f"{take}.mp4", MEDIA / clip)
        takes.append({"id": take, "camera": CAMERAS[i % 4], "created": f"{day}T{9 + i % 9:02d}:00:00", "duration": length,
                      "parts": [{"path": f"trip/{clip}", "offset": 0.0, "duration": length}], "gps": None,
                      "orientation": "portrait" if i % 5 == 4 else "landscape", "hdr": None, "key": take,
                      "proxy": f"proxies/{take}.mp4"})
        cat.append({"id": f"{take}.01", "take": take, "start": 0.0, "end": length, "duration": length,
                    "time": f"{day}T{9 + i % 9:02d}:00:00+00:00", "stats": {"sharpness": 100.0},
                    "desc": {"summary": SAYS[i % 5], "brief_fit": 3 + i % 3, "focus": ("people", "place")[i % 2],
                             "usable": i % 11 != 10, "moment_type": "candid", "best_span": {"start": 1.0, "end": 5.0}}})
    rows = {"catalog": cat, "shots": [{"id": r["id"], "take": r["take"], "start": 0.0, "end": r["end"], "kind": "shot", "shot_index": i}
                                      for i, r in enumerate(cat)],
            "audio": [{"id": r["id"], "events": [{"tag": t, "start": 1.0, "end": 3.0} for t in ("laughter", "children_playing")] if i % 4 == 0 else []} for i, r in enumerate(cat)],
            "media": [{**probed(CLIPS[i % 3][1]), "created": t["created"] + "+00:00", "duration": t["duration"] * 40, "camera": t["camera"]} for i, t in enumerate(takes)]}
    (d / "takes.json").write_text(json.dumps(takes), encoding="utf-8")
    for name, lines in rows.items():
        (d / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    add_faces(d, [r["id"] for r in cat[:6]])
    lib.x("insert into jobs (kind, target, state, created, finished) values ('analyze', ?, 'done', 0, 1)", (big["id"],))
    lib.markers.add(big["id"], "T002", 1.0, 4.0, "The moment the dog steals the sandwich off the picnic table")
    lib.markers.add(big["id"], "T005", 2.0)

    for i, (name, kind, state) in enumerate((("Sofia's 40th birthday party", "party", "done"), ("Odds and ends", "other", "failed"),
                                             ("November", "everyday", None), ("Weekend in the mountains", "trip", "paused"))):
        e = lib.create_event(name, kind)
        lib.add_sources(e["id"], [str(MEDIA)])
        if state == "done":
            shutil.copytree(d0, lib.event_dir(e["id"]), symlinks=True, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("sources"))
        if state:
            lib.x("insert into jobs (kind, target, state, created, started, error, stages) values ('analyze', ?, ?, 0, 1, ?, ?)",
                  (e["id"], state, "The AI machine stopped answering after 212 of 640 shots. Check that it's on, then try again."
                   if state == "failed" else None, json.dumps(
                       [{"name": n, "state": s, "done": None, "total": None, "started": None, "finished": None, "summary": {}}
                        for n, s in (("ingest", "done"), ("shots", "done"), ("describe", state))])))

    p = lib.create_project("Two weeks at the coast with everyone, the long version", [big["id"]],
                           "Mostly the kids and the grandparents, with enough of the sea to know where we were. Calm, and "
                           "in the order it happened.", 7, 10)
    pd = lib.project_dir(p["id"])
    lib.assemble(p["id"])
    shutil.copyfile(first / "story-proposal.json", pd / "story-proposal.json")
    lib.answer_story(p["id"], {"minutes": [1, 2]})
    shots = {json.loads(x)["take"]: json.loads(x) for x in (pd / "catalog.jsonl").read_text(encoding="utf-8").splitlines()}
    slots = [{"role": "moment", "shot": s["id"], "in": 1.0, "out": 3.0 + i % 4, "take": t, "take_in": 1.0, "take_out": 3.0 + i % 4,
              "focus": s["desc"]["focus"], "reason": "the best look at everyone together, and the light is good",
              "alternates": [{"shot": x["id"], "in": 1.0, "out": 3.0, "take": x["take"], "take_in": 1.0, "take_out": 3.0}
                             for x in list(shots.values())[40:43]] if i < 40 else []}
             for i, (t, s) in enumerate(list(shots.items())[:40])]
    (pd / "plan.json").write_text(json.dumps({
        "title": p["title"], "must_include_coverage": [],
        "chapters": [{"name": n, "slots": slots[i * 4:i * 4 + 4]} for i, n in enumerate(CHAPTERS)],
        "meta": {"model": "fixture", "runtime_s": 140.0, "places_share": 0.5, "people_share": 0.5, "problems": []}}), encoding="utf-8")
    for title in ("A birthday", "November, briefly", "Everything we did in the mountains that weekend", "Test"):
        lib.create_project(title, [big["id"], made["event"]] if title == "Test" else [made["event"]], "", 2, 3)
    lib.x("update music set title = 'Walking slowly home beside the river at night' where title = 'Sunny fixture'")
    lib.settings.add_machine({"name": "Gaming PC in the living room", "url": "http://127.0.0.1:9", "model": "Qwen4-35B-A3B-UD-Q4_K_XL"})


if __name__ == "__main__":
    made = build(Path(sys.argv[1]), copy_previews="--copy-previews" in sys.argv)
    if "--half" in sys.argv:
        half_way(Path(sys.argv[1]), made["event"])
    if "--busy" in sys.argv:
        busy(Path(sys.argv[1]), made)
    print(json.dumps(made))
