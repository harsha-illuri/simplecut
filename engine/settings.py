"""Settings: what the user changes in the app's Settings, kept in <library>/settings.json.

The engine owns them, so the app, `python -m engine` and overnight jobs read the same values; the app edits
them through /settings and /machines. local.toml stays a developer override: a processing key set there wins,
and /settings reports it as locked. Machines are imported from local.toml once (the default endpoint first),
then live here. API keys are never written anywhere: the app keeps them in the Keychain and hands them to the
engine, which holds them in memory.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from dataclasses import replace
from pathlib import Path

from spike.files import read_text
from spike.system import LINUX, MAC, movies_dir, nvidia, replace_file
from spike.config import Config, Endpoint, NonLocalEndpointError, check_endpoint, endpoint_host, is_private_host

CHOICES = {
    "proxy_encoder": ("h264_videotoolbox" if MAC else "h264_nvenc", "libx264"),
    "shot_detector": ("transnetv2", "ffmpeg"),
    "beat_tracker": ("beat_this", "onset"),
}
ADVANCED = tuple(CHOICES)
DEFAULT_EXPORT = movies_dir()  # tests point this at a temporary folder

DEFAULTS: dict = {
    "machines": None,  # None until imported from local.toml
    "tonight": "01:00",
    "keep_awake": True,
    "power_only": False,
    "notifications": {"enabled": True, "analysed": True, "cut_ready": True, "exported": True, "failed": True},
    "export_folder": None,  # None: the person's folder for films
    "allow_downloads": True,
    "debug_log": False,
    "faces": {"enabled": True, "matching": "balanced", "ask_children": True},
    "film": {"auto_length": True, "min_minutes": 7.0, "max_minutes": 10.0, "balance": "auto", "music_level": 0.3, "duck": "a_lot",
             "crossfade_s": 2.0, "end_on_music": False, "auto_color": True, "titles": True},
    "export": {"resolution": "1080p", "format": "h264", "bitrate": None},  # bitrate: Mbps; None: right for the size
    "music": {"folders": [], "licensed_only": False, "online": False},  # online: Find music online (openverse.py)
    "advanced": {"proxy_encoder": None, "shot_detector": None, "beat_tracker": None},  # None: the default
}
ENUMS = {
    ("faces", "matching"): ("strict", "balanced", "loose"),
    ("film", "balance"): ("auto", "family", "even", "places"),
    ("film", "duck"): ("off", "a_little", "a_lot"),
    ("export", "resolution"): ("720p", "1080p", "1440p", "4k"),
    ("export", "format"): ("h264", "hevc"),
}
RANGES = {("film", "min_minutes"): (1, 60), ("film", "max_minutes"): (1, 60), ("film", "music_level"): (0, 1),
          ("film", "crossfade_s"): (0.5, 6), ("export", "bitrate"): (1, 200)}
# recognise / suggest similarity for each matching level (people.py)
MATCHING = {"strict": (0.65, 0.55), "balanced": (0.60, 0.50), "loose": (0.55, 0.45)}
BALANCE = {"auto": None, "family": "mostly people", "even": "an even mix", "places": "mostly places and sights"}
DUCK = {"off": None, "a_little": 4, "a_lot": 8}  # sidechain compression ratio
BUILTIN = "builtin"  # the machine that is SimpleCut's own llama.cpp (llama.py), whose address changes each run
MACHINE_FIELDS = ("id", "name", "url", "model", "timeout_s", "extra", "remote")


class SettingsError(ValueError):
    pass


def _pretty(name: str, url: str) -> str:
    host = endpoint_host(url)
    if host in ("localhost", "127.0.0.1", "::1"):
        return "This Mac" if MAC else "This PC"
    return re.sub(r"[-_]+", " ", name).strip().capitalize() or host


def where(url: str) -> str:
    """'this_mac', 'home' or 'outside': for the machine list and the privacy statement."""
    host = endpoint_host(url)
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"):
        return "this_mac"
    return "home" if is_private_host(host) else "outside"


class Settings:
    def __init__(self, root: Path, base: Config, *, first_machine: str | None = None):
        self.path = Path(root) / "settings.json"
        self.base = base
        self._lock = threading.RLock()
        self.keys: dict[str, str] = {}  # machine id -> API key, memory only
        saved = json.loads(read_text(self.path)) if self.path.exists() else {}
        self.data = self._merge(copy.deepcopy(DEFAULTS), saved)
        if self.data["machines"] is None and self.base.endpoints:  # first run only: removed machines stay removed
            self.data["machines"] = self._import(first_machine)
            self._write()
        if self.data["machines"] is None:
            self.data["machines"] = []
        self.apply_environment()

    # --- reading ---------------------------------------------------------------

    @staticmethod
    def _merge(into: dict, saved: dict) -> dict:
        for k, v in saved.items():
            if k in into and isinstance(into[k], dict) and isinstance(v, dict):
                into[k] = {**into[k], **{kk: vv for kk, vv in v.items() if kk in into[k]}}
            elif k in into:
                into[k] = v
        return into

    def _import(self, first: str | None) -> list[dict]:
        eps = list(self.base.endpoints)
        lead = first or self.base.default_endpoint
        eps.sort(key=lambda e: e.name != lead)
        return [{"id": e.name, "name": _pretty(e.name, e.url), "url": e.url, "model": e.model,
                 "timeout_s": e.timeout_s, "extra": e.extra, "remote": e.remote} for e in eps]

    def get(self, *path: str):
        with self._lock:
            v = self.data
            for p in path:
                v = v[p]
            return copy.deepcopy(v)

    @property
    def locked(self) -> list[str]:
        """Settings local.toml sets, which this file can't change."""
        return [k for k in ADVANCED if k in self.base.explicit]

    def export_folder(self) -> Path:
        f = self.data["export_folder"]
        return Path(f) if f else DEFAULT_EXPORT

    def tonight(self) -> tuple[int, int]:
        h, m = self.data["tonight"].split(":")
        return int(h), int(m)

    def thresholds(self) -> tuple[float, float]:
        return MATCHING[self.data["faces"]["matching"]]

    def public(self) -> dict:
        with self._lock:
            out = copy.deepcopy(self.data)
        out.pop("machines")
        out["export_folder"] = str(self.export_folder())
        out["export_folder_is_default"] = self.data["export_folder"] is None
        out["locked"] = self.locked
        out["effective"] = {k: getattr(self.config(self.base), k) for k in ADVANCED}
        out["config_file"] = str(self.base.source) if self.base.source else None
        return out

    # --- machines ----------------------------------------------------------------

    def machines(self) -> list[dict]:
        with self._lock:
            ms = copy.deepcopy(self.data["machines"])
        for m in ms:
            m["where"] = where(m["url"])
            m["key"] = m["id"] in self.keys
        return ms

    def machine(self, mid: str) -> dict:
        for m in self.machines():
            if m["id"] == mid:
                return m
        raise KeyError(mid)

    def endpoint(self, m: dict) -> Endpoint:
        return Endpoint(name=m["id"], url=m["url"], model=m["model"], timeout_s=float(m.get("timeout_s") or 600),
                        extra=dict(m.get("extra") or {}), remote=bool(m.get("remote")), api_key=self.keys.get(m["id"]))

    def _check_machine(self, m: dict) -> dict:
        m = {k: m[k] for k in MACHINE_FIELDS if k in m}
        name, url = str(m.get("name") or "").strip(), str(m.get("url") or "").strip()
        if not name:
            raise SettingsError("give the machine a name")
        if not url:
            raise SettingsError("give the machine an address")
        if "://" not in url:
            url = "http://" + url
        try:
            check_endpoint(url, remote=bool(m.get("remote")))
        except NonLocalEndpointError as e:
            if where(url) == "outside" and not m.get("remote"):
                raise SettingsError("this address is outside your home network; confirm sending footage there "
                                    "(remote = true)") from None
            raise SettingsError(str(e)) from None
        model = str(m.get("model") or "").strip()
        if not model:
            raise SettingsError("pick a model")
        timeout = float(m.get("timeout_s") or 600)
        if not 10 <= timeout <= 3600:
            raise SettingsError("the timeout is between 10 seconds and an hour")
        extra = m.get("extra") or {}
        if not isinstance(extra, dict):
            raise SettingsError("extra request fields must be a JSON object")
        return {"id": m.get("id") or uuid.uuid4().hex[:8], "name": name, "url": url, "model": model,
                "timeout_s": timeout, "extra": extra, "remote": bool(m.get("remote")) and where(url) == "outside"}

    def add_machine(self, m: dict) -> dict:
        m = self._check_machine({**m, "id": None})
        with self._lock:
            self.data["machines"].append(m)
            self._write()
        return self.machine(m["id"])

    def use_builtin(self, model: str) -> None:
        """Put the built-in AI to work with this model: last in the order when there are other machines, so theirs
        stays the user's choice."""
        with self._lock:
            mine = next((m for m in self.data["machines"] if m["id"] == BUILTIN), None)
            if mine:
                mine["model"] = model
            else:
                self.data["machines"].append({"id": BUILTIN, "name": "Built-in AI", "url": "http://127.0.0.1", "model": model,
                                              "timeout_s": 600.0, "extra": {"chat_template_kwargs": {"enable_thinking": False}},
                                              "remote": False})
            self._write()

    def update_machine(self, mid: str, changes: dict) -> dict:
        if mid == BUILTIN:
            raise SettingsError("the built-in AI is set up by SimpleCut; choose its model instead")
        with self._lock:
            ms = self.data["machines"]
            i = next((i for i, m in enumerate(ms) if m["id"] == mid), None)
            if i is None:
                raise KeyError(mid)
            ms[i] = self._check_machine({**ms[i], **{k: v for k, v in changes.items() if v is not None}, "id": mid})
            self._write()
        return self.machine(mid)

    def remove_machine(self, mid: str) -> None:
        with self._lock:
            before = len(self.data["machines"])
            self.data["machines"] = [m for m in self.data["machines"] if m["id"] != mid]
            if len(self.data["machines"]) == before:
                raise KeyError(mid)
            self.keys.pop(mid, None)
            self._write()

    def order_machines(self, ids: list[str]) -> list[dict]:
        with self._lock:
            by_id = {m["id"]: m for m in self.data["machines"]}
            if sorted(ids) != sorted(by_id):
                raise SettingsError("the order must list every machine once")
            self.data["machines"] = [by_id[i] for i in ids]
            self._write()
        return self.machines()

    def set_key(self, mid: str, key: str | None) -> None:
        self.machine(mid)
        if key:
            self.keys[mid] = key
        else:
            self.keys.pop(mid, None)

    # --- changing ------------------------------------------------------------------

    def update(self, patch: dict) -> dict:
        """Apply a partial change, all or nothing. Unknown keys and bad values are refused."""
        with self._lock:
            new = copy.deepcopy(self.data)
            for k, v in patch.items():
                if k == "machines" or k not in DEFAULTS:
                    raise SettingsError(f"unknown setting {k!r}")
                if isinstance(DEFAULTS[k], dict):
                    if not isinstance(v, dict):
                        raise SettingsError(f"{k} is a group of settings")
                    for kk, vv in v.items():
                        if kk not in DEFAULTS[k]:
                            raise SettingsError(f"unknown setting {k}.{kk}")
                        new[k][kk] = self._check((k, kk), vv)
                else:
                    new[k] = self._check((k,), v)
            f = new["film"]
            if f["min_minutes"] > f["max_minutes"]:
                raise SettingsError("the shortest length can't be longer than the longest")
            self.data = new
            self._write()
        self.apply_environment()
        return self.public()

    def _check(self, key: tuple, v):
        default = DEFAULTS[key[0]] if len(key) == 1 else DEFAULTS[key[0]][key[1]]
        name = ".".join(key)
        if key in ENUMS:
            if v not in ENUMS[key]:
                raise SettingsError(f"{name} is one of {', '.join(ENUMS[key])}")
            return v
        if key[0] == "advanced":
            if v is not None and v not in CHOICES[key[1]]:
                raise SettingsError(f"{name} is one of {', '.join(CHOICES[key[1]])}")
            if key[1] in self.base.explicit:
                raise SettingsError(f"{key[1]} is set in local.toml; change it there")
            return v
        if key == ("export", "bitrate") and v is None:
            return None
        if key == ("tonight",):
            if not isinstance(v, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
                raise SettingsError("tonight is a time like 01:00")
            return v
        if key == ("export_folder",):
            if v is None:
                return None
            p = Path(str(v)).expanduser()
            if not p.is_absolute():
                raise SettingsError("the export folder must be a full path")
            if not p.is_dir():
                raise SettingsError("that export folder doesn't exist")
            return str(p)
        if key == ("music", "folders"):
            if not isinstance(v, list) or not all(isinstance(x, str) and Path(x).is_absolute() for x in v):
                raise SettingsError("music folders are full paths")
            return list(dict.fromkeys(v))
        if isinstance(default, bool):
            if not isinstance(v, bool):
                raise SettingsError(f"{name} is on or off")
            return v
        if isinstance(default, (int, float)) or key == ("export", "bitrate"):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise SettingsError(f"{name} is a number")
            lo, hi = RANGES.get(key, (float("-inf"), float("inf")))
            if not lo <= v <= hi:
                raise SettingsError(f"{name} is between {lo:g} and {hi:g}")
            return float(v)
        raise SettingsError(f"can't change {name}")

    def _write(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        replace_file(tmp, self.path)

    # --- applying ---------------------------------------------------------------------

    def config(self, cfg: Config) -> Config:
        """cfg with these settings applied: the machines as endpoints, and processing choices local.toml leaves."""
        adv = {k: v for k, v in self.data["advanced"].items() if v is not None and k not in self.base.explicit}
        if LINUX and nvidia() and "proxy_encoder" not in {*adv, *self.base.explicit}:
            adv["proxy_encoder"] = "h264_nvenc"  # ingest falls back by itself
        machines = self.machines()
        eps = [self.endpoint(m) for m in machines]
        lead = eps[0].name if eps else None
        return replace(cfg, endpoints=eps or cfg.endpoints, default_endpoint=lead or cfg.default_endpoint, **adv)

    def apply_environment(self) -> None:
        """Model downloads: blocked for the libraries that respect these (Hugging Face) and for our own code."""
        if self.data["allow_downloads"]:
            os.environ.pop("SIMPLECUT_NO_DOWNLOADS", None)
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["SIMPLECUT_NO_DOWNLOADS"] = "1"
            os.environ["HF_HUB_OFFLINE"] = "1"
