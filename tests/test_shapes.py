"""Films that aren't wide: what stays in the picture, and that the preview, the cut and the export agree on it. People here are
made-up boxes; no model runs."""

import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from engine import follow, framing, openings, titles
from engine.api import create_app
from engine.jobs import Runner
from engine.library import Library, LibraryError
from spike import models, reframe
from spike.config import Config
from test_clips import clip, render, source

WIDE, TALL, CLASSIC = 16 / 9, 9 / 16, 4 / 3
N = 24  # six seconds


def person(x, w=0.1, top=0.2, bottom=0.95, kind=0):
    return [kind, x - w / 2, top, x + w / 2, bottom, 0.9]


def framed(seen, film=TALL, picture=WIDE, **more):
    return reframe.frame(seen, [k / reframe.LOOKS_PER_S for k in range(len(seen))], picture, film, **more)


def window(f, t, picture=WIDE, film=TALL):
    """What shows at a moment: left, top, right, bottom, in parts of the picture."""
    ts, xs, ys = zip(*f["path"])
    ph = min(film / picture, 1)  # the picture as large as it fits on the film's frame, which is 1 high
    pw = picture * ph
    w = framing.window({"zoom": f["zoom"], "x": np.interp(t, ts, xs), "y": np.interp(t, ts, ys)}, pw, ph, film, 1)
    return 0.5 + (w.x - w.w / 2) / pw, 0.5 + (w.y - w.h / 2) / ph, 0.5 + (w.x + w.w / 2) / pw, 0.5 + (w.y + w.h / 2) / ph


def middle_shows(f, seen, who=0, **shape):
    """Whether the middle of somebody is in the picture, for every moment."""
    for k, boxes in enumerate(seen):
        left, top, right, bottom = window(f, k / reframe.LOOKS_PER_S, **shape)
        if len(boxes) > who and not left <= (boxes[who][1] + boxes[who][3]) / 2 <= right:
            return False
    return True


# --- who stays in the picture ---------------------------------------------------------------------

@pytest.mark.parametrize("film", [TALL, CLASSIC])
@pytest.mark.parametrize("x", [0.1, 0.5, 0.88])
def test_someone_who_stands_still_is_in_a_still_picture(film, x):
    seen = [[person(x + 0.004 * (k % 2))] for k in range(N)]
    f = framed(seen, film)
    assert f["why"] == "still" and len(f["path"]) == 1
    assert f["zoom"] == pytest.approx(100 * WIDE / film, abs=0.1), "it fills the frame"
    assert middle_shows(f, seen, film=film)


def test_someone_who_walks_through_is_followed_without_jumps():
    seen = [[person(0.1 + 0.8 * k / (N - 1))] for k in range(N)]
    f = framed(seen)
    assert f["why"] == "follows" and middle_shows(f, seen)
    lefts = np.array([window(f, t / 30)[0] for t in range(30 * (N - 1) // 4)])
    steps = np.diff(lefts)
    assert steps.min() > -1e-3, "never back and forth"
    assert np.abs(np.diff(steps)).max() < 0.004, "it speeds up and slows down gently"


def test_a_small_step_to_the_side_doesnt_move_the_picture():
    seen = [[person(0.45 + 0.1 * np.sin(k / 3))] for k in range(N)]
    f = framed(seen)
    assert f["why"] == "still" and middle_shows(f, seen)


def test_a_row_of_people_is_shown_whole():
    seen = [[person(x) for x in (0.15, 0.35, 0.6, 0.85)] for _ in range(N)]
    f = framed(seen)
    assert f["zoom"] < 150, "smaller, with a blurred copy around it"
    assert all(middle_shows(f, seen, who) for who in range(4))
    assert framed(seen, CLASSIC)["zoom"] <= 133.4 and all(middle_shows(framed(seen, CLASSIC), seen, who, film=CLASSIC) for who in range(4))


def test_people_far_behind_dont_make_the_picture_small():
    seen = [[person(0.3, 0.2, 0.05, 1), person(0.92, 0.015, 0.45, 0.52)] for _ in range(N)]
    f = framed(seen)
    assert f["zoom"] > 300 and middle_shows(f, seen)


def test_a_dog_first_and_then_who_follows_it():
    seen = [[person(0.2, 0.15, 0.6, 0.95, kind=16)] if k < N // 2 else [person(0.75, 0.2, 0.1, 1)] for k in range(N)]
    assert middle_shows(framed(seen), seen)


def test_someone_missed_for_a_moment_or_a_wrong_box_changes_nothing():
    steady = [[person(0.7)] for _ in range(N)]
    gaps = [b if k % 5 else [] for k, b in enumerate(steady)]
    odd = [b if k != 9 else [*b, person(0.05, 0.12)] for k, b in enumerate(steady)]
    for seen in (gaps, odd):
        assert framed(seen)["path"][0][1] == pytest.approx(framed(steady)["path"][0][1], abs=3) and framed(seen)["why"] == "still"


def test_a_face_so_close_that_nobody_was_seen():
    f = framed([[[reframe.FACE, 0.6, 0.2, 0.8, 0.7, 0.95]] for _ in range(N)])
    left, _, right, _ = window(f, 1)
    assert left <= 0.6 and right >= 0.8


def test_with_nobody_in_sight_the_ai_says_where_or_its_the_middle():
    nobody = [[] for _ in range(N)]
    assert reframe.unsure(nobody) and not reframe.unsure([[person(0.5)]] * N)
    assert framed(nobody)["path"] == [[0, 0, 0]] and framed(nobody)["why"] == "middle"
    f = framed(nobody, spots=[[0.7, 0.3, 0.9, 0.7]] * 2)
    left, _, right, _ = window(f, 1)
    assert left < 0.75 and right > 0.85


def test_an_upright_video_in_a_wide_and_in_a_classic_film_moves_up_and_down():
    seen = [[person(0.5, 0.5, 0.05, 0.3)] for _ in range(N)]
    f = framed(seen, CLASSIC, TALL)
    _, x, y = f["path"][0]
    assert x == 0 and y < -50
    assert framed(seen, TALL, TALL) == {}, "nothing to choose"


@pytest.mark.parametrize("seed", range(40))
def test_whatever_people_do_the_picture_keeps_to_the_recording_and_to_them(seed):
    rng = np.random.default_rng(seed)
    n, many = int(rng.integers(1, 60)), int(rng.integers(1, 4))
    ways = [np.clip(rng.uniform(0.1, 0.9) + np.cumsum(rng.normal(0, 0.02, n)), 0.05, 0.95) for _ in range(many)]
    seen = [[person(w[k], 0.12) for w in ways if rng.random() > 0.1] for k in range(n)]
    for film, picture in ((TALL, WIDE), (CLASSIC, WIDE), (CLASSIC, TALL)):
        f = framed(seen, film, picture)
        assert 100 <= f["zoom"] <= 100 * max(film / picture, picture / film) + 0.1
        assert all(-100 <= v <= 100 for p in f["path"] for v in p[1:]) and [p[0] for p in f["path"]] == sorted(p[0] for p in f["path"])
    if many == 1:
        f = framed(seen)
        shown = [left - 0.01 <= (b[0][1] + b[0][3]) / 2 <= right + 0.01 for k, b in enumerate(seen) if b for left, _, right, _ in [window(f, k / 4)]]
        assert f["why"] == "middle" or np.mean(shown) > 0.95


# --- the same in the export --------------------------------------------------------------------------

def test_sizes_are_the_short_side():
    assert framing.size("tall", "1080p") == (1080, 1920) and framing.size("classic", "1080p") == (1440, 1080) and framing.size() == (1280, 720)


def test_a_framing_counts_in_the_shape_it_was_made_for():
    f = framing.clean({"zoom": 100}, "tall")
    assert f == {"zoom": 100, "for": "tall"}, "the whole picture is a choice there"
    assert framing.own({"frame": f}, "tall") == {"zoom": 100} and framing.own({"frame": f}) == {} and framing.own({"frame": {"zoom": 150}}, "tall") == {}


def test_the_export_follows_along_the_path(tmp_path):
    # a white bar goes from left to right in two seconds, and the framing with it
    path = source(tmp_path, "color=gray:s=640x360:r=30[b];color=white:s=20x360:r=30[w];[b][w]overlay=x='100+200*t'")
    at = lambda t: (110 + 200 * t) / 640  # noqa: E731
    share = TALL / WIDE
    x = lambda t: 100 * (at(t) - 0.5) / ((1 - share) / 2)  # noqa: E731
    view = {"zoom": 100 * WIDE / TALL, "path": [[0, x(0), 0], [2, x(2), 0]]}
    got = render(tmp_path, path, clip(0.5, 1.5, frame=lambda dw, dh, *on: framing.filters(view, dw, dh, *on, W=360, H=640)), w=360, h=640)
    places = [np.nonzero(p[320].mean(-1) > 190)[0].mean() for p in got[2:-2]]
    assert np.abs(np.array(places) - 179.5).max() < 6, "it stays in the middle of the film"


# --- through the library, the cut and the app's requests ------------------------------------------------

@pytest.fixture
def film(tmp_path):
    from ui_library import build
    p = build(tmp_path / "lib")
    lib = Library(tmp_path / "lib", Config())
    pid = lib.projects()[0]["id"]
    seen = lib.project_dir(pid) / "seen"
    seen.mkdir()
    for t in json.loads((lib.project_dir(pid) / "takes.json").read_text(encoding="utf-8")):
        (seen / f"{t['id']}.json").write_text(json.dumps({"size": [1280, 720], "at": {str(k): [person(0.8)] for k in range(int(t["duration"] * 4))}}), encoding="utf-8")
    r = Runner(lib, keep_awake=False)
    yield lib, pid, r, TestClient(create_app(lib, r, "t"), base_url="http://127.0.0.1", headers={"X-SimpleCut-Token": "t"}), p
    lib.close() if hasattr(lib, "close") else None


def test_changing_the_shape_frames_the_clips_and_a_framing_by_hand_wins(film, monkeypatch):
    lib, pid, r, c, _ = film
    monkeypatch.setattr(follow, "_ready", lambda *a: None)  # no model here: what was seen is written above
    first = lambda: c.get(f"/projects/{pid}/timeline").json()["clips"][0]["view"]  # noqa: E731
    assert first() is None and c.get(f"/projects/{pid}").json()["aspect"] == "wide"
    assert c.patch(f"/projects/{pid}", json={"aspect": "round"}).status_code == 422
    p = c.patch(f"/projects/{pid}", json={"aspect": "tall"}).json()
    assert p["aspect"] == "tall" and p["jobs"].get("frame") or any(j["kind"] == "frame" for j in c.get("/jobs").json())
    view = first()
    assert view["zoom"] == pytest.approx(316, abs=0.2) and view["path"][0][1] > 60
    edit = lambda **op: c.post(f"/projects/{pid}/plan/edit", json=op)  # noqa: E731
    assert edit(op="frame", chapter=0, index=0, values={"zoom": 200, "x": 10}).status_code == 200
    assert first() == {"zoom": 200, "x": 10}
    c.patch(f"/projects/{pid}", json={"aspect": "classic"})
    assert first()["zoom"] == pytest.approx(133.3, abs=0.1), "another shape: by itself again"
    c.patch(f"/projects/{pid}", json={"aspect": "tall"})
    assert first() == {"zoom": 200, "x": 10}, "and it's still there"
    assert edit(op="frame", chapter=0, index=0, values={}).status_code == 200
    assert first()["path"]


def test_a_library_from_before_films_had_a_shape(tmp_path):
    import sqlite3
    lib = Library(tmp_path, Config())
    e = lib.create_event("Trip")
    lib.create_project("Old", [e["id"]], "", 1, 2)
    with pytest.raises(LibraryError):
        lib.create_project("New", [e["id"]], "", 1, 2, "round")
    f = next(tmp_path.glob("*.db"))
    lib.db.close()
    with sqlite3.connect(f) as db:
        db.execute("alter table projects drop column aspect")
    assert Library(tmp_path, Config()).projects()[0]["aspect"] == "wide"


def test_an_ai_that_says_where_to_look_is_asked_once(film, monkeypatch):
    lib, pid, _, _, _ = film
    d, plan, asked = lib.project_dir(pid), lib.plan(pid), []
    for f in (d / "seen").iterdir():
        had = json.loads(f.read_text(encoding="utf-8"))
        f.write_text(json.dumps({**had, "at": {k: [] for k in had["at"]}}), encoding="utf-8")
    monkeypatch.setattr(follow.ff, "frame_jpeg", lambda *a: b"jpeg")

    class Says:
        def chat_json(self, *a, **k):
            asked.append(1)
            return type("Answer", (), {"data": {"about": "a boat", "first": [700, 300, 900, 600], "last": None}})()
    n = follow.ask(d, plan, "tall", Says(), {})
    assert n == len(asked) > 0 and follow.ask(d, plan, "tall", Says(), {}) == 0
    sl = plan["chapters"][0]["slots"][0]
    assert follow.view(d, sl, "tall")["path"][0][1] > 50


def test_things_are_found_with_a_model_that_is_checked():
    m = models.by_id("things")
    assert m.files[0].size > 30e6 and len(m.files[0].sha256) == 64


@pytest.mark.parametrize("aspect", ["tall", "classic"])
def test_titles_keep_inside_the_frame(aspect, tmp_path):
    import cv2
    w, h = framing.size(aspect)
    for place in ("middle", "corner"):
        t = titles.clean({"text": "A very long name for a day by the sea", "note": "June 2026", "place": place})
        a = cv2.imdecode(np.frombuffer(titles.draw(t, w, h), np.uint8), cv2.IMREAD_UNCHANGED)
        assert a.shape[:2] == (h, w)
        y, x = np.nonzero(a[..., 3] > 128)
        assert x.min() > 0.02 * w and x.max() < 0.98 * w and y.max() < 0.95 * h
    still = cv2.imread(str(openings.still("beach", "Our summer", "", False, tmp_path, aspect)))
    assert still.shape[1] / still.shape[0] == pytest.approx(w / h, abs=0.01)


def test_a_model_that_cant_be_read_stops_nothing(film, monkeypatch, tmp_path):
    lib, pid, _, _, _ = film
    for m in ("things", "faces"):
        (tmp_path / m).mkdir()
        (tmp_path / m / models.by_id(m).files[0].name).write_bytes(b"not a model")
    monkeypatch.setattr(models, "folder", lambda d, m: tmp_path / m.id)
    follow.fill(lib.project_dir(pid), lib.plan(pid), "tall")
