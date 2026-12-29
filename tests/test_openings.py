"""Opening titles: their pictures, their words, their place in the film, and the titles the AI offers."""

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from PIL import Image

from engine import edit, openings, titles, wording
from spike import ff
from spike.render import Clip, fit_to_beats
from tests.test_edit import StubModel, workspace

KEY = next(iter(openings.themes()))


def test_every_opening_is_whole():
    """Its files are there and fit the frame, its words have room, and its words can be read on its background."""
    def light(rgb):
        c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in (x / 255 for x in rgb)]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    for key, t in openings.themes().items():
        folder = openings.ART / key
        assert t["name"] and t["group"] in openings.GROUPS and t["style"] in ("painted", "paper"), key
        assert {f.name for f in folder.iterdir()} == {"about.json", "plate.webp", "thumb.webp", *(p["file"] for p in t["parts"])}, key
        with Image.open(folder / "plate.webp") as plate:
            assert plate.size == (openings.ART_W, openings.ART_H), key
            x, y, w, h = t["box"]
            assert 0 <= x and 0 <= y and x + w <= 1 and y + h <= 1 and w >= 0.25 and h >= 0.2, key
            back = plate.convert("RGB").resize((64, 36)).crop([round(v) for v in (x * 64, y * 36, (x + w) * 64, (y + h) * 36)])
        a, b = light(np.asarray(back).reshape(-1, 3).mean(0)), light([int(t["ink"][i:i + 2], 16) for i in (1, 3, 5)])
        assert (max(a, b) + 0.05) / (min(a, b) + 0.05) >= 3, f"{key}: its words are hard to read"
        assert (openings.FONTS / f"{t['font']}.ttf").exists(), key
        for p in t["parts"]:
            with Image.open(folder / p["file"]) as part:
                assert part.mode == "RGBA" and part.size == (p["w"], p["h"]), key


def test_no_cut_edge_comes_into_the_frame():
    """A branch that the frame cuts off never swings so far in that its straight cut shows."""
    for key in openings.themes():
        o = openings.Opening(key, "x", "", 480, 270, 5)
        for p in o.parts:
            left, right = p["x"] < 1, p["x"] + p["w"] > o.w - 1
            if left == right:
                continue
            x = p["x"] if left else p["x"] + p["w"]
            for t in np.arange(0, 5, 0.1):
                m = o._keep_out(p, o._move(p, t)[0])
                ends = [m[0, 0] * x + m[0, 1] * y + m[0, 2] for y in (p["y"], p["y"] + p["h"])]
                assert max(ends) < 0.01 if left else min(ends) > o.w - 0.01, (key, p["n"], round(float(t), 1))


def test_a_frame_depends_only_on_its_time():
    o = openings.Opening(KEY, "The long way home", "June 2025", 640, 360, 5)
    a, b = o.frame(4.0), o.frame(0.0)
    assert a.shape == (360, 640, 3) and np.array_equal(a, o.frame(4.0)) and not np.array_equal(a, b)
    without = openings.Opening(KEY, ".", "", 640, 360, 5).frame(4.0)
    x, y, w, h = (round(v * d) for v, d in zip(openings.themes()[KEY]["box"], (640, 360, 640, 360)))
    off = np.abs(a.astype(int) - without).max(2)
    assert off[y:y + h, x:x + w].max() > 80  # the words are there


@pytest.mark.parametrize("text", ["Hi", "Christmas at Grandma's", "An unreasonably long title that somebody typed because nothing stopped them 1234", "Ünïcödé Žluťoučký"])
def test_words_stay_in_their_room(text):
    for key, t in openings.themes().items():
        name = openings.typeface(t["font"], text)
        x, y, w, h = (v * d for v, d in zip(t["box"], (1280, 720, 1280, 720)))
        lead, track = t.get("lead", 0.98), t.get("track", 0)
        lines, size = openings.fit(text, name, t.get("weight"), w, h, lead, track, 210)
        assert " ".join(lines) == text and size >= 12, key
        assert max(openings.width(s, openings.font(name, size, t.get("weight")), track) for s in lines) <= w * 1.01, key


def test_a_tail_in_the_title_stays_clear_of_the_note():
    edge = lambda line, i: line["y"] + np.nonzero(line["pic"][..., 3].max(1) > 0.3)[0][i]  # noqa: E731
    for key in openings.themes():
        o = openings.Opening(key, "Day 3", "May 9, 2026", 640, 360, 5)
        assert edge(o.note, 0) - edge(o.rows[-1], -1) > 5, key


def test_an_opening_adds_its_seconds_and_ends_on_a_beat():
    clip = lambda **kw: Clip("s", "t", 0.0, 4.0, 0.0, 10.0, **kw)
    got = fit_to_beats([clip(before=5.0), clip()], np.arange(0, 60, 0.7))
    assert abs(got[0].before - 4.9) < 1 / 30 and abs((got[0].before + got[0].length) / 0.7 % 1) < 0.1
    assert fit_to_beats([clip(before=5.0)], np.zeros(0))[0].before == 5.0


def test_titles_with_pictures():
    t = titles.clean({"text": "Our trip", "place": "opening", "theme": KEY})
    assert t["seconds"] == openings.USUAL_S and titles.before({"title": t}) == openings.USUAL_S
    assert titles.clean({**t, "seconds": 1})["seconds"] == openings.SECONDS[0]
    assert titles.before({"title": {**t, "place": "middle"}}) == titles.before({}) == 0
    for bad in ({"text": "x", "place": "opening"}, {"text": "x", "theme": "nothing-like-it"}):
        with pytest.raises(ValueError):
            titles.clean(bad)
    assert titles.cuts({"text": "plain"}, 1280, 720) == []
    cuts = titles.cuts({"text": "Our trip", "note": "June", "theme": KEY}, 1280, 720)
    assert cuts[0] == 0 and cuts[-1] == 720 and len(cuts) == 3 and all(c % 2 == 0 for c in cuts)


@pytest.mark.slow
def test_the_preview_is_a_video_of_the_right_length(tmp_path):
    f = openings.preview({"theme": KEY, "text": "Our trip", "note": ""}, 45, tmp_path)
    v = next(s for s in ff.probe(f)["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"], int(v["nb_frames"])) == (1280, 720, 45) and v["color_space"] == "bt709"
    assert openings.preview({"theme": KEY, "text": "Our trip", "note": ""}, 45, tmp_path) == f


@pytest.mark.slow
def test_asking_twice_at_once_for_a_preview_makes_one_whole_video(tmp_path, monkeypatch):
    made, feed = [], ff.feed
    monkeypatch.setattr(ff, "feed", lambda *a, **k: (made.append(1), feed(*a, **k)))
    with ThreadPoolExecutor(4) as pool:
        got = set(pool.map(lambda _: openings.preview({"theme": KEY, "text": "Our trip", "note": ""}, 20, tmp_path), range(4)))
    assert len(got) == 1 and len(made) == 1 and list(tmp_path.glob("opening-*")) == list(got)
    assert ff.probe(got.pop())["streams"][0]["nb_frames"] == "20"


def test_an_edit_and_the_ai_offer(tmp_path):
    from spike.config import Config
    d, spec = workspace(tmp_path)
    p = edit.apply(d, spec, {"op": "title", "chapter": 0, "index": 0, "text": "Our trip", "place": "opening", "theme": KEY})
    assert p["chapters"][0]["slots"][0]["title"] == {"text": "Our trip", "note": "", "place": "opening", "seconds": 5, "theme": KEY}
    offer = {"titles": [{"title": "Salt and sand", "note": "", "picture": KEY}] * 3}
    model = StubModel(offer)
    project = {"title": "Island trip", "brief": "A week by the sea"}
    assert wording.run_suggest(Config(), d, project, spec, 0, 0, model=model) == {"offered": 3}
    assert "Island trip" in model.messages[1]["content"] and KEY in model.messages[1]["content"]
    kept = json.loads((d / "titles.json").read_text(encoding="utf-8"))
    assert kept["titles"][0] == {"text": "Salt and sand", "note": "", "theme": KEY} and kept["chapter"] == 0
    said = "The film: Island trip. With Ana. Filmed: June 3, 2025"
    ok = {"titles": [{"title": "Salt and sand", "note": "June 2025"}, {"title": "Ana by the sea", "note": "June 3"}]}
    assert wording.facts(ok, said) == []
    assert len(wording.facts({"titles": [{"title": "Summer 2019", "note": "Lisbon"}, {"title": "The sea", "note": "the sea"}]}, said)) == 3


def test_every_theme_makes_a_chapter_card():
    """The simple version: at most two pieces, none near the words, nothing in the air, and no cut edge in the frame."""
    W, H = openings.ART_W, openings.ART_H
    for key, t in openings.themes().items():
        s = openings.simpler(key)
        assert len(s["parts"]) <= 2 and not s["air"] and s["font"] == t["font"] and s["ink"] == t["ink"], key
        for p in s["parts"]:
            was = next(q for q in t["parts"] if q["file"] == p["file"])
            for a, size, end in (("x", "w", W), ("y", "h", H)):  # an edge the picture was cut off at is still outside
                assert was[a] > 1 or p[a] <= 24, (key, p["file"])
                assert was[a] + was[size] < end - 1 or p[a] + p[size] >= end - 24, (key, p["file"])
    assert sum(bool(openings.simpler(k)["parts"]) for k in openings.themes()) > 55
    card = openings.Opening(KEY, "The long lunch", "", 320, 180, 3, card=True)
    assert np.abs(card.frame(0).astype(int) - card.frame(1.5)).max() > 80  # its words have arrived
    assert titles.before({"title": titles.clean({"text": "Lunch", "place": "card", "theme": KEY})}) == 3
    with pytest.raises(ValueError):
        titles.clean({"text": "Lunch", "place": "card"})


def test_chapter_cards_go_with_the_films_opening(tmp_path):
    other = list(openings.themes())[5]
    d, spec = workspace(tmp_path)
    firsts = lambda p: [c["slots"][0].get("title", {}) for c in p["chapters"]]
    with pytest.raises(edit.EditError):  # no opening to go with, and no theme given
        edit.apply(d, spec, {"op": "titles", "on": True, "place": "card"})
    edit.apply(d, spec, {"op": "title", "chapter": 0, "index": 0, "text": "Our trip", "place": "opening", "theme": KEY})
    p = edit.apply(d, spec, {"op": "titles", "on": True, "place": "card"})
    assert firsts(p)[0]["text"] == "Our trip" and all((t["place"], t["theme"]) == ("card", KEY) for t in firsts(p)[1:]) and len(firsts(p)) > 1
    p = edit.apply(d, spec, {"op": "title", "chapter": 0, "index": 0, "text": "Our trip", "place": "opening", "theme": other})
    assert {t["theme"] for t in firsts(p)} == {other}  # another opening: its cards change too
    p = edit.apply(d, spec, {"op": "titles", "on": True, "place": "corner"})
    assert [t["place"] for t in firsts(p)][1:] == ["corner"] * (len(firsts(p)) - 1)
    p = edit.apply(d, spec, {"op": "titles", "on": False})
    assert [bool(t) for t in firsts(p)] == [True] + [False] * (len(firsts(p)) - 1)
