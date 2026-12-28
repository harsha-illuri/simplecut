from __future__ import annotations

import json

import pytest

from fake_llama import FakeLlama, user_text
from spike import bench, score
from spike.ingest import Take, TakePart
from spike.plan import Spec, run_plan

TAKES = [Take(id="T001", camera="c", created=None, duration=14.0, gps=None, orientation="landscape", hdr=None,
              key="k", parts=[TakePart("action/GX010042.MP4", 0, 8), TakePart("action/GX020042.MP4", 8, 6)])]


def test_parse_time():
    assert score.parse_time("1:05") == 65 and score.parse_time(7) == 7 and score.parse_time("0:01:02.5") == 62.5


def test_file_times_map_into_merged_takes():
    iv = score.to_take_time(TAKES, "action/GX020042.MP4", 1.0, 3.0)
    assert (iv.take, iv.start, iv.end) == ("T001", 9.0, 11.0)
    assert score.to_take_time(TAKES, "GX010042.MP4", 0, 2).start == 0  # bare file names work
    assert score.to_take_time(TAKES, "nope.mp4", 0, 1) is None


def test_hit_needs_enough_overlap():
    m = score.Interval("T001", 10, 16)
    assert score.hit(m, [score.Interval("T001", 15, 20)], 1.0)
    assert not score.hit(m, [score.Interval("T001", 15.5, 20)], 1.0)
    assert not score.hit(m, [score.Interval("T002", 10, 16)], 1.0)
    short = score.Interval("T001", 10, 10.8)  # shorter than min overlap: half of it suffices
    assert score.hit(short, [score.Interval("T001", 10.3, 12)], 1.0)
    assert not score.hit(short, [score.Interval("T001", 10.5, 12)], 1.0)


@pytest.mark.slow
def test_score_cli_reports_recall_and_stages_without_labels(fixture_catalog, tmp_path, capsys):
    cfg = fixture_catalog
    spec = Spec(min_minutes=0.1, max_minutes=0.2, places_share_min=0.0, places_share_max=1.0)
    plan = run_plan(cfg, "brief", spec, baseline=True, out_name="plan-score.json")
    first = plan["chapters"][0]["slots"][0]
    must = tmp_path / "must.toml"
    must.write_text(
        f'[[must]]\nfile = "{first["source"]}"\nstart = {first["source_in"]}\nend = {first["source_out"]}\n'
        'label = "SECRET LABEL one"\n'
        '[[must]]\nfile = "phone/IMG_0002.MOV"\nstart = 3.2\nend = 4.8\nlabel = "SECRET LABEL black"\n'
        '[[must]]\nfile = "missing.MOV"\nstart = 0\nend = 1\n', encoding="utf-8")
    clips = tmp_path / "insta360.csv"
    clips.write_text(f"file,start,end\n{first['source']},{first['source_in']},{first['source_out']}\n", encoding="utf-8")
    cfg_file = tmp_path / "local.toml"
    cfg_file.write_text(f'runs_dir = "{cfg.runs_dir.as_posix()}"\nrun_name = "{cfg.run_name}"\n', encoding="utf-8")
    assert score.main(["--config", str(cfg_file), "--must", str(must), "plan-score.json",
                       "--clips", str(clips)]) == 0
    out = capsys.readouterr()
    text = out.out + out.err
    assert "SECRET" not in text
    assert "must-haves: 2 (of 3 listed)" in text
    assert "plan-score.json: recall 1/2 = 50%" in text
    assert "missed #2: dropped as junk: black" in text
    assert "insta360.csv: recall 1/2" in text


@pytest.mark.slow
def test_bench_prints_rates_for_each_endpoint(ingested, tmp_path, capsys):
    cfg, _ = ingested

    def respond(payload, i):
        import re
        d = float(re.search(r"This shot is ([\d.]+) seconds", user_text(payload)).group(1))
        return json.dumps({"summary": "pattern", "people": [], "setting": "s", "place": None, "emotion": "calm",
                           "focus": "place", "moment_type": "scenery", "best_span": {"start": 0, "end": min(d, 2)},
                           "brief_fit": 2, "fit_reason": "x", "usable": True, "quality_issue": None})

    with FakeLlama(respond) as fake:
        cfg_file = tmp_path / "local.toml"
        cfg_file.write_text(f'runs_dir = "{(tmp_path / "runs").as_posix()}"\n'
                            f'[endpoints.desktop]\nurl = "{fake.url}"\nmodel = "fake"\n'
                            f'[endpoints.mac]\nurl = "{fake.url}"\nmodel = "fake"\n', encoding="utf-8")
        assert bench.main(["--config", str(cfg_file), "--shots", "2"]) == 0
        assert len(fake.requests) == 6  # 2 endpoints x (1 warm-up + 2 timed)
    out = capsys.readouterr().out
    rows = [l for l in out.splitlines() if l.startswith(("desktop", "mac"))]
    assert len(rows) == 2 and all("45.0" in r for r in rows)  # gen tok/s from llama.cpp timings
