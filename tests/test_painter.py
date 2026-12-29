"""Pictures painted for a film's own titles: cut into pieces or left whole, kept in the library, and never in anyone's way."""

import json
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from engine import edit, openings, painter, titles, wording
from engine.jobs import Runner
from engine.library import Library, LibraryError
from engine.openings import pieces
from spike import logs, models
from spike.config import Config
from tests.test_edit import StubModel, workspace

SCENE = {"things": "A red camper van low at the left, a pine tree at the right edge.", "background": "misty grey", "style": "painted", "letters": "bold", "air": "none"}


def plain(back=(150, 90, 60)) -> np.ndarray:
    """What the painter is asked for: things at the edges of one plain color."""
    im = np.full((928, 1664, 3), back, np.uint8)
    cv2.circle(im, (200, 760), 130, (40, 60, 220), -1, cv2.LINE_AA)
    cv2.rectangle(im, (1420, 520), (1560, 928), (60, 140, 40), -1)
    return im


def landscape() -> np.ndarray:
    """What it sometimes makes: a sky that fades and hills, with nothing plain to cut from."""
    y = np.linspace(0, 1, 928)[:, None, None]
    im = np.repeat(np.uint8((1 - y) * (230, 200, 150) + y * (250, 240, 235)), 1664, 1)
    x = np.arange(1664)
    for base, high, color in ((560, 60, (215, 205, 190)), (640, 90, (190, 185, 165)), (780, 40, (120, 150, 110))):
        top = base + high * np.sin(x / (170 + base / 5))
        im[np.arange(928)[:, None] > top] = color
    return im


@pytest.fixture
def own(tmp_path):
    openings.use(tmp_path / "titles")
    (tmp_path / "titles").mkdir()
    yield tmp_path / "titles"
    openings.use(tmp_path / "nothing")


def painted(monkeypatch, *pictures):
    todo = list(pictures)

    def draw(models_dir, scene, seed, out, tick=lambda: None):
        tick()
        im = todo.pop(0) if len(todo) > 1 else todo[0]
        if isinstance(im, Exception):
            raise im
        cv2.imwrite(str(out), im)
    monkeypatch.setattr(painter, "draw", draw)


def test_a_plain_picture_is_cut_and_a_landscape_stays_whole(own, monkeypatch, tmp_path):
    painted(monkeypatch, plain(), landscape())
    cut, whole = (painter.make(tmp_path, own, SCENE, n) for n in ("The van", "The hills"))
    assert list(openings.themes())[:2] == [whole, cut] and openings.offered()[0]["group"] == openings.OWN_GROUP
    assert len(openings.themes()[cut]["parts"]) == 2 and openings.themes()[whole]["parts"] == []
    for key in (cut, whole):
        t = titles.clean({"text": "Norway by van", "place": "opening", "theme": key})
        assert titles.before({"title": t}) == 5
        assert openings.Opening(key, "Norway by van", "June", 640, 360, 5).frame(3).shape == (360, 640, 3)
        assert openings.Opening(key, "Ferry", "", 640, 360, 3, card=True).frame(2).std() > 3
        assert openings.still(key, "Norway by van", "", False, tmp_path / "cache").exists()
    openings.use(own)  # the next time SimpleCut starts
    assert {cut, whole} <= set(openings.themes()) and not list(own.glob("new-*"))
    assert cut not in openings.built_in()


@pytest.mark.parametrize("back", [(20, 20, 20), (250, 250, 250), (128, 128, 128), (60, 120, 200), (170, 160, 60), (40, 40, 160)])
def test_the_words_can_be_read_on_any_background(back):
    color = pieces.ink(np.full((90, 160, 3), back, np.uint8))
    a, b = (pieces._light(c) for c in ([v / 255 for v in back[::-1]], [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]))
    assert (max(a, b) + 0.05) / (min(a, b) + 0.05) >= 4.4, color


def test_an_empty_picture_is_not_kept(own, monkeypatch, tmp_path):
    painted(monkeypatch, np.zeros((928, 1664, 3), np.uint8))
    with pytest.raises(painter.PaintError):
        painter.make(tmp_path, own, SCENE, "Nothing")
    assert not list(own.iterdir())


def test_a_folder_may_be_named_in_any_language(monkeypatch, tmp_path):
    monkeypatch.setattr(painter, "draw", lambda d, scene, seed, out, tick: cv2.imencode(".png", plain())[1].tofile(out))
    folder = tmp_path / "Zoë's films 映画 Žluťoučký" / "titles"
    openings.use(folder)
    try:
        key = painter.make(tmp_path, folder, SCENE, "The van")
        assert len(openings.themes()[key]["parts"]) == 2 and openings.Opening(key, "Norway", "", 640, 360, 5).frame(3).std() > 3
        assert openings.still(key, "Norway", "", False, folder / "cache").exists()
    finally:
        openings.use(tmp_path / "nothing")


def offer(paint=SCENE, n=3) -> dict:
    return {"titles": [{"title": f"Norway by van {'again ' * i}".strip(), "note": "", "picture": "road_trip", "paint": paint} for i in range(n)]}


def test_the_ai_says_what_to_paint_but_never_people(tmp_path):
    d, spec = workspace(tmp_path)
    model = StubModel(offer())
    assert wording.run_suggest(Config(), d, {"title": "Norway by van"}, spec, 0, 0, paint=True, model=model) == {"offered": 3}
    assert "illustrator" in model.messages[0]["content"]
    kept = json.loads((d / "titles.json").read_text(encoding="utf-8"))["titles"]
    assert kept[0]["paint"] == SCENE and kept[0]["theme"] == "road_trip"
    assert wording.paintable(offer()) == []
    for things in ("Two children on a swing.", "A woman's hat beside a family of ducks.", "Hands holding a cup."):
        assert len(wording.paintable(offer({**SCENE, "things": things}, 1))) == 1, things
    words = painter.words(SCENE)
    assert "red camper van" in words and "misty grey" in words and "no people" in words


def test_pictures_come_one_by_one_and_a_failure_keeps_the_ready_made_one(own, monkeypatch, tmp_path):
    logs.setup(None)
    f = tmp_path / "titles.json"
    f.write_text(json.dumps({"chapter": 0, "index": 0, "at": 1, "titles": [{"text": t, "note": "", "theme": "beach", "paint": SCENE} for t in "abc"]}), encoding="utf-8")
    painted(monkeypatch, plain(), painter.PaintError("no"), plain((60, 160, 90)))
    assert wording.run_paint(Config(models_dir=tmp_path), tmp_path, own) == {"painted": 2, "failed": 1, "cards": []}
    got = json.loads(f.read_text(encoding="utf-8"))["titles"]
    assert [t["theme"].startswith("own-") for t in got] == [True, False, True] and not any("paint" in t for t in got)
    assert wording.run_paint(Config(models_dir=tmp_path), tmp_path, own)["painted"] == 0


def cards(paint=True, titles=("First light", "Down by the water")) -> dict:
    out = {"cards": [{"chapter": i, "title": t, "note": "", "picture": "beach", **({"paint": {k: SCENE[k] for k in ("things", "background")}} if paint else {})} for i, t in enumerate(titles)]}
    return {**out, "style": "paper", "letters": "playful"} if paint else out


def test_every_chapter_gets_a_card_of_its_own(own, monkeypatch, tmp_path):
    d, spec = workspace(tmp_path)
    logs.setup(None)
    model, film = StubModel(cards()), {"title": "Island trip"}
    made = wording.run_chapters(Config(), d, film, spec, paint=True, model=model)
    assert "Chapter 0" in model.messages[1]["content"] and "Arrival" in model.messages[1]["content"]
    assert made[1]["paint"]["style"] == "paper" and made[1]["paint"]["letters"] == "playful"
    p = edit.apply(d, spec, {"op": "cards", "cards": made})
    firsts = lambda p: [c["slots"][0].get("title", {}) for c in p["chapters"]]  # noqa: E731
    assert [(t["text"], t["place"], t["theme"]) for t in firsts(p)] == [("First light", "card", "beach"), ("Down by the water", "card", "beach")]
    painted(monkeypatch, plain(), plain((60, 160, 90)))
    out = wording.run_paint(Config(models_dir=tmp_path), d, own)
    assert out["painted"] == 2 and len(out["cards"]) == 2
    edit.apply(d, spec, {"op": "title", "chapter": 1, "index": 0, "text": "Mine", "place": "corner"})  # changed by hand while it painted
    p = edit.apply(d, spec, {"op": "cards", "cards": out["cards"]})
    assert firsts(p)[0]["theme"].startswith("own-") and firsts(p)[1]["text"] == "Mine"
    p = edit.apply(d, spec, {"op": "titles", "on": True, "place": "card", "theme": "snow" if "snow" in openings.built_in() else "mountains"})
    assert firsts(p)[0]["text"] == "First light", "one picture for all keeps each card's words"
    assert "title" not in edit.apply(d, spec, {"op": "titles", "on": False})["chapters"][0]["slots"][0]


def test_a_chapter_named_after_a_day_gets_better_words(tmp_path):
    assert [n for n in ("Day 3", "May 9", "Saturday, May 9th", "Day Two", "2026-05-09", "Kayak day", "A day at the lake", "First light") if wording.only_a_day(n)] == \
        ["Day 3", "May 9", "Saturday, May 9th", "Day Two", "2026-05-09"]
    d, spec = workspace(tmp_path)

    class Model:
        def __init__(self, *titles):
            self.titles, self.said = titles, []

        def chat_json(self, messages, schema, *, check, max_attempts, **kw):
            for title in self.titles[:max_attempts]:
                data = cards(False, (title, "Down by the water"))
                self.said.append(check(data))
                if not self.said[-1]:
                    return SimpleNamespace(data=data)
            raise AssertionError("no card at all")
    model = Model("Day 1", "First light")
    assert wording.run_chapters(Config(), d, {"title": "t"}, spec, model=model)[0]["text"] == "First light"
    assert "only says when" in model.said[0][0]
    stubborn = Model(*["Day 1"] * 4)
    assert wording.run_chapters(Config(), d, {"title": "t"}, spec, model=stubborn)[0]["text"] == "Day 1", "a plain card is better than none"
    assert len(stubborn.said) == 3


def test_chapter_cards_match_an_opening_that_was_painted(own, monkeypatch, tmp_path):
    d, spec = workspace(tmp_path)
    painted(monkeypatch, landscape())
    key = painter.make(tmp_path, own, {**SCENE, "letters": "elegant"}, "The hills")
    edit.apply(d, spec, {"op": "title", "chapter": 0, "index": 0, "text": "Our trip", "place": "opening", "theme": key})
    made = wording.run_chapters(Config(), d, {"title": "t"}, spec, paint=True, model=StubModel({"cards": cards()["cards"][1:]}))
    assert [(c["chapter"], c["paint"]["style"], c["paint"]["letters"]) for c in made] == [(1, "painted", "elegant")]
    assert openings.simpler(key)["box"] == openings.themes()[key]["box"], "a painting that stayed whole keeps its own room for words"


def test_it_waits_for_the_cards_memory(monkeypatch):
    logs.setup(None)
    now, free = [0.0], [2, 2, 2, 9]
    monkeypatch.setattr(painter, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    monkeypatch.setattr(painter, "nvidia_free", lambda: free.pop(0) * 10**9 if len(free) > 1 else free[0] * 10**9)
    asked = []
    painter.wait_for_room(asked.append)
    assert asked == ["waits"] * 3, "as soon as there's room"
    free[:] = [0]
    painter.wait_for_room(asked.append)
    assert len(asked) == 3, "a Mac, or a card that doesn't say"
    free[:] = [2]
    with pytest.raises(painter.NoRoom):
        painter.wait_for_room(lambda _: None)
    assert painter.WAIT_S < now[0] < painter.WAIT_S + 10

    def stop(_):
        raise logs.Stopped()
    with pytest.raises(logs.Stopped):
        painter.wait_for_room(stop)


def test_a_card_that_stays_full_is_waited_for_once(own, monkeypatch, tmp_path):
    logs.setup(None)
    f, tried = tmp_path / "titles.json", []
    f.write_text(json.dumps({"titles": [{"text": t, "note": "", "theme": "beach", "paint": SCENE} for t in "abc"]}), encoding="utf-8")

    def full(*a, **k):
        tried.append(1)
        raise painter.NoRoom("another program is using the graphics card's memory")
    monkeypatch.setattr(painter, "draw", full)
    with pytest.raises(painter.PaintError, match="another program.*ready-made"):
        wording.run_paint(Config(models_dir=tmp_path), tmp_path, own)
    got = json.loads(f.read_text(encoding="utf-8"))["titles"]
    assert len(tried) == 1 and [t["theme"] for t in got] == ["beach"] * 3 and not any("paint" in t for t in got)


# --- by itself, and out of the way ----------------------------------------------------

@pytest.fixture
def film(tmp_path, monkeypatch):
    """A library with one film, whose stages only say that they ran."""
    logs.setup(None)
    monkeypatch.setattr(painter, "ready", lambda d: True)
    lib, ran = Library(tmp_path / "library", Config(models_dir=tmp_path / "models")), []

    def stage(name):
        def run(cfg, target, lib_, options=None):
            ran.append(name)
            if name == "plan":
                (lib.project_dir(target["id"]) / "plan.json").write_text('{"chapters": []}', encoding="utf-8")
            return {}
        return run
    r = Runner(lib, {n: stage(n) for n in ("assemble", "plan", "title", "chapters", "paint", "change", "shots", "ingest", "audio", "faces", "describe")}, keep_awake=False)
    monkeypatch.setattr(r, "must_wait", lambda stage: False)
    e = lib.create_event("Trip")
    p = lib.create_project("Norway", [e["id"]], "The van")
    lib.project_dir(p["id"]).mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(lib=lib, runner=r, ran=ran, id=p["id"], event=e["id"])


def test_a_cut_is_followed_by_titles_and_their_pictures(film, monkeypatch):
    film.runner.queue("plan", film.id)
    film.runner.run_until_idle()
    assert film.ran == ["assemble", "plan", "title", "paint"]
    monkeypatch.setattr(painter, "ready", lambda d: False)
    film.ran.clear()
    film.runner.queue("plan", film.id)
    film.runner.run_until_idle()
    assert film.ran == ["assemble", "plan", "title"]
    film.lib.settings.update({"film": {"titles": False}})
    film.ran.clear()
    film.runner.queue("plan", film.id)
    film.runner.run_until_idle()
    assert film.ran == ["assemble", "plan"]


def test_chapter_cards_are_painted_after_they_are_written(film):
    (film.lib.project_dir(film.id) / "plan.json").write_text('{"chapters": []}', encoding="utf-8")
    film.runner.queue("chapters", film.id)
    film.runner.run_until_idle()
    assert film.ran == ["chapters", "paint"]


def test_painting_steps_aside_for_the_person(film):
    ran, r = film.ran, film.runner

    def paint(cfg, target, lib, options=None):
        ran.append("paint begins")
        if ran.count("paint begins") == 1:
            r.queue("change", film.id)  # someone asks for a change meanwhile
        logs.progress("paint")
        ran.append("painted")
        return {}
    r.stages["paint"] = paint
    r.queue("paint", film.id)
    r.run_until_idle()
    assert ran == ["paint begins", "change", "paint begins", "painted"]
    ran.clear()
    r.queue("analyze", film.event)  # hours of work, and what's asked for after it waits as before
    r.queue("paint", film.id)
    r.run_until_idle()
    assert ran[:3] == ["paint begins", "painted", "ingest"] and ran[-1] == "change"
    assert all(j["state"] == "done" for j in r.jobs())


def test_a_note_is_a_date_a_place_or_a_name():
    assert [wording.plain_note(n) for n in ("June 20, 2026", "Lofoten and Bergen", "Sheep block the road", "")] == ["June 20, 2026", "Lofoten and Bergen", "", ""]


# --- the download ---------------------------------------------------------------------

def test_the_painter_is_optional_and_comes_after_the_ai(monkeypatch, tmp_path):
    from engine import builtin, llama
    logs.setup(None)
    monkeypatch.setattr(llama, "memory", lambda: 64 * 2**30)
    monkeypatch.setattr(llama, "supported", lambda: True)
    monkeypatch.setattr(painter, "supported", lambda: True)
    monkeypatch.setattr(models, "_earlier", lambda model_id: None)  # not the models this computer may have
    lib = Library(tmp_path / "library", Config(models_dir=tmp_path / "models"))
    r = Runner(lib, keep_awake=False)
    r.download([models.VISION[0].id, "painter"])
    first, second = r.jobs(active_only=True)
    assert first["options"]["vision"] == models.VISION[0].id and "painter" not in first["options"]["models"] and second["options"]["models"] == ["painter"]
    s = builtin.status(lib, r)
    assert s["job"] == first["id"] and s["painter"]["job"] == second["id"] and s["painter"]["fits"] and not s["painter"]["downloaded"]
    with pytest.raises(LibraryError, match="already"):
        r.download(["painter"])
    r.cancel(first["id"])
    r.cancel(second["id"])
    assert r.download(["painter"], "a film")["options"]["models"] != ["painter"], "the helpers every film needs come first"
    monkeypatch.setattr(llama, "memory", lambda: 8 * 2**30)
    with pytest.raises(LibraryError, match="painting titles needs"):
        r.download(["painter"])


def test_the_program_is_stopped_when_asked(tmp_path):
    import sys
    from pathlib import Path

    def tick():
        raise logs.Stopped()
    t0 = time.monotonic()
    with pytest.raises(logs.Stopped):
        painter._run(Path(sys.executable), ["-c", "import time; time.sleep(30)"], tick)
    assert time.monotonic() - t0 < 5
    with pytest.raises(painter.PaintError):
        painter._run(Path(sys.executable), ["-c", "raise SystemExit(3)"], lambda: None)


def test_white_pictures_from_nvidia_cards_are_avoided_on_windows(tmp_path):
    import sys
    from pathlib import Path

    from spike.system import WINDOWS
    out = tmp_path / "env.txt"
    painter._run(Path(sys.executable), ["-c", f"import os; open({str(out)!r}, 'w').write(os.environ.get('GGML_VK_DISABLE_COOPMAT2', ''))"], lambda: None)
    assert out.read_text() == ("1" if WINDOWS else "")


def test_the_app_hears_when_painting_waits_for_the_graphics_card(tmp_path):
    """And the count of pictures stays as it was."""
    from engine.jobs import Runner
    runner = Runner(Library(tmp_path / "lib"), {}, keep_awake=False)
    stage = {"name": "paint", "state": "running", "done": None, "total": None}
    runner._current = {"id": 1, "kind": "paint", "target": "x", "stages": [stage]}
    runner._someone_waits = lambda: False
    for step, args in (("paint", (0, 4)), ("waits", (None, None)), ("waits", (None, None)), ("paint", (None, None))):
        runner._hook(step, *args)
        assert (stage["step"], stage["done"], stage["total"]) == (step, 0, 4)
