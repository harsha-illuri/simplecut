"""Client for a local llama.cpp server (OpenAI-compatible chat API).

The endpoint is checked again here, with DNS resolution, and HTTP proxy
environment variables are ignored, so requests can only go to the home LAN.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
from dataclasses import dataclass, field

import httpx
import jsonschema

from spike import logs
from spike.config import Endpoint, check_endpoint


BUSY_S = 3.0  # before asking a machine that stumbled once more

class ModelError(RuntimeError):
    """The model server failed or never produced valid output."""


class ModelDown(ModelError):
    """The model server doesn't work at all, whatever it's asked. The message says what to do about it."""


def _refused(status: int) -> ModelError:
    if status in (401, 403):
        return ModelDown(f"the AI refused the request (HTTP {status}). Check its API key in Settings")
    if status == 404:
        return ModelDown("the AI doesn't have this model any more (HTTP 404). Choose another in Settings")
    if status >= 500:
        return ModelDown(f"the AI's model wouldn't load, or stopped working (HTTP {status}). It may need more memory than is free: "
                         "close other apps, or choose a smaller model in Settings")
    return ModelError(f"the AI couldn't use the request (HTTP {status})")


@dataclass
class Reply:
    data: dict
    attempts: int
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    prompt_tps: float = 0.0  # llama.cpp timings, when reported
    gen_tps: float = 0.0
    errors: list[str] = field(default_factory=list)  # error kinds of failed attempts


def image_part(jpeg: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)


def extract_json(text: str) -> dict:
    """Parse a JSON object from model text, tolerating code fences and chatter."""
    text = _FENCE.sub("", text.strip())
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise
        obj = json.loads(text[start : end + 1])
    if not isinstance(obj, dict):
        raise json.JSONDecodeError("top level is not an object", text, 0)
    return obj


def _error_hint(e: jsonschema.ValidationError) -> str:
    path = "/".join(str(p) for p in e.absolute_path) or "(root)"
    return f"at {path}: {e.message}"


# Models that spent a whole reply thinking, as (server, model): from then on they're asked not to think.
_thinks: set[tuple[str, str]] = set()


def _without_thinking(extra: dict) -> dict:
    """The request fields that turn thinking off: Ollama and others read reasoning_effort, llama.cpp and vLLM the template's."""
    return {"reasoning_effort": "none", **extra,
            "chat_template_kwargs": {"enable_thinking": False, **(extra.get("chat_template_kwargs") or {})}}


class LocalModel:
    def __init__(self, endpoint: Endpoint, *, resolve: bool = True, transport: httpx.BaseTransport | None = None):
        check_endpoint(endpoint.url, remote=endpoint.remote, resolve=resolve)
        self.endpoint = endpoint
        self.base = endpoint.url.rstrip("/")
        if self.base.endswith("/v1"):
            self.base = self.base[:-3]
        headers = {}
        if endpoint.api_key:
            headers["Authorization"] = f"Bearer {endpoint.api_key}"
        elif endpoint.api_key_env:
            key = os.environ.get(endpoint.api_key_env)
            if not key:
                raise ModelError(f"environment variable {endpoint.api_key_env} (API key for {endpoint.name}) is not set")
            headers["Authorization"] = f"Bearer {key}"
        self.http = httpx.Client(timeout=endpoint.timeout_s, trust_env=False, transport=transport, headers=headers)

    def close(self) -> None:
        self.http.close()

    def _post(self, payload: dict) -> dict:
        try:
            r = self.http.post(f"{self.base}/v1/chat/completions", json=payload)
            if r.status_code in (500, 502, 503):  # Ollama says so when a model couldn't load at once; the next try finds room
                time.sleep(BUSY_S)
                r = self.http.post(f"{self.base}/v1/chat/completions", json=payload)
        except httpx.ReadTimeout:
            raise ModelDown("the AI took too long to answer (ReadTimeout). A smaller model may work better") from None
        except httpx.HTTPError as e:
            raise ModelDown(f"the AI isn't answering ({type(e).__name__}). If it runs in another app or on another computer, "
                            "check that it's on") from None
        if r.status_code != 200:
            logs.content("model server HTTP %d: %s", r.status_code, r.text[:2000])
            raise _refused(r.status_code)
        return r.json()

    def _ask(self, payload: dict) -> dict:
        """One reply. A thinking model can use up all of its tokens before it answers; it's then asked again without
        thinking, unless the machine's extra options say how much to think."""
        extra, key = self.endpoint.extra, (self.base, self.endpoint.model)
        chosen = "reasoning_effort" in extra or (extra.get("chat_template_kwargs") or {}).get("enable_thinking") is True
        if key in _thinks and not chosen:
            return self._post({**payload, **_without_thinking(extra)})
        body = self._post({**payload, **extra})
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        thought = message.get("reasoning") or message.get("reasoning_content")
        if chosen or not thought or (message.get("content") and choice.get("finish_reason") != "length"):
            return body
        _thinks.add(key)
        return self._post({**payload, **_without_thinking(extra)})

    def chat_json(
        self,
        messages: list[dict],
        schema: dict,
        *,
        check=None,
        max_attempts: int = 3,
        max_tokens: int = 1024,
        temperature: float = 0.2,
        schema_name: str = "reply",
    ) -> Reply:
        """Ask for JSON matching schema; retry with feedback on bad output.

        check(data) may return a list of extra problems (e.g. times outside a
        shot); they are sent back like schema errors.
        """
        messages = list(messages)
        t0 = time.monotonic()
        reply = Reply(data={}, attempts=0, seconds=0)
        for attempt in range(1, max_attempts + 1):
            reply.attempts = attempt
            payload = {
                "model": self.endpoint.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": schema_name, "strict": True, "schema": schema},
                },
            }
            body = self._ask(payload)
            usage = body.get("usage") or {}
            reply.prompt_tokens += int(usage.get("prompt_tokens") or 0)
            reply.completion_tokens += int(usage.get("completion_tokens") or 0)
            timings = body.get("timings") or {}
            reply.prompt_tps = float(timings.get("prompt_per_second") or reply.prompt_tps)
            reply.gen_tps = float(timings.get("predicted_per_second") or reply.gen_tps)
            choice = (body.get("choices") or [{}])[0]
            text = (choice.get("message") or {}).get("content") or ""
            problems: list[str] = []
            try:
                data = extract_json(text)
            except json.JSONDecodeError:
                reply.errors.append("bad_json")
                problems = ["the reply was not a single valid JSON object"]
            else:
                errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(data), key=lambda e: list(e.path))
                if errs:
                    reply.errors.append("schema")
                    problems = [_error_hint(e) for e in errs[:8]]
                elif check is not None:
                    problems = list(check(data) or [])
                    if problems:
                        reply.errors.append("check")
                if not problems:
                    reply.data = data
                    reply.seconds = time.monotonic() - t0
                    return reply
            logs.content("attempt %d rejected: %s\n%s", attempt, problems, text[:4000])
            messages = messages + [
                {"role": "assistant", "content": text[:8000]},
                {"role": "user", "content": "Your reply had problems:\n- " + "\n- ".join(problems)
                 + "\nReply again with only the corrected JSON object."},
            ]
        reply.seconds = time.monotonic() - t0
        raise ModelError(f"no valid reply after {max_attempts} attempts ({', '.join(reply.errors)})")
