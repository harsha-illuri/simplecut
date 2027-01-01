"""AI apps already on this computer: Ollama and LM Studio. When one has a model that can do SimpleCut's work, nothing big
has to be downloaded. Looking only asks this computer for its list of models; nothing is started or changed
before someone chooses one.

A model has to see pictures and be one we know can fill in SimpleCut's forms: some that see can't. Ollama also lists models
that run on its makers' servers; those are never offered here, because footage would leave the computer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from spike import system
from spike.system import MAC, WINDOWS

TIMEOUT_S = 2.0
LOAD_S = 300.0  # a big model from a slow disk
ROOM = 65536  # tokens, as for the built-in AI: planning a long film sends a list of all its shots
# What we know works, first what to suggest, and the least it may weigh on disk in GB: the small ones of a family miss too
# much, and Gemma's (e4b) weigh as much as its larger ones. Qwen3.5 9B comes first: it's good enough for most films, in half the time. A bigger one is offered beside it.
GOOD = (("qwen-?3\\.5[:-]9b", 5), ("qwen-?3\\.6", 5), ("qwen-?3\\.[5-9]", 5), ("qwen-?[4-9]", 5), ("qwen-?3-?vl", 4.5), ("gemma-?4(?![:-]e\\d)", 7))
MOST = 0.75  # of the computer's memory, for the model itself
APPS = {
    "ollama": {"name": "Ollama", "url": "http://127.0.0.1:11434"},
    "lmstudio": {"name": "LM Studio", "url": "http://127.0.0.1:1234"},
}
FOLDERS = {
    "ollama": ["/Applications/Ollama.app", "~/Applications/Ollama.app", "%LOCALAPPDATA%/Programs/Ollama/ollama.exe",
               "/usr/local/bin/ollama", "/usr/bin/ollama", "/etc/systemd/system/ollama.service", "/usr/lib/systemd/system/ollama.service"],
    "lmstudio": ["/Applications/LM Studio.app", "~/Applications/LM Studio.app", "%LOCALAPPDATA%/Programs/LM Studio/LM Studio.exe",
                 "/usr/bin/lm-studio", "/opt/LM Studio/lm-studio", "~/.lmstudio/bin/lms"],
}


def elsewhere(name: str) -> bool:
    """Whether this is one of the models Ollama runs on its makers' servers, by its name."""
    return bool(re.search(r"[:-]cloud$", name.lower()))


def rank(name: str, size: int, memory: int) -> tuple | None:
    """Smaller is better; None when it isn't one to offer."""
    if elsewhere(name) or name.startswith("simplecut-") or size > MOST * memory:
        return None
    return next(((i, -size) for i, (pattern, least) in enumerate(GOOD) if re.search(pattern, name.lower()) and size >= least * 1e9), None)


def _ollama(http: httpx.Client, base: str) -> list[dict]:
    out, all_ = [], http.get(f"{base}/api/tags").raise_for_status().json().get("models") or []
    names = {m["name"] for m in all_}
    for m in all_:
        made_from = (m.get("details") or {}).get("parent_model") or ""
        if made_from != m["name"] and {made_from, f"{made_from}:latest"} & names:
            continue  # another program's entry of the same model, with settings of its own: often less room to read
        can = m.get("capabilities")
        if can is None:  # older versions say it one model at a time
            can = http.post(f"{base}/api/show", json={"model": m["name"]}).json().get("capabilities") or []
        if "vision" in can and not m.get("remote_host"):
            out.append({"model": m["name"], "size": int(m.get("size") or 0), "thinks": "thinking" in can})
    return out


def _lmstudio(http: httpx.Client, base: str) -> list[dict]:
    got = http.get(f"{base}/api/v1/models").raise_for_status().json().get("models") or []
    return [{"model": m["key"], "size": int(m.get("size_bytes") or 0), "thinks": True}
            for m in got if m.get("type") == "llm" and (m.get("capabilities") or {}).get("vision")]


ASK = {"ollama": _ollama, "lmstudio": _lmstudio}


def _addresses() -> dict[str, str]:
    """Where each app would answer. SIMPLECUT_LOCAL_APPS ({"ollama": "http://127.0.0.1:1"}) replaces them all in tests."""
    said = os.environ.get("SIMPLECUT_LOCAL_APPS")
    return json.loads(said or "{}") if said is not None else {k: a["url"] for k, a in APPS.items()}


def installed(app: str) -> bool:
    if os.environ.get("SIMPLECUT_LOCAL_APPS") is not None:
        return False
    if app == "ollama" and shutil.which("ollama"):
        return True
    return any(Path(os.path.expandvars(f)).expanduser().exists() for f in FOLDERS[app]
               if f.startswith("%") == WINDOWS and ("Applications/" in f) == MAC)


def look(app: str, url: str, transport: httpx.BaseTransport | None = None) -> dict | None:
    """What an app offers: `state` is "ready" with a `model`, "no_model" when none of its models suit, "closed" when it's
    installed but doesn't answer. None when it isn't here."""
    out = {"id": app, "name": APPS[app]["name"], "url": url, "model": None, "size": 0, "models": []}
    try:
        with httpx.Client(timeout=TIMEOUT_S, trust_env=False, transport=transport) as http:
            found = ASK[app](http, url)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return {**out, "state": "closed"} if installed(app) else None
    memory = system.memory()
    good = sorted((r, m["model"], m) for m in found if (r := rank(m["model"], m["size"], memory)))
    if not good:
        return {**out, "state": "no_model"}
    best = good[0][2]
    return {**out, "state": "ready", "model": best["model"], "size": best["size"], "models": [m["model"] for _, _, m in good],
            "think": [m["model"] for _, _, m in good if m["thinks"]]}


def find(transport: httpx.BaseTransport | None = None) -> list[dict]:
    where = _addresses()
    if not where:
        return []
    with ThreadPoolExecutor(len(where)) as pool:
        return [x for x in pool.map(lambda a: look(a[0], a[1], transport), where.items()) if x]


def room(url: str, model: str, transport: httpx.BaseTransport | None = None) -> int | None:
    """How much a loaded model may read at once, in tokens, when the app says. What's over that is cut off without a word."""
    try:
        with httpx.Client(timeout=TIMEOUT_S, trust_env=False, transport=transport) as http:
            r = http.get(f"{url}/api/ps")
            if r.status_code == 200 and "models" in r.json():
                return next((m.get("context_length") for m in r.json()["models"] if model.removesuffix(":latest") == m["name"].removesuffix(":latest")), None)
            r = http.get(f"{url}/api/v1/models")
            if r.status_code == 200:
                return next((x["config"].get("context_length") for m in r.json()["models"] if m.get("key") == model for x in m.get("loaded_instances") or []), None)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def roomy(url: str, model: str, transport: httpx.BaseTransport | None = None) -> str:
    """The name of an Ollama model that reads enough at once. Ollama gives a model 4,000 tokens on most computers, and a
    request can't ask for more, so SimpleCut adds an entry of its own: the same model, with a longer setting. It shares
    the model's file, so nothing is downloaded or copied."""
    with httpx.Client(timeout=LOAD_S, trust_env=False, transport=transport) as http:
        http.post(f"{url}/api/generate", json={"model": model}).raise_for_status()  # loads it, and says how much it was given
        if (got := room(url, model, transport)) is None or got >= ROOM:
            return model
        mine = f"simplecut-{model.split('/')[-1]}"
        http.post(f"{url}/api/create", json={"model": mine, "from": model, "parameters": {"num_ctx": ROOM}, "stream": False}).raise_for_status()
        return mine


def connect(settings, app: str, model: str | None = None, transport: httpx.BaseTransport | None = None) -> dict:
    """Put an app's model to work: the one named, or the one we suggest. The same machine when it was already added."""
    a = look(app, _addresses().get(app, ""), transport)
    if not a or a["state"] != "ready":
        raise ValueError(f"{APPS[app]['name']} isn't ready. Open it and try again")
    for m in settings.machines():
        if at(m["url"]) == a["url"]:
            return m
    if model and model not in a["models"]:
        raise ValueError(f"{a['name']} doesn't have {model} any more")
    model = model or a["model"]
    thinks = model in a["think"]
    if app == "ollama":
        try:
            model = roomy(a["url"], model, transport)
        except httpx.HTTPError:
            raise ValueError("Ollama couldn't start its model. Try again, or download SimpleCut's own AI") from None
    return settings.add_machine({"name": a["name"], "url": a["url"], "model": model, "extra": {"reasoning_effort": "none"} if thinks and app == "ollama" else {}})


def at(url: str) -> str:
    """An address without its ending, so two ways of writing the same one match."""
    return re.sub(r"/v1$", "", url.rstrip("/")).replace("//localhost", "//127.0.0.1")
