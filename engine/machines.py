"""AI machines: does each answer, which models it has, how fast it describes, and which one gets the work.

Work goes to the first machine in the Settings order that answers and has its model. Answers are cached for a
short while so the toolbar can ask often without each request probing every machine.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx

from spike.config import NonLocalEndpointError, check_endpoint

from engine.apps import ROOM, at, elsewhere, room
from engine.settings import BUILTIN

CACHE_S = 30.0
PROBE_TIMEOUT_S = 3.0


def _base(url: str) -> str:
    b = url.rstrip("/")
    return b[:-3] if b.endswith("/v1") else b


def probe(url: str, *, remote: bool = False, key: str | None = None, timeout: float = PROBE_TIMEOUT_S,
          transport: httpx.BaseTransport | None = None) -> dict:
    """{answers, models, error, seconds}: the server's model list from /v1/models (llama.cpp, OpenAI-style,
    Ollama), else Ollama's /api/tags. Nothing about the footage is sent."""
    try:
        check_endpoint(url, remote=remote)
    except NonLocalEndpointError as e:
        return {"answers": False, "models": [], "error": "refused", "detail": str(e), "seconds": 0.0}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=timeout, trust_env=False, transport=transport, headers=headers) as http:
            r = http.get(f"{_base(url)}/v1/models")
            if r.status_code == 200 and isinstance(r.json().get("data"), list):
                models = [m.get("id") for m in r.json()["data"] if m.get("id")]
            else:
                r2 = http.get(f"{_base(url)}/api/tags")
                if r2.status_code != 200:
                    code = r.status_code if r.status_code != 404 else r2.status_code
                    return {"answers": False, "models": [], "error": "auth" if code in (401, 403) else "http",
                            "detail": f"HTTP {code}", "seconds": round(time.monotonic() - t0, 2)}
                models = [m.get("name") for m in r2.json().get("models", []) if m.get("name")]
            models = [m for m in models if not elsewhere(m)]  # "this Mac" wouldn't be true of them
    except (httpx.HTTPError, ValueError) as e:
        return {"answers": False, "models": [], "error": "unreachable", "detail": type(e).__name__,
                "seconds": round(time.monotonic() - t0, 2)}
    return {"answers": True, "models": models, "error": None, "seconds": round(time.monotonic() - t0, 2)}


def has_model(models: list[str], model: str) -> bool:
    """A server with one model serves it whatever it's called (llama.cpp); otherwise the name must match."""
    if len(models) <= 1:
        return True
    m = model.lower()
    return any(x.lower() in (m, f"{m}:latest") or x.lower().split("/")[-1] == m for x in models)


def status(m: dict, p: dict) -> str:
    if not p["answers"]:
        return "unreachable"
    return "ready" if has_model(p["models"], m["model"]) else "model_missing"


class Machines:
    def __init__(self, settings, llama, *, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.llama = llama  # the built-in AI: it starts when there's work, so it's "ready" once it's downloaded
        self.transport = transport
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def _probe(self, m: dict, fresh: bool = False) -> dict:
        if m["id"] == BUILTIN:
            ok = self.llama.ready(m["model"])
            return {"answers": ok, "models": [m["model"]] if ok else [], "error": None if ok else "not_downloaded",
                    "seconds": 0.0, "checked": time.time()}
        key = (m["url"], m["model"], m["remote"])
        with self._lock:
            hit = self._cache.get(m["id"])
        if hit and not fresh and hit[1]["key"] == key and time.monotonic() - hit[0] < CACHE_S:
            return hit[1]
        p = probe(m["url"], remote=m["remote"], key=self.settings.keys.get(m["id"]), transport=self.transport)
        p["key"] = key
        p["checked"] = time.time()
        with self._lock:
            self._cache[m["id"]] = (time.monotonic(), p)
        return p

    def forget(self, mid: str | None = None) -> None:
        with self._lock:
            if mid:
                self._cache.pop(mid, None)
            else:
                self._cache.clear()

    def list(self, fresh: bool = False) -> dict:
        """Every machine with its status, and the one work goes to now."""
        ms = self.settings.machines()
        with ThreadPoolExecutor(max_workers=max(1, len(ms))) as pool:
            probes = list(pool.map(lambda m: self._probe(m, fresh), ms))
        out = []
        for m, p in zip(ms, probes):
            out.append({**m, "status": status(m, p), "models": p["models"], "error": p["error"],
                        "checked": p["checked"]})
        active = next((m["id"] for m in out if m["status"] == "ready"), None)
        for i, m in enumerate(out):
            m["state"] = ("connected" if m["id"] == active else "standby" if m["status"] == "ready" else m["status"])
        return {"machines": out, "active": active}

    def active(self) -> str | None:
        """The first machine, in order, that answers with its model; probed in order, stopping at the first."""
        for m in self.settings.machines():
            if status(m, self._probe(m)) == "ready":
                return m["id"]
        return None

    def check(self, url: str, remote: bool = False, key: str | None = None) -> dict:
        """For the Add machine sheet: where the address is, and whether it answers (and with which models)."""
        from engine.settings import where
        url = url.strip()
        if url and "://" not in url:
            url = "http://" + url
        try:
            place = where(url)
        except NonLocalEndpointError as e:
            return {"url": url, "where": None, "encrypted": False, "answers": False, "models": [],
                    "error": "bad_address", "detail": str(e)}
        p = probe(url, remote=True, key=key, transport=self.transport)
        return {"url": url, "where": place, "encrypted": url.startswith("https://"), "answers": p["answers"],
                "models": p["models"], "error": p["error"], "detail": p.get("detail")}

    def test(self, mid: str) -> dict:
        """Answers? Model there? Then one timed describe-sized call: three small synthetic frames, no footage."""
        m = self.settings.machine(mid)
        p = self._probe(m, fresh=True)
        out = {"id": mid, "answers": p["answers"], "model_installed": p["answers"] and has_model(p["models"], m["model"]),
               "error": p["error"], "detail": p.get("detail"), "seconds_per_shot": None}
        if not out["model_installed"]:
            return out
        if mid == BUILTIN:
            from engine.llama import LlamaError
            try:
                with self.llama.lease(m["model"]) as run:
                    return self._call(out, replace(self.settings.endpoint(m), url=run.url, api_key=run.key))
            except LlamaError as e:
                return {**out, "error": "model_failed", "detail": str(e)}
        out = self._call(out, self.settings.endpoint(m))
        got = room(at(m["url"]), m["model"], self.transport) if out["seconds_per_shot"] and m["where"] != "outside" else None
        return {**out, "room": got, "short": got is not None and got < ROOM // 2}

    def _call(self, out: dict, endpoint) -> dict:
        from spike.llm import LocalModel, ModelError, image_part
        model = LocalModel(endpoint, transport=self.transport)
        try:
            frames = [image_part(_test_frame(i)) for i in range(3)]
            schema = {"type": "object", "properties": {"what": {"type": "string", "maxLength": 80}},
                      "required": ["what"], "additionalProperties": False}
            reply = model.chat_json([{"role": "user", "content": [
                {"type": "text", "text": "These are three frames of a test pattern. Reply with JSON: "
                                         "{\"what\": a few words on what you see}."}, *frames]}],
                schema, max_tokens=60, max_attempts=2, schema_name="test")
            out["seconds_per_shot"] = round(reply.seconds, 1)
        except ModelError as e:
            out["error"] = "model_failed"
            out["detail"] = str(e)
        finally:
            model.close()
        return out


def _test_frame(i: int) -> bytes:
    """A 320x180 colour-bar test pattern as JPEG: made here, never from footage."""
    import cv2
    import numpy as np
    img = np.zeros((180, 320, 3), np.uint8)
    bars = [(192, 192, 192), (0, 192, 192), (192, 192, 0), (0, 192, 0), (192, 0, 192), (0, 0, 192), (192, 0, 0)]
    w = 320 // len(bars)
    for j, c in enumerate(bars):
        img[:, j * w:(j + 1) * w] = c
    cv2.circle(img, (60 + i * 100, 90), 24, (255, 255, 255), -1)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
    return buf.tobytes()
