from __future__ import annotations

import json

import pytest

from fake_llama import FakeLlama, user_text
from spike.compare import build
from spike.config import Endpoint
from spike.describe import Context, run_describe


@pytest.mark.slow
def test_compare_page_puts_models_side_by_side(fixture_catalog):
    import dataclasses
    import re

    cfg = dataclasses.replace(fixture_catalog, endpoints=[])  # don't change the shared config

    def respond(tag):
        def r(p, i):
            d = float(re.search(r"This shot is ([\d.]+) seconds", user_text(p)).group(1))
            return json.dumps({"summary": f"{tag} says <hello>", "people": [], "setting": "s", "place": None,
                               "emotion": "calm", "focus": "place", "moment_type": "scenery",
                               "best_span": {"start": 0, "end": min(d, 2)}, "brief_fit": 2, "fit_reason": "x",
                               "usable": True, "quality_issue": None})
        return r

    for tag in ("alpha", "beta"):
        with FakeLlama(respond(tag)) as fake:
            cfg.endpoints = [Endpoint(name=tag, url=fake.url, model=f"model-{tag}")]
            run_describe(cfg, Context(brief=f"compare {tag}"), sample=3, out_name=f"catalog-{tag}.jsonl")
    path, n, models = build(cfg.run_dir, [cfg.run_dir / "catalog-alpha.jsonl", cfg.run_dir / "catalog-beta.jsonl"])
    page = path.read_text(encoding="utf-8")
    assert n == 3 and models == ["model-alpha", "model-beta"]
    assert page.count("<img src=\"data:image/jpeg;base64,") == 9
    assert "alpha says &lt;hello&gt;" in page and "beta says" in page  # escaped
