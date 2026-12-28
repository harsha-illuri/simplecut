"""Privacy rules that code can enforce: confirmed endpoints, quiet logs."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from spike import logs
from spike.config import (
    NonLocalEndpointError,
    assert_private_endpoint,
    check_endpoint,
    load_config,
    parse_config,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("url", [
    "http://localhost:8080",
    "http://127.0.0.1:8080/v1",
    "http://[::1]:8080",
    "http://192.168.1.50:8080",
    "http://10.0.0.7:8080",
    "http://172.20.1.2:8080",
    "http://desktop.local:8080",
    "http://gpu-box.home.arpa:8080",
    "http://[fd12:3456::1]:8080",
])
def test_private_endpoints_accepted(url):
    assert_private_endpoint(url)


@pytest.mark.parametrize("url", [
    "https://api.openai.com/v1",
    "https://api.anthropic.com",
    "http://8.8.8.8:8080",
    "http://172.32.0.1:8080",  # just outside 172.16/12
    "http://198.18.0.1:8080",  # benchmark range, which ipaddress calls private
    "http://desktop.lan:8080",  # .lan is not reserved and can resolve publicly
    "http://example.com",
    "http://user:pw@127.0.0.1:8080",
    "ftp://127.0.0.1",
    "http://[::ffff:8.8.8.8]:80",
])
def test_public_endpoints_rejected(url):
    with pytest.raises(NonLocalEndpointError):
        assert_private_endpoint(url)


def test_config_rejects_unconfirmed_public_endpoint():
    with pytest.raises(NonLocalEndpointError, match="remote = true"):
        parse_config({"endpoints": {"cloud": {"url": "https://api.example.com"}}})


def test_confirmed_remote_endpoint_accepted():
    """A friend's machine or an API provider is allowed once the user confirms it."""
    cfg = parse_config({"endpoints": {"friend": {"url": "https://gpu.example.com/v1", "remote": True}}})
    assert cfg.endpoints[0].remote
    check_endpoint("http://203.0.113.9:8080", remote=True)


@pytest.mark.parametrize("url", ["http://user:pw@gpu.example.com", "ftp://gpu.example.com", "http://"])
def test_remote_endpoints_still_need_a_clean_url(url):
    with pytest.raises(NonLocalEndpointError):
        check_endpoint(url, remote=True)


def _check_config_file(path: Path):
    with path.open("rb") as f:
        data = tomllib.load(f)
    for name, ep in (data.get("endpoints") or {}).items():
        url = ep if isinstance(ep, str) else ep.get("url", "")
        remote = not isinstance(ep, str) and bool(ep.get("remote"))
        try:
            check_endpoint(url, remote=remote)
        except NonLocalEndpointError:
            pytest.fail(f"endpoint {name!r} in {path.name} is outside the home network without remote = true")


def test_example_config_endpoints_are_local():
    _check_config_file(ROOT / "local.example.toml")
    assert load_config(ROOT / "local.example.toml").endpoints


def test_local_config_endpoints_are_confirmed():
    """Your own local.toml, when present: local, or remote only where you said so."""
    path = ROOT / "local.toml"
    if not path.exists():
        pytest.skip("no local.toml on this machine")
    _check_config_file(path)


def test_no_cloud_apis_in_code():
    """No provider is built in: a remote endpoint is always one the user typed."""
    pattern = re.compile(
        r"api\.openai\.com|api\.anthropic\.com|generativelanguage\.googleapis|"
        r"OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|openrouter\.ai|api\.together",
        re.I,
    )
    for path in (ROOT / "spike").rglob("*.py"):
        assert not pattern.search(path.read_text(encoding="utf-8")), f"cloud API reference in {path.name}"


def test_content_logs_never_reach_console(tmp_path, capsys):
    logs.setup(tmp_path, local_debug=False)
    logs.content("a toddler in a pink swimsuit")
    logs.info("described %d shots", 3)
    err = capsys.readouterr().err
    assert "toddler" not in err and "described 3 shots" in err
    assert not (tmp_path / "debug.log").exists()


def test_local_debug_writes_content_to_file_only(tmp_path, capsys):
    logs.setup(tmp_path, local_debug=True)
    logs.content("a toddler in a pink swimsuit")
    assert "toddler" not in capsys.readouterr().err
    assert "toddler" in (tmp_path / "debug.log").read_text(encoding="utf-8")
    logs.setup(None)


def test_crash_prints_type_not_message(capsys):
    logs.setup(None)

    @logs.quiet_main
    def boom():
        raise ValueError("Sam blowing out candles")

    assert boom() == 1
    err = capsys.readouterr().err
    assert "ValueError" in err and "Sam" not in err


def test_footage_and_runs_are_gitignored():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for entry in ("footage/", "runs/", "local.toml", "*.mp4", "*.MOV"):
        assert entry in ignore


@pytest.mark.ml
def test_no_library_keeps_a_tracking_id(tmp_path):
    pytest.importorskip("faster_whisper")
    code = ("import engine.api, numpy as np\n"
            "from faster_whisper.vad import get_speech_timestamps\n"
            "get_speech_timestamps(np.zeros(16000, dtype='float32'))\n"
            "from huggingface_hub import constants\n"
            "print(constants.HF_HUB_DISABLE_TELEMETRY)\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ORT_", "HF_", "DO_NOT"))}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={**env, "HOME": str(tmp_path)}, check=True, capture_output=True, text=True).stdout
    left = [p for p in tmp_path.rglob("*") if p.is_file() and ("Microsoft" in p.parts or "deviceid" in p.name)]
    assert not left and out.strip() == "True"
