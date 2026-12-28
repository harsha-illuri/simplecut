"""Local configuration (local.toml) and the local-only endpoint guard.

local.toml is gitignored and holds the footage path and model endpoints.
An endpoint may be any address, but one outside the home network (not
localhost or a private-LAN address) must say `remote = true`: that is the
user's confirmation that frames and descriptions of their footage go there.
See local.example.toml.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from spike.system import WINDOWS, data_dir

DEFAULT_CONFIG = Path("local.toml")
CONFIG_ENV = "SIMPLECUT_CONFIG"
MODELS_ENV = "SIMPLECUT_MODELS"

# Explicit allow-list. ipaddress.is_private also accepts benchmark and
# documentation ranges, which are not home-network addresses.
_PRIVATE_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "127.0.0.0/8",  # loopback
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",  # link-local
        "100.64.0.0/10",  # CGNAT, used by Tailscale-style home overlays
        "::1/128",
        "fc00::/7",  # unique local
        "fe80::/10",  # link-local
    )
]
# Names that cannot resolve through public DNS: mDNS and the reserved home zone.
_PRIVATE_SUFFIXES = (".local", ".home.arpa")


class ConfigError(ValueError):
    pass


class NonLocalEndpointError(ConfigError):
    """Raised when a model endpoint could send data off the home network unconfirmed."""


def _ip_is_private(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in _PRIVATE_NETS)


def endpoint_host(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise NonLocalEndpointError(f"endpoint scheme must be http or https, got {parts.scheme!r}")
    if parts.username or parts.password:
        raise NonLocalEndpointError("endpoint URLs must not carry credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise NonLocalEndpointError("endpoint URL has no host")
    return host


def is_private_host(host: str) -> bool:
    """Static check: localhost, a private IP literal, or a .local/.home.arpa name."""
    host = host.rstrip(".").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return _ip_is_private(ipaddress.ip_address(host))
    except ValueError:
        pass
    return host.endswith(_PRIVATE_SUFFIXES)


def assert_private_endpoint(url: str, *, resolve: bool = False) -> None:
    """Raise unless url points at localhost or the private LAN.

    With resolve=True, hostnames are also resolved and every address they
    resolve to must be private (guards against a .local name pointing out).
    """
    host = endpoint_host(url)
    if not is_private_host(host):
        raise NonLocalEndpointError(
            f"endpoint host {host!r} is not localhost or a private-LAN address"
        )
    if resolve:
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            raise NonLocalEndpointError(f"cannot resolve endpoint host {host!r}") from e
        for info in infos:
            addr = info[4][0].split("%")[0]
            if not _ip_is_private(ipaddress.ip_address(addr)):
                raise NonLocalEndpointError(f"endpoint host {host!r} resolves to a public address")


def check_endpoint(url: str, *, remote: bool = False, resolve: bool = False) -> None:
    """Raise if url is malformed, or outside the home network without remote=True."""
    host = endpoint_host(url)
    if remote:
        return
    try:
        assert_private_endpoint(url, resolve=resolve)
    except NonLocalEndpointError as e:
        raise NonLocalEndpointError(
            f"{e}; set remote = true for this endpoint to send footage frames and text to {host!r}"
        ) from None


@dataclass
class Endpoint:
    name: str
    url: str  # base URL of a llama.cpp server, e.g. http://192.168.1.20:8080
    model: str = "qwen4-35b-a3b"
    timeout_s: float = 600.0
    # Extra request fields passed to llama.cpp as-is, e.g.
    # extra = { chat_template_kwargs = { enable_thinking = false } }
    extra: dict = field(default_factory=dict)
    # Name of an environment variable holding the server's API key (Strata's
    # --access lan issues one). The key itself never goes in config or code.
    api_key_env: str | None = None
    # True confirms an address outside the home network (a friend's machine, an
    # API provider). Settings sets it after showing what will be sent there.
    remote: bool = False
    # Set by the engine from the app's Keychain; never read from or written to a file.
    api_key: str | None = field(default=None, repr=False)


def default_models_dir() -> Path:
    """Where downloaded AI models live (see spike/models.py)."""
    return Path(os.environ.get(MODELS_ENV) or data_dir() / "models").expanduser()


@dataclass
class Config:
    footage_dir: Path | None = None
    runs_dir: Path = Path("runs")
    library_dir: Path | None = None  # the engine's library (default ~/Library/Application Support/SimpleCut)
    models_dir: Path = field(default_factory=default_models_dir)  # downloaded AI models
    run_name: str = "trip"
    endpoints: list[Endpoint] = field(default_factory=list)
    default_endpoint: str | None = None
    brief_file: Path | None = None  # the brief, plain text
    people_file: Path | None = None  # optional: one "Name: how to recognise them" per line
    story_spec: Path | None = None  # hand-written story spec (TOML)
    proxy_encoder: str = "libx264"  # h264_videotoolbox on the Mac, h264_nvenc with an NVIDIA card
    proxy_height: int = 720
    shot_detector: str = "transnetv2"  # or "ffmpeg" (scene score), used by the tests
    beat_tracker: str = "beat_this"  # or "onset", used by the tests
    # Per-camera settings keyed by camera name as ingest reports it, e.g.
    # [cameras."DJI Osmo Pocket 3"] lut = "dlog.cube", clock_offset_s = -36000
    cameras: dict[str, dict] = field(default_factory=dict)
    event_luts: dict | None = None  # the event's LUTs, chosen in the app: {"cameras": {name: path}, "files": {...}}
    explicit: frozenset[str] = frozenset()  # top-level keys local.toml sets (they override Settings)
    source: Path | None = None  # the local.toml these came from

    @property
    def run_dir(self) -> Path:
        return self.runs_dir / self.run_name

    def endpoint(self, name: str | None = None) -> Endpoint:
        if not self.endpoints:
            raise ConfigError("there's no AI for this yet. Download one, or add a computer that has one, in Settings › Machines")
        name = name or self.default_endpoint or (self.endpoints[0].name if self.endpoints else None)
        for ep in self.endpoints:
            if ep.name == name:
                return ep
        raise ConfigError(f"no endpoint named {name!r} in config")


def parse_config(data: dict, base: Path = Path(".")) -> Config:
    def path(v):
        p = Path(os.path.expanduser(v))
        return p if p.is_absolute() else base / p

    cfg = Config(explicit=frozenset(data))
    if "footage_dir" in data:
        cfg.footage_dir = path(data["footage_dir"])
    if "runs_dir" in data:
        cfg.runs_dir = path(data["runs_dir"])
    if "library_dir" in data:
        cfg.library_dir = path(data["library_dir"])
    if "models_dir" in data:
        cfg.models_dir = path(data["models_dir"])
    for key in ("brief_file", "people_file", "story_spec"):
        if key in data:
            setattr(cfg, key, path(data[key]))
    for key in ("run_name", "proxy_encoder", "shot_detector", "beat_tracker", "default_endpoint"):
        if key in data:
            setattr(cfg, key, str(data[key]))
    for cam, settings in (data.get("cameras") or {}).items():
        settings = dict(settings)
        if "lut" in settings:
            settings["lut"] = str(path(settings["lut"]))
        cfg.cameras[cam] = settings
    if "proxy_height" in data:
        cfg.proxy_height = int(data["proxy_height"])
    for name, ep in (data.get("endpoints") or {}).items():
        if isinstance(ep, str):
            ep = {"url": ep}
        endpoint = Endpoint(name=name, **ep)
        try:
            check_endpoint(endpoint.url, remote=endpoint.remote)
        except NonLocalEndpointError as e:
            raise NonLocalEndpointError(f"endpoint {name!r}: {e}") from None
        cfg.endpoints.append(endpoint)
    return cfg


def load_config(path: str | Path | None = None) -> Config:
    """Load local.toml (or $SIMPLECUT_CONFIG). A missing file gives defaults."""
    path = Path(path or os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG)
    if not path.exists():
        return Config()
    with path.open("rb") as f:
        data = tomllib.load(f)
    cfg = parse_config(data, base=path.parent)
    cfg.source = path.resolve()
    return cfg


def downloads_allowed() -> bool:
    """False when Settings blocks model downloads (the engine sets SIMPLECUT_NO_DOWNLOADS)."""
    return os.environ.get("SIMPLECUT_NO_DOWNLOADS") != "1"


class DownloadBlocked(RuntimeError):
    def __init__(self, what: str):
        super().__init__(f"Download blocked in Settings: the {what} model isn't on this {'PC' if WINDOWS else 'Mac'} yet")
