"""Find music online: Openverse search and download, against a fake Openverse (tests never touch the network)."""

import json
from pathlib import Path

import httpx
import pytest

from engine import openverse
from engine.library import Library
from engine.music import MusicError
from spike import ff, logs
from spike.config import Config

SONG_ID = "19e004e2-c8dd-48e5-9b3c-11a9fb49c0c3"


def row(id=SONG_ID, license="by", duration=159000, filetype="mp32", url="https://files.example/song.mp3", **kw):
    return {"id": id, "title": "Paper Lantern", "creator": "Devon Elizabeth", "license": license,
            "license_version": "3.0", "duration": duration, "filetype": filetype, "url": url, "genres": ["folk", "pop"],
            "foreign_landing_url": "https://www.jamendo.com/track/1", "source": "jamendo"} | kw


class FakeOpenverse:
    """Answers like api.openverse.org and a song host; remembers every request."""

    def __init__(self, results, audio: bytes = b""):
        self.results, self.audio, self.requests = results, audio, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.host == "api.openverse.org" and req.url.path == "/v1/audio/":
            return httpx.Response(200, json={"results": self.results})
        if req.url.host == "api.openverse.org":
            hit = [r for r in self.results if req.url.path == f"/v1/audio/{r['id']}/"]
            return httpx.Response(200, json=hit[0]) if hit else httpx.Response(404)
        return httpx.Response(200, content=self.audio)


@pytest.fixture
def lib(tmp_path):
    logs.setup(None)
    return Library(tmp_path / "lib", Config(shot_detector="ffmpeg", beat_tracker="onset"))


def test_search_sends_only_the_words_and_keeps_songs_a_film_can_use():
    fake = FakeOpenverse([row(), row(id="a" * 8 + "-0000-0000-0000-" + "0" * 12, license="by-nd"),
                          row(id="b" * 8 + "-0000-0000-0000-" + "0" * 12, license="by-sa"),
                          row(id="c" * 8 + "-0000-0000-0000-" + "0" * 12, duration=20000),
                          row(id="d" * 8 + "-0000-0000-0000-" + "0" * 12, license="cc0", url="http://insecure/x.mp3")])
    found = openverse.search("  calm   ukulele ", transport=httpx.MockTransport(fake))
    assert [f["id"] for f in found] == [SONG_ID]
    assert found[0]["license"] == "CC BY 3.0" and found[0]["duration"] == 159.0 and found[0]["artist"] == "Devon Elizabeth"
    (req,) = fake.requests
    assert dict(req.url.params) == {"q": "calm ukulele", "category": "music", "license": "cc0,by,by-nc", "page_size": "20"}
    assert req.method == "GET" and not req.content and "SimpleCut" in req.headers["user-agent"]
    assert set(req.headers) <= {"host", "accept", "accept-encoding", "connection", "user-agent"}


def test_license_names_match_the_library():
    assert openverse.license_name("cc0", "1.0") == "CC0"
    assert openverse.license_name("by-nc", "4.0") == "CC BY-NC 4.0"


def test_finding_music_online_is_off_until_turned_on(lib):
    fake = FakeOpenverse([row()])
    with pytest.raises(MusicError, match="Settings › Music"):
        lib.music.search_online("ukulele", transport=httpx.MockTransport(fake))
    with pytest.raises(MusicError):
        lib.music.add_online(SONG_ID, transport=httpx.MockTransport(fake))
    assert fake.requests == []


def test_a_song_found_online_joins_the_library_with_its_license(lib, tmp_path):
    song = tmp_path / "song.mp3"
    ff.ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=70", "-c:a", "libmp3lame", "-b:a", "64k", song)
    fake = FakeOpenverse([row()], audio=song.read_bytes())
    t = httpx.MockTransport(fake)
    lib.settings.update({"music": {"online": True}})

    track = lib.music.add_online(SONG_ID, transport=t)
    assert (track["title"], track["artist"], track["license"]) == ("Paper Lantern", "Devon Elizabeth", "CC BY 3.0")
    assert track["state"] == "new" and track["duration"] == pytest.approx(70, abs=1)
    assert Path(track["path"]).parent == lib.root / "music" / "online"
    # the file comes from the URL Openverse gives for that id, never one the app passes
    assert [str(r.url) for r in fake.requests] == [f"https://api.openverse.org/v1/audio/{SONG_ID}/",
                                                   "https://files.example/song.mp3"]
    # again: the same track, nothing downloaded twice, and search marks it as added
    assert lib.music.add_online(SONG_ID, transport=t)["id"] == track["id"]
    assert len([r for r in fake.requests if r.url.host == "files.example"]) == 1
    assert lib.music.search_online("lantern", transport=t)[0]["track"] == track["id"]
    assert not list((lib.root / "music" / "online").glob("*.part"))


def test_a_bad_download_leaves_nothing_behind(lib):
    lib.settings.update({"music": {"online": True}})
    fake = FakeOpenverse([row()], audio=b"not audio at all")
    with pytest.raises(MusicError, match="isn't audio"):
        lib.music.add_online(SONG_ID, transport=httpx.MockTransport(fake))
    assert lib.music.tracks() == [] and not list((lib.root / "music" / "online").iterdir())
    with pytest.raises(MusicError, match="not an Openverse song"):
        lib.music.add_online("../../etc/passwd", transport=httpx.MockTransport(fake))


def test_no_network_says_so(lib):
    lib.settings.update({"music": {"online": True}})

    def down(req):
        raise httpx.ConnectError("offline")
    with pytest.raises(MusicError, match="Couldn't reach Openverse"):
        lib.music.search_online("ukulele", transport=httpx.MockTransport(down))


# --- an account, limits, shelves, pictures and related songs ------------------------------------------

from datetime import date  # noqa: E402

from engine import shelves  # noqa: E402

CLIENT_ID, SECRET = "cid-123", "s3cret-never-on-disk-9f8e7d"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def sid(n: int) -> str:
    return f"{n:08x}-0000-0000-0000-000000000000"


class FakeAccountOpenverse(FakeOpenverse):
    """Also answers registration, tokens, related songs, pictures and rate limits; songs found depend on q."""

    def __init__(self, results, by_query=None, related=None, thumb=PNG, limit_after=None, headers=None):
        super().__init__(results)
        self.by_query, self.related, self.thumb = by_query or {}, related or [], thumb
        self.limit_after, self.headers, self.searches, self.tokens = limit_after, headers or {}, 0, 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        path = req.url.path
        if path == "/v1/auth_tokens/register/":
            body = json.loads(req.content)
            return httpx.Response(201, json={"name": body["name"], "client_id": CLIENT_ID, "client_secret": SECRET,
                                             "msg": "Check your email for a verification link."})
        if path == "/v1/auth_tokens/token/":
            form = dict(httpx.QueryParams(req.content.decode()))
            if form != {"client_id": CLIENT_ID, "client_secret": SECRET, "grant_type": "client_credentials"}:
                return httpx.Response(401, json={"error": "invalid_client"})
            self.tokens += 1
            return httpx.Response(200, json={"access_token": f"tok{self.tokens}", "expires_in": 36000,
                                             "token_type": "Bearer", "scope": "read write"})
        if path == "/v1/rate_limit/":
            return httpx.Response(200, json={"requests_this_minute": 1, "requests_today": 3, "verified": False})
        if path == "/v1/audio/":
            self.searches += 1
            if self.limit_after is not None and self.searches > self.limit_after:
                return httpx.Response(429, headers={"Retry-After": "18000"},
                                      json={"detail": "Request was throttled. Expected available in 18000 seconds."})
            q = req.url.params.get("tags") or req.url.params["q"]
            return httpx.Response(200, json={"results": self.by_query.get(q, self.results)}, headers=self.headers)
        if path.endswith("/related/"):
            return httpx.Response(200, json={"results": self.related})
        if path.endswith("/thumb/"):
            return httpx.Response(200, content=self.thumb) if self.thumb else httpx.Response(404)
        return super().__call__(req)


@pytest.fixture
def online(lib):
    lib.settings.update({"music": {"online": True}})
    return lib


def test_connecting_registers_with_the_email_only_then_and_keeps_the_secret_in_memory(online, caplog, capsys):
    import logging
    caplog.set_level(logging.DEBUG)
    fake = FakeAccountOpenverse([row()])
    t = httpx.MockTransport(fake)
    assert online.music.online_status()["connected"] is False

    creds = online.music.register_online("parent@example.com", transport=t)
    assert creds == {"client_id": CLIENT_ID, "client_secret": SECRET}
    (reg,) = fake.requests
    body = json.loads(reg.content)
    assert reg.method == "POST" and str(reg.url) == "https://api.openverse.org/v1/auth_tokens/register/"
    assert set(body) == {"name", "description", "email"} and body["email"] == "parent@example.com"
    assert body["name"].startswith("SimpleCut-") and len(body["name"]) == len("SimpleCut-") + 8
    int(body["name"][len("SimpleCut-"):], 16)
    assert "own footage" in body["description"] and len(body["description"]) < 200

    # searches now carry a token, fetched once; the email is never sent again
    online.music.search_online("ukulele", transport=t)
    online.music.search_online("piano", transport=t)
    assert fake.tokens == 1
    searches = [r for r in fake.requests if r.url.path == "/v1/audio/"]
    assert [r.headers["authorization"] for r in searches] == ["Bearer tok1", "Bearer tok1"]
    assert all(b"parent@example.com" not in r.content and "parent" not in str(r.url) for r in fake.requests[1:])
    st = online.music.online_status(transport=t)
    assert st["on"] and st["connected"] and st["verified"] is False

    # the secret never lands on disk or in a log
    for f in online.root.rglob("*"):
        if f.is_file():
            assert SECRET.encode() not in f.read_bytes(), f
            assert b"tok1" not in f.read_bytes(), f
    out = capsys.readouterr()
    assert SECRET not in caplog.text + out.out + out.err and "tok1" not in caplog.text + out.out + out.err
    assert SECRET not in repr(online.music.openverse)


def test_credentials_from_the_app_and_a_refused_key(online):
    fake = FakeAccountOpenverse([row()])
    t = httpx.MockTransport(fake)
    online.music.set_online_credentials(CLIENT_ID, SECRET)
    assert online.music.search_online("ukulele", transport=t)[0]["id"] == SONG_ID
    online.music.set_online_credentials(CLIENT_ID, "wrong")
    with pytest.raises(MusicError, match="didn't accept SimpleCut's key"):
        online.music.search_online("piano", transport=t)
    with pytest.raises(MusicError, match="both"):
        online.music.set_online_credentials(CLIENT_ID, None)
    online.music.set_online_credentials(None, None)
    assert online.music.online_status()["connected"] is False
    online.music.search_online("guitar", transport=t)
    assert "authorization" not in fake.requests[-1].headers


def test_an_expired_token_is_fetched_again(online):
    fake = FakeAccountOpenverse([row()])
    t = httpx.MockTransport(fake)
    now = [1000.0]
    online.music.openverse.clock = lambda: now[0]
    online.music.set_online_credentials(CLIENT_ID, SECRET)
    online.music.search_online("a", transport=t)
    now[0] += 40000  # past expires_in
    online.music.search_online("b", transport=t)
    assert fake.tokens == 2 and fake.requests[-1].headers["authorization"] == "Bearer tok2"


def test_registration_needs_find_music_online_and_an_email(lib):
    fake = FakeAccountOpenverse([row()])
    with pytest.raises(MusicError, match="off"):
        lib.music.register_online("parent@example.com", transport=httpx.MockTransport(fake))
    lib.settings.update({"music": {"online": True}})
    with pytest.raises(MusicError, match="email"):
        lib.music.register_online("not an email", transport=httpx.MockTransport(fake))
    assert fake.requests == []


def test_the_daily_limit_says_when_it_resets_and_how_to_get_more(online):
    fake = FakeAccountOpenverse([row()], limit_after=1, headers={
        "x-ratelimit-limit-anon_search": "10/day", "x-ratelimit-available-anon_search": "7",
        "x-ratelimit-limit-anon_burst": "20/min", "x-ratelimit-available-anon_burst": "19"})
    t = httpx.MockTransport(fake)
    online.music.search_online("ukulele", transport=t)
    assert online.music.online_status()["searches_left"] == 7
    with pytest.raises(MusicError, match=r"used up\. They come back in about 5 hours\. Connect Openverse in Settings › Music"):
        online.music.search_online("piano", transport=t)
    st = online.music.online_status()
    assert st["searches_left"] == 0 and st["limit_reached_until"] > 0
    # no more requests while the limit holds; cached words still answer
    n = len(fake.requests)
    with pytest.raises(MusicError, match="used up"):
        online.music.search_online("guitar", transport=t)
    assert len(fake.requests) == n
    assert online.music.search_online("UKULELE", transport=t)[0]["id"] == SONG_ID
    # connecting starts afresh, and the message no longer suggests it
    online.music.set_online_credentials(CLIENT_ID, SECRET)
    assert online.music.online_status()["limit_reached_until"] is None
    with pytest.raises(MusicError) as e:
        online.music.search_online("violin", transport=t)
    assert "Connect Openverse" not in str(e.value)


def test_instrumental_tags_and_the_filter(online):
    tagged = [row(id=sid(1), tags=[{"name": "Instrumental"}, {"name": "speed_medium"}, {"name": "piano"}]),
              row(id=sid(2), tags=[{"name": "femalesinger"}, {"name": "pop"}]),
              row(id=sid(3), tags=[{"name": f"t{i}"} for i in range(9)]),
              row(id=sid(4), thumbnail=f"https://api.openverse.org/v1/audio/{sid(4)}/thumb/")]
    t = httpx.MockTransport(FakeAccountOpenverse(tagged))
    found = {f["id"]: f for f in online.music.search_online("x", transport=t)}
    assert found[sid(1)]["instrumental"] is True and found[sid(1)]["tags"] == ["instrumental", "piano"]
    assert found[sid(2)]["instrumental"] is False
    assert found[sid(3)]["instrumental"] is None and found[sid(3)]["tags"] == [f"t{i}" for i in range(6)]
    assert found[sid(1)]["thumbnail"] is None and found[sid(4)]["thumbnail"] == f"/music/online/thumb/{sid(4)}"
    only = online.music.search_online("x", instrumental=True, transport=t)
    assert [f["id"] for f in only] == [sid(1), sid(3), sid(4)]
    assert openverse.instrumental(["rap"]) is False and openverse.instrumental([], "Sunrise (Instrumental)") is True


def test_seasons_follow_the_date():
    assert shelves.season(date(2026, 12, 24))[1] == "christmas holiday"
    assert shelves.season(date(2027, 1, 1))[1] == "christmas holiday"
    assert "winter" in shelves.season(date(2026, 12, 5))[1] and "winter" in shelves.season(date(2027, 1, 9))[1]
    assert shelves.season(date(2027, 2, 14))[0] == "Winter"
    assert [shelves.season(date(2027, m, 10))[0] for m in (4, 7, 10)] == ["Spring", "Summer", "Autumn"]


def test_film_themes_come_from_its_own_words():
    found = shelves.themes("Two weeks in Malta: the beach every morning, snorkeling, one hike up Table Mountain")
    assert [k for k, _, _ in found] == ["beach", "mountains"]
    assert shelves.themes("Grandma's 80th birthday") == [("birthday", "Birthday", "birthday celebration party")]
    assert shelves.themes("A quiet season at home") == []  # 'sea' only as a word


def test_shelves_send_only_fixed_words_and_come_from_the_cache_after(online):
    e = online.create_event("Malta with the Nakamuras", note="snorkeling at the beach")
    p = online.create_project("Gozo 2026", [e["id"]], brief="Our trip to Malta. Hiking Etna, beach days.")
    by_query = {"upbeat happy energetic": [row(id=sid(1))], "calm relaxing peaceful": [],
                "christmas holiday": [row(id=sid(2)), row(id=sid(1))],
                "beach tropical ukulele": [row(id=sid(3), tags=[{"name": "vocals"}])],
                "mountains adventure": [row(id=sid(4))]}
    fake = FakeAccountOpenverse([row(id=sid(9))], by_query=by_query)
    t = httpx.MockTransport(fake)

    got = online.music.online_shelves(p["id"], today=date(2026, 12, 22), transport=t)
    assert [(s["key"], s["kind"]) for s in got] == [("season", "season"), ("sentimental", "mood"),
                                                  ("film_beach", "film"), ("film_mountains", "film")]
    assert [x["id"] for x in got[0]["songs"]] == [sid(2), sid(1)]  # a song shows on one shelf only
    sent = [r.url.params["tags"] for r in fake.requests]
    assert set(sent) <= shelves.all_queries() and len(sent) == 6
    words = " ".join(sent).lower()
    assert not any(w in words for w in ("malta", "nakamura", "gozo", "etna", "snorkel"))

    # again: nothing leaves the Mac; the instrumental filter applies to the cached songs
    n = len(fake.requests)
    again = online.music.online_shelves(p["id"], instrumental=True, today=date(2026, 12, 22), transport=t)
    assert len(fake.requests) == n
    assert "film_beach" not in [s["key"] for s in again]
    assert not list((online.root / "music" / "online" / "cache").glob("*.tmp"))


def test_shelves_without_a_project_and_a_limit_part_way(online):
    fake = FakeAccountOpenverse([row(id=sid(1))], limit_after=2)
    got = online.music.online_shelves(today=date(2027, 7, 1), transport=httpx.MockTransport(fake))
    assert [s["key"] for s in got] == ["season"]  # the second search's songs repeat; the third hit the limit
    assert fake.searches == 3  # the last shelf wasn't asked for once the limit was reached
    with pytest.raises(MusicError, match="used up"):
        online.music.search_online("new words", transport=httpx.MockTransport(fake))
    # nothing cached and the limit reached: the shelves say so
    import shutil
    shutil.rmtree(online.root / "music" / "online" / "cache")
    online.music.openverse.limit_reached_until = None
    with pytest.raises(MusicError, match="used up"):
        online.music.online_shelves(today=date(2027, 3, 1), transport=httpx.MockTransport(fake))


def test_pictures_are_fetched_once(online):
    fake = FakeAccountOpenverse([row()])
    t = httpx.MockTransport(fake)
    assert online.music.online_thumb(SONG_ID, transport=t) == (PNG, "image/png")
    assert online.music.online_thumb(SONG_ID, transport=t) == (PNG, "image/png")
    assert [r.url.path for r in fake.requests] == [f"/v1/audio/{SONG_ID}/thumb/"]
    none = FakeAccountOpenverse([row()], thumb=None)
    for _ in range(2):
        with pytest.raises(KeyError):
            online.music.online_thumb(sid(5), transport=httpx.MockTransport(none))
    assert len(none.requests) == 1
    with pytest.raises(KeyError):
        online.music.online_thumb("../../../etc/passwd", transport=t)
    bad = FakeAccountOpenverse([row()], thumb=b"<html>not a picture</html>")
    with pytest.raises(KeyError):
        online.music.online_thumb(sid(6), transport=httpx.MockTransport(bad))


def test_related_songs_are_marked_filtered_and_cached(online):
    rel = [row(id=sid(1)), row(id=sid(2), tags=[{"name": "rap"}]), row(id=SONG_ID), row(id=sid(3), license="by-nd")]
    fake = FakeAccountOpenverse([row()], related=rel)
    t = httpx.MockTransport(fake)
    assert [s["id"] for s in online.music.related_online(SONG_ID, transport=t)] == [sid(1), sid(2)]
    assert [s["id"] for s in online.music.related_online(SONG_ID, instrumental=True, transport=t)] == [sid(1)]
    assert len(fake.requests) == 1 and fake.requests[0].url.path == f"/v1/audio/{SONG_ID}/related/"
    with pytest.raises(KeyError):
        online.music.related_online("nope", transport=t)


def test_the_api_routes(online):
    from engine.api import create_app
    from engine.jobs import Runner
    from fastapi.testclient import TestClient

    fake = FakeAccountOpenverse([row(id=sid(1), tags=[{"name": "instrumental"}])], related=[row(id=sid(2))])
    online.music.openverse.transport = httpx.MockTransport(fake)
    c = TestClient(create_app(online, Runner(online, keep_awake=False), "t"), base_url="http://127.0.0.1:8765")
    c.headers["X-SimpleCut-Token"] = "t"
    assert c.get("/music/online/status").json() == {"on": True, "connected": False, "searches_left": None,
                                                     "limit_reached_until": None, "verified": None}
    assert c.post("/music/online/register", json={"email": "parent@example.com"}).json() == {
        "client_id": CLIENT_ID, "client_secret": SECRET}
    assert c.get("/music/online/status").json()["connected"] is True
    assert c.put("/music/online/credentials", json={"client_id": None, "client_secret": None}).status_code == 204
    assert c.put("/music/online/credentials", json={"client_id": CLIENT_ID, "client_secret": SECRET}).status_code == 204
    assert c.get("/music/online", params={"q": "x", "instrumental": "true"}).json()[0]["instrumental"] is True
    shelves_ = c.get("/music/online/shelves").json()
    assert shelves_[0]["key"] == "season" and shelves_[0]["songs"][0]["id"] == sid(1)
    assert c.get("/music/online/shelves", params={"project": "nope"}).status_code == 404
    assert c.get(f"/music/online/related/{sid(1)}").json()[0]["id"] == sid(2)
    r = c.get(f"/music/online/thumb/{sid(1)}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == PNG
    assert c.get("/music/online/thumb/x").status_code == 404
    online.settings.update({"music": {"online": False}})
    assert c.get("/music/online/shelves").status_code == 409
    assert c.get("/music/online/status").json()["on"] is False


def test_the_ui_tests_fake_openverse_answers_shelves_and_pictures(lib, monkeypatch):
    monkeypatch.setenv("SIMPLECUT_OPENVERSE_FAKE", "1")
    from engine import openverse_fake
    ov = openverse.Openverse(openverse_fake.transport())
    songs = ov.search("calm")
    assert len(songs) == 8 and all(s["thumbnail"] for s in songs)
    assert openverse.image_type(ov.thumb(songs[0]["id"]))
    assert ov.related(songs[0]["id"])


def test_the_ai_picks_a_films_music_from_fixed_words_only(online, tmp_path):
    from engine import songs
    from spike.config import Config, Endpoint
    from spike.llm import LocalModel
    from tests.fake_llama import FakeLlama
    from test_engine import fake_workspace
    e = fake_workspace(online, "Malta with the Nakamuras")
    p = online.create_project("Gozo", [e["id"]], "Snorkeling with Ana Nakamura at Dwejra", 1, 2)
    d = online.project_dir(p["id"])
    fake = FakeAccountOpenverse([row(id=sid(n)) for n in range(1, 5)])
    t = httpx.MockTransport(fake)
    assert online.music.suggested_songs(p["id"], transport=t) is None
    good = {"searches": [["carefree", "ukulele"], ["road trip", "indie", "happy"], ["peaceful", "piano"]]}
    replies = [{"searches": [["happy", "happy"], ["calm", "piano"], ["calm", "piano"]]}, good]
    with FakeLlama(lambda payload, i: json.dumps(replies[min(i, 1)])) as ai:
        assert songs.run_words(Config(), d, online.music.film_text(p["id"]), "calm", model=LocalModel(Endpoint(name="f", url=ai.url))) == {"searches": 3}
        assert "Dwejra" in ai.requests[0]["messages"][1]["content"]  # the person's own AI reads about the film
    got = online.music.suggested_songs(p["id"], transport=t)
    assert got["searches"] == good["searches"] and got["songs"] and len({s["id"] for s in got["songs"]}) == len(got["songs"])
    sent = [r.url.params["tags"] for r in fake.requests]
    assert sent == ['carefree ukulele "road trip" indie happy peaceful piano']  # and Openverse sees only these
    online.music.suggested_songs(p["id"], transport=t)
    assert len(fake.requests) == 1  # kept for a week
    # a file with other words in it sends none of them
    (d / "songs.json").write_text(json.dumps({"searches": [["Nakamura", "piano"], ["Dwejra"]], "at": 0}))
    online.music.suggested_songs(p["id"], transport=t)
    assert [r.url.params["tags"] for r in fake.requests[1:]] == ["piano"]


def test_several_words_find_songs_with_any_of_them(online):
    both, one = row(id=sid(1)), row(id=sid(2))
    fake = FakeAccountOpenverse([], by_query={"happy beach song": [both], "happy beach": [both, one]})
    t = httpx.MockTransport(fake)
    assert [s["id"] for s in online.music.search_online("happy beach song", transport=t)] == [sid(1), sid(2)]
    assert [dict(r.url.params).get("tags") for r in fake.requests] == [None, "happy beach"]
    online.music.search_online("ukulele", transport=t)
    assert len(fake.requests) == 3  # one word: nothing to widen


def test_suggested_songs_when_the_days_searches_are_used_up(online):
    e = online.create_event("Malta")
    p = online.create_project("Gozo", [e["id"]], "", 1, 2)
    kept = online.project_dir(p["id"]) / "songs.json"
    kept.write_text(json.dumps({"searches": [["happy", "ukulele"], ["calm", "piano"]], "at": 0}))
    none = httpx.MockTransport(FakeAccountOpenverse([], limit_after=0))
    with pytest.raises(MusicError, match="used up"):  # it says so, not that nothing fits
        online.music.suggested_songs(p["id"], transport=none)
    online.music.openverse.limit_reached_until = None
    songs = [row(id=sid(1), title="A", tags=[{"name": "calm"}]), row(id=sid(2), title="B", tags=[{"name": "metal"}]),
             row(id=sid(3), title="C", tags=[{"name": "calm"}, {"name": "piano"}])]
    online.music.search_online("anything", transport=httpx.MockTransport(FakeAccountOpenverse(songs)))
    online.music.openverse.limit_reached_until = None
    got = online.music.suggested_songs(p["id"], transport=none)
    assert [s["id"] for s in got["songs"]] == [sid(3), sid(1)]  # seen before, the best fit first
