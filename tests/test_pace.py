"""How much longer an analysis takes (engine.pace): from its speed so far, and from earlier ones."""

import json

from engine.pace import Pace

NAMES = ("ingest", "shots", "audio", "faces", "describe")


def stages(running, **counts):
    at = NAMES.index(running)
    return [{"name": n, "state": "done" if i < at else "running" if i == at else "pending", **(counts if i == at else {})}
            for i, n in enumerate(NAMES)]


def footage(tmp_path, minutes=10, shots=60):
    run = tmp_path / "run"
    run.mkdir()
    (run / "media.jsonl").write_text(json.dumps({"duration": minutes * 60}) + "\n", encoding="utf-8")
    (run / "shots.jsonl").write_text("".join(json.dumps({"junk": "blur" if i % 2 else None}) + "\n" for i in range(2 * shots)), encoding="utf-8")
    return run


def test_nobody_knows_until_the_ai_has_been_watched_once(tmp_path):
    pace = Pace(tmp_path, footage(tmp_path), "small")
    assert pace.left(stages("shots", done=4, total=10, **{"from": 0}, since=0), now=40) is None
    assert pace.left(stages("describe", done=2, total=60, **{"from": 1}, since=0), now=10) is None  # one shot is no speed
    assert pace.left(stages("describe", done=11, total=60, **{"from": 1}, since=0), now=50) == 5 * 49


def test_the_next_analysis_knows_from_the_start(tmp_path):
    run = footage(tmp_path)
    Pace(tmp_path, run, "small").learn({"name": "describe", "done": 60, "total": 60, "from": 1, "since": 100.0, "last": 395.0})
    pace = Pace(tmp_path, run, "small")
    assert pace.known == {"describe:small": 5.0}
    # the shots aren't found yet: one for every 8 s of 10 minutes; then sound and faces at the usual speed
    assert pace.left(stages("shots")) == 5.0 * 75 + 10 * (3 + 5 + 2)
    assert pace.left(stages("audio")) == 5.0 * 60 + 10 * (5 + 2)  # 60 shots worth describing
    assert Pace(tmp_path, run, "large").left(stages("audio")) is None, "another AI has another speed"


def test_work_that_was_done_before_says_nothing_about_speed(tmp_path):
    pace = Pace(tmp_path, footage(tmp_path), "small")
    pace.known["describe:small"] = 1.0
    # 90 of 100 previews were there already; the 5 since took 50 s, so the last 5 take 50 more
    left = pace.left(stages("ingest", step="proxies", done=95, total=100, **{"from": 90}, since=0), now=50)
    assert left == 50 + 10 * (3 + 5 + 2) + 75


def test_before_the_videos_are_looked_at_there_is_no_answer(tmp_path):
    pace = Pace(tmp_path, tmp_path / "nothing", "small")
    pace.known["describe:small"] = 1.0
    assert pace.left(stages("ingest", step="probe", done=3, total=9, **{"from": 0}, since=0), now=1) is None


def test_speeds_are_learned_slowly_and_only_from_enough(tmp_path):
    pace = Pace(tmp_path, footage(tmp_path), "small")
    pace.learn({"name": "audio", "done": 2, "total": 3, "from": 0, "since": 0.1, "last": 9.0})
    assert pace.known == {}
    pace.learn({"name": "audio", "done": 9, "total": 10, "from": 0, "since": 1.0, "last": 46.0})
    assert pace.known == {"audio": 5.0}  # 5 s for each of 10 recordings, over 10 minutes
    pace.learn({"name": "audio", "done": 9, "total": 10, "from": 0, "since": 1.0, "last": 136.0})
    assert pace.known == {"audio": 10.0}
