"""People: faces grouped per event, named once, recognised in every event. Synthetic embeddings only."""

import json
from pathlib import Path

import numpy as np
import pytest

from engine.library import Library
from engine.people import PeopleError
from spike import logs, models
from spike.config import Config
from spike.faces import cluster, encode

RNG = np.random.default_rng(7)
ANYA, MUM, STRANGER = (RNG.normal(size=128) for _ in range(3))


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config())


def face(fid, seg, take, who, noise=0.3):
    return {"id": fid, "segment": seg, "take": take, "t": 1.0, "box": [0, 0, 60, 60], "score": 0.9,
            "emb": encode(who + RNG.normal(scale=noise, size=128))}


def event_with_faces(lib, name, people):
    """people: list of (vector, number of segments). Writes faces.jsonl, clusters.json and a catalogue."""
    e = lib.create_event(name)
    d = lib.event_dir(e["id"])
    faces, cat, n = [], [], 0
    for k, (who, count) in enumerate(people):
        for i in range(count):
            n += 1
            seg = f"T{n:03d}.01"
            faces.append(face(f"{seg}#0", seg, f"T{n:03d}" if count > 1 else "T999", who))
            cat.append({"id": seg, "take": f"T{n:03d}", "start": 0, "end": 5, "desc": {"brief_fit": 4, "usable": True, "focus": "people"}})
    (d / "faces.jsonl").write_text("".join(json.dumps(f) + "\n" for f in faces), encoding="utf-8")
    (d / "clusters.json").write_text(json.dumps(cluster(faces)), encoding="utf-8")
    (d / "catalog.jsonl").write_text("".join(json.dumps(r) + "\n" for r in cat), encoding="utf-8")
    lib.x("insert into jobs (kind, target, state, created) values ('analyze', ?, 'done', 0)", (e["id"],))
    return e


def test_name_once_and_be_recognised_in_another_event(lib):
    tahoe = event_with_faces(lib, "Tahoe", [(ANYA, 5), (MUM, 3), (STRANGER, 1)])
    clusters = lib.people.event_clusters(tahoe["id"])
    assert [(c["face_count"], c["minor"]) for c in clusters] == [(5, False), (3, False), (1, True)]
    assert lib.people.new_people(tahoe["id"]) == 2  # the passer-by isn't counted
    mia = lib.people.name(tahoe["id"], "c1", name="Mia")
    lib.people.name(tahoe["id"], "c2", name="Mum")
    lib.people.ignore(tahoe["id"], "c3")
    assert lib.people.new_people(tahoe["id"]) == 0
    assert lib.people.name(tahoe["id"], "c1", name="mia")["id"] == mia["id"]  # same name, same person
    with pytest.raises(PeopleError):
        lib.people.name(tahoe["id"], "c2", name="  ")

    party = event_with_faces(lib, "Party", [(ANYA, 4), (STRANGER, 3)])  # 3 segments: worth naming
    got = {c["id"]: c for c in lib.people.event_clusters(party["id"])}
    assert got["c1"]["person"]["name"] == "Mia" and got["c1"]["how"] == "recognised"
    assert got["c2"]["person"] is None and got["c2"]["suggestion"] is None
    assert lib.people.segment_people(party["id"])["T001.01"] == ["Mia"]

    people = {p["name"]: p for p in lib.people.people()}
    assert people["Mia"]["events"] == sorted([tahoe["id"], party["id"]]) and people["Mia"]["segments"] == 9
    assert Path(people["Mia"]["face"]).as_posix().endswith("faces/T001.01#0.jpg")
    assert lib.summary(party["id"])["people"] == ["Mia"] and lib.summary(party["id"])["new_people"] == 1

    lib.people.unname(party["id"], "c1")  # not her after all
    assert lib.people.event_clusters(party["id"])[0]["person"] is None


def test_links_follow_the_faces_when_clusters_are_renumbered(lib):
    e = event_with_faces(lib, "Trip", [(MUM, 3), (ANYA, 5)])
    c_mum = next(c for c in lib.people.event_clusters(e["id"]) if c["face_count"] == 3)["id"]
    lib.people.name(e["id"], c_mum, name="Mum")
    # analysed again with more of Mum's faces: she is now the biggest cluster, c1
    d = lib.event_dir(e["id"])
    faces = [json.loads(x) for x in (d / "faces.jsonl").read_text(encoding="utf-8").splitlines()]
    faces += [face(f"T10{i}.01#0", f"T10{i}.01", f"T10{i}", MUM) for i in range(4)]
    (d / "clusters.json").write_text(json.dumps(cluster(faces)), encoding="utf-8")
    now = lib.people.event_clusters(e["id"])
    mum = next(c for c in now if c["person"])
    assert mum["face_count"] == 7 and mum["person"]["name"] == "Mum" and mum["how"] == "named"


def test_star_rename_merge_delete(lib):
    e = event_with_faces(lib, "Trip", [(ANYA, 3), (MUM, 3)])
    a = lib.people.name(e["id"], "c1", name="Mia")
    m = lib.people.name(e["id"], "c2", name="Mummy")
    assert lib.people.update(m["id"], name="Mum", starred=True)["starred"]
    assert [p["name"] for p in lib.people.people()] == ["Mum", "Mia"]  # starred first
    lib.people.merge(m["id"], a["id"])
    assert [p["name"] for p in lib.people.people()] == ["Mia"]
    assert {c["person"]["name"] for c in lib.people.event_clusters(e["id"])} == {"Mia"}
    lib.people.delete(a["id"])
    assert lib.people.people() == [] and all(c["person"] is None for c in lib.people.event_clusters(e["id"]))


def test_names_reach_the_planner(lib):
    from spike.plan import compact_catalog
    e = event_with_faces(lib, "Trip", [(ANYA, 2)])
    lib.people.name(e["id"], "c1", name="Mia")
    p = lib.create_project("Film", [e["id"]])
    lib.assemble(p["id"])
    rows = [json.loads(x) for x in (lib.project_dir(p["id"]) / "catalog.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["names"] == ["Mia"]
    row = {**rows[0], "duration": 5.0, "time": None,
           "desc": {"people": [{"who": "toddler"}], "best_span": {"start": 0, "end": 3}, "focus": "people",
                    "moment_type": "candid", "brief_fit": 4, "emotion": "joy", "summary": "s", "place": None}}
    assert "| Mia; toddler |" in compact_catalog([row])


def test_api_people(lib):
    from fastapi.testclient import TestClient

    from engine.api import create_app
    from engine.jobs import Runner
    e = event_with_faces(lib, "Trip", [(ANYA, 3)])
    app = create_app(lib, Runner(lib, keep_awake=False), token="t")
    c = TestClient(app, headers={"X-SimpleCut-Token": "t", "Host": "127.0.0.1"})
    assert c.get(f"/events/{e['id']}/people").json()[0]["face_count"] == 3
    pid = c.post(f"/events/{e['id']}/people/c1", json={"name": "Mia"}).json()["id"]
    assert c.post(f"/events/{e['id']}/people/c1", json={}).status_code == 409
    assert c.post(f"/events/{e['id']}/people/c9", json={"name": "x"}).status_code == 404
    assert c.patch(f"/people/{pid}", json={"starred": True}).json()["starred"] is True
    assert c.get("/people").json()[0]["segments"] == 3
    assert c.post(f"/events/{e['id']}/people/c1/ignore", json={"ignored": True}).status_code == 204
    assert c.delete(f"/people/{pid}").status_code == 204


def test_real_models_find_nothing_in_synthetic_frames(tmp_path):
    """The YuNet and SFace models load and run (no faces in a test pattern). Skipped until downloaded."""
    from spike import faces
    cfg = Config()
    if not models.folder(cfg.models_dir, models.by_id("faces")):
        pytest.skip("face models not downloaded")
    m = faces.FaceModels(cfg)
    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[::40] = 255
    assert m.faces(frame) == []


def test_faces_in_one_frame_are_never_one_person():
    # two people whose faces look alike, always filmed together: the same-frame rule keeps them apart
    twin = ANYA + RNG.normal(scale=0.5, size=128)
    faces = []
    for i in range(4):
        faces.append({**face(f"S{i}#0", f"S{i}", "T1", ANYA), "t": 1.0})
        faces.append({**face(f"S{i}#1", f"S{i}", "T1", twin), "t": 1.0})
    groups = cluster(faces)
    assert len(groups) == 2 and all(len({f.split("#")[0] for f in g["faces"]}) == 4 for g in groups)
    assert cluster(faces, threshold=-1)  # still two: no group may hold two faces from one frame
    assert len(cluster(faces, threshold=-1)) == 2


def test_starred_people_are_featured_by_default(lib):
    from test_story import CAT, PROPOSAL
    from spike.story import check_proposal, questions
    e = event_with_faces(lib, "Trip", [(ANYA, 3), (MUM, 3)])
    mia = lib.people.name(e["id"], "c1", name="Mia")
    lib.people.name(e["id"], "c2", name="Mum")
    lib.people.update(mia["id"], starred=True)
    p = lib.create_project("Film", [e["id"]])
    prop, notes = check_proposal(json.loads(json.dumps(PROPOSAL)), CAT)
    (lib.project_dir(p["id"]) / "story-proposal.json").write_text(json.dumps(
        {"proposal": prop, "questions": questions(prop, 0.3), "answers": {}, "notes": notes, "places_ceiling": 0.3}), encoding="utf-8")
    assert lib.answer_story(p["id"], {})["spec"]["featured"] == ["Mia"]
    assert lib.answer_story(p["id"], {"featured": ["Mum"]})["spec"]["featured"] == ["Mum"]  # the story's choice wins
