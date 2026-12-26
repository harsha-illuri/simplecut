from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

import make_fixtures  # noqa: E402

from spike import logs  # noqa: E402
from spike.config import Config  # noqa: E402


@pytest.fixture(scope="session")
def media() -> dict:
    """Synthetic footage (built once, cached in tests/fixtures/media)."""
    data = make_fixtures.build()
    data["root"] = make_fixtures.DEFAULT_OUT
    data["trip"] = make_fixtures.DEFAULT_OUT / "trip"
    return data


@pytest.fixture
def cfg(tmp_path) -> Config:
    logs.setup(None)
    return Config(
        runs_dir=tmp_path / "runs",
        run_name="test",
        shot_detector="ffmpeg",
        beat_tracker="onset",
    )


@pytest.fixture(scope="session")
def ingested(media, tmp_path_factory):
    """Fixtures run through ingest once per session."""
    from spike.ingest import ingest

    logs.setup(None)
    cfg = Config(runs_dir=tmp_path_factory.mktemp("runs"), run_name="fx",
                 shot_detector="ffmpeg", beat_tracker="onset")
    takes = ingest(cfg, media["trip"])
    return cfg, takes


@pytest.fixture(scope="session")
def fixture_catalog(ingested):
    """Fixtures through shots and a fake describer: a catalog with alternating focus."""
    import json
    import re

    from fake_llama import FakeLlama, user_text
    from spike.config import Endpoint
    from spike.describe import Context, run_describe
    from spike.shots import run_shots

    cfg, _ = ingested
    run_shots(cfg, detector="ffmpeg")

    def respond(payload, i):
        d = float(re.search(r"This shot is ([\d.]+) seconds", user_text(payload)).group(1))
        focus = "place" if i % 2 else "people"
        return json.dumps({
            "summary": "pattern", "people": [], "setting": "studio", "place": None, "emotion": "calm",
            "focus": focus, "moment_type": "scenery" if focus == "place" else "play",
            "best_span": {"start": 0.0, "end": round(min(d, 2.5), 2)}, "brief_fit": 1 + i % 5,
            "fit_reason": "fixture", "usable": True, "quality_issue": None})

    with FakeLlama(respond) as fake:
        cfg.endpoints = [Endpoint(name="fake", url=fake.url)]
        run_describe(cfg, Context(brief="fixture brief for the catalog"))
    return cfg


@pytest.fixture(autouse=True)
def _models_stay_in_tmp(tmp_path_factory, monkeypatch):
    """Nothing a test downloads or removes is the app's own."""
    monkeypatch.setenv("SIMPLECUT_MODELS", str(tmp_path_factory.getbasetemp() / "models"))


@pytest.fixture(autouse=True)
def _exports_stay_in_tmp(tmp_path, monkeypatch):
    """Films the tests export go to a temporary folder, never ~/Movies."""
    import engine.settings
    out = tmp_path / "exports"
    out.mkdir(exist_ok=True)
    monkeypatch.setattr(engine.settings, "DEFAULT_EXPORT", out)
