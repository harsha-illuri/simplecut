from __future__ import annotations

import json
import re

import httpx
import pytest

from fake_llama import FakeLlama, user_text
from spike.config import Endpoint, NonLocalEndpointError
from spike.describe import DESCRIBE_SCHEMA, Context, load_catalog, run_describe
from spike.llm import LocalModel, ModelDown, ModelError, extract_json
from spike.shots import run_shots

CTX = Context(brief="A week by the sea with friends. Make it 7-10 minutes.")


def good_desc(duration: float, focus: str = "people") -> dict:
    return {
        "summary": "A test pattern moves across the frame.", "people": [], "setting": "studio",
        "place": None, "emotion": "neutral", "focus": focus,
        "moment_type": "play" if focus == "people" else "scenery",
        "best_span": {"start": 0.0, "end": round(min(duration, 2.5), 2)},
        "brief_fit": 3, "fit_reason": "fixture", "usable": True, "quality_issue": None,
    }


def shot_duration(payload) -> float:
    return float(re.search(r"This shot is ([\d.]+) seconds", user_text(payload)).group(1))


@pytest.fixture(scope="module")
def described_run(ingested):
    """A private copy of the ingested run: these tests rewrite catalog.jsonl, which the session's
    shared fixture catalog (used by plan, render and score tests) must keep."""
    import dataclasses
    import shutil

    shared, _ = ingested
    cfg = dataclasses.replace(shared, run_name="describe-tests", endpoints=list(shared.endpoints))
    shutil.copytree(shared.run_dir, cfg.run_dir, dirs_exist_ok=True)
    (cfg.run_dir / "catalog.jsonl").unlink(missing_ok=True)
    run_shots(cfg, detector="ffmpeg")
    return cfg


def _cfg_with(cfg, url):
    cfg.endpoints = [Endpoint(name="fake", url=url, model="fake-model")]
    cfg.default_endpoint = "fake"
    return cfg


@pytest.mark.slow
def test_describe_writes_valid_catalog_and_retries(described_run):
    cfg = described_run

    def respond(payload, i):
        assert payload["response_format"]["json_schema"]["schema"] == DESCRIBE_SCHEMA
        images = [p for p in payload["messages"][1]["content"] if p.get("type") == "image_url"]
        assert images and images[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        d = shot_duration(payload)
        if i == 0:
            return "Sure! Here is the shot: {not json"
        if i == 1:
            bad = good_desc(d)
            bad["best_span"] = {"start": 0, "end": d + 30}  # outside the shot
            return json.dumps(bad)
        return "```json\n" + json.dumps(good_desc(d, "people" if i % 2 else "place")) + "\n```"

    with FakeLlama(respond) as fake:
        recs = run_describe(_cfg_with(cfg, fake.url), CTX, workers=1)
        n_requests = len(fake.requests)

    assert recs and all(r["desc"] for r in recs)
    assert n_requests == len(recs) + 2  # one bad JSON, one bad span, each retried once
    assert sum(r["attempts"] > 1 for r in recs) == 1
    for r in recs:
        assert 0 <= r["desc"]["best_span"]["start"] < r["desc"]["best_span"]["end"] <= r["duration"]
        assert r["time"] and r["camera"]
    assert len(load_catalog(cfg.run_dir)) == len(recs)


@pytest.mark.slow
def test_describe_resumes_from_cache(described_run):
    cfg = described_run
    with FakeLlama(lambda p, i: json.dumps(good_desc(shot_duration(p)))) as fake:
        run_describe(_cfg_with(cfg, fake.url), CTX)
        before = len(fake.requests)
        run_describe(_cfg_with(cfg, fake.url), CTX)
        assert len(fake.requests) == before  # all cached
        run_describe(_cfg_with(cfg, fake.url), Context(brief="a different brief"), limit=2)
        assert len(fake.requests) == before + 2  # brief change invalidates


@pytest.mark.slow
def test_what_an_earlier_version_described_still_counts(described_run):
    with FakeLlama(lambda p, i: json.dumps(good_desc(shot_duration(p)))) as fake:
        run_describe(_cfg_with(described_run, fake.url), CTX)
        before = len(fake.requests)
        recs = run_describe(_cfg_with(described_run, fake.url), Context(brief="the brief in new words", earlier=CTX.brief))
        assert len(fake.requests) == before and all(r["desc"] for r in recs)


@pytest.mark.slow
def test_failures_are_recorded_not_cached(described_run):
    cfg = described_run
    with FakeLlama(lambda p, i: "never json") as fake:
        recs = run_describe(_cfg_with(cfg, fake.url), Context(brief="third brief"), limit=1)
        assert len(fake.requests) == 3
    assert recs[0]["desc"] is None and "bad_json" in recs[0]["error"]
    assert load_catalog(cfg.run_dir) == []


@pytest.mark.parametrize("status, words", [(500, "smaller model"), (404, "Choose another"), (401, "API key"), (None, "check that it's on")])
def test_an_ai_that_doesnt_work_says_what_to_do(monkeypatch, status, words):
    monkeypatch.setattr("spike.llm.BUSY_S", 0)

    def broken(request: httpx.Request):
        if status is None:
            raise httpx.ConnectError("no")
        return httpx.Response(status, text="CUDA error")

    m = LocalModel(Endpoint(name="x", url="http://127.0.0.1:9"), transport=httpx.MockTransport(broken))
    with pytest.raises(ModelDown, match=words) as e:
        m.chat_json([{"role": "user", "content": "hi"}], {"type": "object"})
    assert "CUDA" not in str(e.value) and len(str(e.value)) < 180  # the app shows the first 200 letters


@pytest.mark.slow
def test_gives_up_when_the_ai_stops_working(described_run, monkeypatch):
    from spike import describe
    asked = []

    def dead(model, seg, *a):
        asked.append(seg.id)
        raise ModelDown("the AI isn't answering")

    monkeypatch.setattr(describe, "GIVE_UP", 2)
    monkeypatch.setattr(describe, "describe_segment", dead)
    with pytest.raises(ModelDown):
        run_describe(_cfg_with(described_run, "http://127.0.0.1:9"), Context(brief="nobody there"))
    assert len(asked) == 2


def test_client_refuses_public_endpoints():
    with pytest.raises(NonLocalEndpointError):
        LocalModel(Endpoint(name="x", url="https://api.example.com"))


def test_client_ignores_proxy_env(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.com:3128")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example.com:3128")
    seen = []

    def handler(request: httpx.Request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}]})

    m = LocalModel(Endpoint(name="x", url="http://127.0.0.1:9"), transport=httpx.MockTransport(handler))
    assert m.http._trust_env is False
    r = m.chat_json([{"role": "user", "content": "hi"}], {"type": "object", "required": ["a"]})
    assert r.data == {"a": 1} and seen == ["http://127.0.0.1:9/v1/chat/completions"]


def test_schema_errors_raise_after_retries():
    m = LocalModel(Endpoint(name="x", url="http://127.0.0.1:9"),
                   transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
                       "choices": [{"message": {"content": '{"b": 2}'}}]})))
    with pytest.raises(ModelError, match="schema"):
        m.chat_json([{"role": "user", "content": "hi"}], {"type": "object", "required": ["a"]})


@pytest.mark.parametrize("extra", [{}, {"chat_template_kwargs": {"enable_thinking": False}}])
def test_a_model_that_only_thinks_is_asked_without_thinking(monkeypatch, extra):
    """Ollama ignores the chat template's switch: a thinking model used up its tokens and answered nothing."""
    monkeypatch.setattr("spike.llm._thinks", set())
    seen = []

    def ollama(request: httpx.Request):
        seen.append(json.loads(request.content))
        off = seen[-1].get("reasoning_effort") == "none"
        return httpx.Response(200, json={"choices": [
            {"finish_reason": "stop", "message": {"content": '{"a": 1}'}} if off
            else {"finish_reason": "length", "message": {"content": "", "reasoning": "Let me see"}}]})

    def ask(**more):
        m = LocalModel(Endpoint(name="x", url="http://127.0.0.1:9", model="thinker", extra={**extra, **more}), transport=httpx.MockTransport(ollama))
        return m.chat_json([{"role": "user", "content": "hi"}], {"type": "object", "required": ["a"]}, max_attempts=1)

    assert ask().data == {"a": 1} and len(seen) == 2
    assert ask().data == {"a": 1} and len(seen) == 3  # it's remembered
    assert seen[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    with pytest.raises(ModelError):  # the machine's own options win
        ask(reasoning_effort="high")
    assert seen[-1]["reasoning_effort"] == "high" and len(seen) == 4


def test_extract_json():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Here you go: {"a": {"b": 2}} done') == {"a": {"b": 2}}
    with pytest.raises(json.JSONDecodeError):
        extract_json("[1, 2]")


def test_api_key_comes_from_env(monkeypatch):
    seen = []

    def handler(request: httpx.Request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"a": 1}'}}]})

    ep = Endpoint(name="x", url="http://127.0.0.1:9", api_key_env="SIMPLECUT_TEST_KEY")
    with pytest.raises(ModelError, match="SIMPLECUT_TEST_KEY"):
        LocalModel(ep, transport=httpx.MockTransport(handler))
    monkeypatch.setenv("SIMPLECUT_TEST_KEY", "k123")
    LocalModel(ep, transport=httpx.MockTransport(handler)).chat_json(
        [{"role": "user", "content": "hi"}], {"type": "object"})
    assert seen == ["Bearer k123"]


@pytest.mark.slow
def test_models_write_separate_catalogs(described_run):
    cfg = described_run
    with FakeLlama(lambda p, i: json.dumps(good_desc(shot_duration(p)))) as fake:
        run_describe(_cfg_with(cfg, fake.url), CTX, limit=2, out_name="catalog-other.jsonl")
    assert len((cfg.run_dir / "catalog-other.jsonl").read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.slow
def test_sample_spreads_across_the_trip(described_run):
    cfg = described_run
    with FakeLlama(lambda p, i: json.dumps(good_desc(shot_duration(p)))) as fake:
        recs = run_describe(_cfg_with(cfg, fake.url), CTX, sample=3, out_name="catalog-sample.jsonl")
    takes = {r["take"] for r in recs}
    assert len(recs) == 3 and len(takes) == 3
