"""Find music online: Openverse's search of openly licensed audio (openverse.org, run by WordPress).

Off until the user turns on Settings › Music › Find music online. What leaves the Mac: the words typed into the
search box, and fixed words for the browser's shelves and a film's suggestions (never a brief or a name), go to api.openverse.org; so do
song ids for a song's details, related songs and cover picture. A song's preview and download come from where
it's hosted (Jamendo, Freesound, Wikimedia). No footage, brief, names or anything else from the library is sent.

Without an account Openverse allows 10 searches a day (collections by tag or source count too; a song's
details, related songs and pictures don't), 20 results a search. Connecting (Settings › Music › Connect
Openverse) registers SimpleCut with the user's email, the only time it is sent, and raises that to about
10,000 requests a day once they click the link Openverse emails them. The app keeps the client id and secret in
the Keychain and hands them to the engine at start; the engine keeps them, and the token it trades them for, in
memory only: never on disk, never in a log.

Only licenses that allow a film over the music are offered: CC0, CC BY and CC BY-NC (personal films only, which
the app labels). No Derivatives is left out (a film made over a song counts as changing it), and so is
Share-Alike (the film would have to be shared under it too).
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from pathlib import Path

import httpx

from engine import __version__

ROOT = "https://api.openverse.org/v1/"
API = ROOT + "audio/"
REGISTER = ROOT + "auth_tokens/register/"
TOKEN = ROOT + "auth_tokens/token/"
KEY_INFO = ROOT + "rate_limit/"
LICENSES = ("cc0", "by", "by-nc")
PAGE_SIZE = 20  # the most Openverse returns to searches without an account
MIN_SECONDS = 60  # shorter clips are jingles and sound effects, not a film's music
MAX_BYTES = 80 * 1024 * 1024
MAX_THUMB_BYTES = 4 * 1024 * 1024
EXT = {"mp3": ".mp3", "mp32": ".mp3", "mpeg": ".mp3", "ogg": ".ogg", "oga": ".ogg", "opus": ".opus",
       "wav": ".wav", "flac": ".flac", "m4a": ".m4a", "aac": ".aac", "aif": ".aif", "aiff": ".aiff"}
HEADERS = {"User-Agent": f"SimpleCut/{__version__}"}
ID_RE = re.compile(r"^[0-9a-f-]{36}$")
DESCRIPTION = "SimpleCut, a Mac app that makes films from people's own footage, searching openly licensed music for its users"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

VOCAL_TAGS = {"vocal", "vocals", "singer", "femalesinger", "malesinger", "female", "male", "voice", "lyrics",
              "choir", "rap", "singing"}
MAX_TAGS = 6
NOT_CONNECTED_HINT = " Connect Openverse in Settings › Music for many more."


class OnlineError(ValueError):
    pass


def license_name(code: str, version: str | None) -> str:
    """'by', '3.0' -> 'CC BY 3.0'; 'cc0' -> 'CC0' (the names the library uses)."""
    if code == "cc0":
        return "CC0"
    if code == "pdm":
        return "Public domain"
    return f"CC {code.upper()}" + (f" {version}" if version else "")


def _tag_names(r: dict) -> list[str]:
    out = []
    for t in r.get("tags") or []:
        name = (t.get("name") if isinstance(t, dict) else t) or ""
        name = str(name).strip().lower()
        if name and name not in out:
            out.append(name)
    return out


def instrumental(tags: list[str], title: str = "") -> bool | None:
    """True when the song says it's instrumental, False when a tag suggests singing, else unknown."""
    if "instrumental" in tags or "instrumental" in title.lower():
        return True
    if any(t in VOCAL_TAGS for t in tags):
        return False
    return None


def _client(transport: httpx.BaseTransport | None, timeout: float = 20) -> httpx.Client:
    return httpx.Client(timeout=timeout, headers=HEADERS, transport=transport, follow_redirects=True)


def _result(r: dict) -> dict | None:
    secs = (r.get("duration") or 0) / 1000
    ext = EXT.get((r.get("filetype") or "mp3").lower())
    if r.get("license") not in LICENSES or secs < MIN_SECONDS or not ext or not str(r.get("url", "")).startswith("https://"):
        return None
    if not ID_RE.match(str(r.get("id", ""))):
        return None
    title = (r.get("title") or "Untitled").strip()
    tags = _tag_names(r)
    return {"id": r["id"], "title": title, "artist": (r.get("creator") or "").strip(),
            "license": license_name(r["license"], r.get("license_version")), "duration": round(secs, 1),
            "genres": [g for g in (r.get("genres") or []) if g][:3], "preview": r["url"],
            "page": r.get("foreign_landing_url") or "", "source": r.get("source") or "",
            "thumbnail": f"/music/online/thumb/{r['id']}" if r.get("thumbnail") else None,
            "instrumental": instrumental(tags, title),
            "tags": [t for t in tags if not t.startswith("speed_")][:MAX_TAGS]}


def _wait_words(seconds: float) -> str:
    if seconds >= 5400:
        return f"in about {round(seconds / 3600)} hours"
    if seconds >= 3600:
        return "in about an hour"
    if seconds >= 90:
        return f"in about {round(seconds / 60)} minutes"
    return "in a minute"


def _retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    m = re.search(r"available in (\d+) seconds", resp.text or "")
    return float(m.group(1)) if m else None


class Openverse:
    """One library's connection to Openverse: its credentials and token (memory only), and the limits seen."""

    def __init__(self, transport: httpx.BaseTransport | None = None, clock=time.time):
        self.transport = transport  # tests put a fake Openverse here
        self.clock = clock
        self._lock = threading.RLock()
        self._client_id: str | None = None
        self._secret: str | None = None
        self._token: str | None = None
        self._token_until = 0.0
        self.searches_left: int | None = None
        self.limit_reached_until: float | None = None
        self._verified: bool | None = None
        self._verified_at = 0.0

    def __repr__(self) -> str:  # never shows the secret or token
        return f"Openverse(connected={self.connected})"

    # --- credentials ----------------------------------------------------------------

    @property
    def connected(self) -> bool:
        return bool(self._client_id and self._secret)

    def set_credentials(self, client_id: str | None, client_secret: str | None) -> None:
        with self._lock:
            client_id, client_secret = (client_id or "").strip(), (client_secret or "").strip()
            if bool(client_id) != bool(client_secret):
                raise OnlineError("Openverse needs both the client id and the secret.")
            if len(client_id) > 200 or len(client_secret) > 500:
                raise OnlineError("That isn't an Openverse key.")
            self._client_id, self._secret = client_id or None, client_secret or None
            self._token, self._token_until = None, 0.0
            self._verified, self._verified_at = None, 0.0
            # the anonymous limits don't apply to a connected client (and a new one starts afresh)
            self.searches_left, self.limit_reached_until = None, None

    def register(self, email: str, transport: httpx.BaseTransport | None = None) -> dict:
        """Register SimpleCut with Openverse for this user. The email goes to Openverse only here. Returns
        {client_id, client_secret} for the app's Keychain, and starts using them."""
        email = (email or "").strip()
        if not EMAIL_RE.match(email) or len(email) > 254:
            raise OnlineError("That doesn't look like an email address.")
        try:
            with _client(transport or self.transport) as http:
                for _ in range(2):  # the name must be unique across Openverse: a clash gets another try
                    name = f"SimpleCut-{secrets.token_hex(4)}"
                    resp = http.post(REGISTER, json={"name": name, "description": DESCRIPTION, "email": email})
                    if resp.status_code == 400 and "name" in _json(resp):
                        continue
                    break
        except httpx.HTTPError:
            raise OnlineError("Couldn't reach Openverse. Check the internet connection.") from None
        if resp.status_code == 429:
            raise OnlineError("Openverse is getting too many requests from this Mac. Try again "
                              f"{_wait_words(_retry_after(resp) or 60)}.")
        if resp.status_code == 400:
            if "email" in _json(resp):
                raise OnlineError("Openverse didn't accept that email address.")
            raise OnlineError("Openverse didn't accept the registration. Try again later.")
        if resp.status_code >= 400:
            raise OnlineError(f"Openverse couldn't register SimpleCut right now ({resp.status_code}).")
        body = _json(resp)
        cid, secret = body.get("client_id"), body.get("client_secret")
        if not isinstance(cid, str) or not isinstance(secret, str) or not cid or not secret:
            raise OnlineError("Openverse's answer to the registration was not understood.")
        self.set_credentials(cid, secret)
        return {"client_id": cid, "client_secret": secret}

    def _bearer(self, http: httpx.Client, fresh: bool = False) -> dict:
        """The Authorization header when connected (a token fetched once and kept until it expires)."""
        with self._lock:
            if not self.connected:
                return {}
            if fresh or not self._token or self.clock() >= self._token_until:
                resp = http.post(TOKEN, data={"client_id": self._client_id, "client_secret": self._secret,
                                              "grant_type": "client_credentials"})
                if resp.status_code in (400, 401, 403):
                    self._token = None
                    raise OnlineError("Openverse didn't accept SimpleCut's key. Disconnect and connect Openverse "
                                      "again in Settings › Music.")
                if resp.status_code == 429:
                    raise self._limit_error(resp, search=False)
                resp.raise_for_status()
                body = _json(resp)
                token = body.get("access_token")
                if not isinstance(token, str) or not token:
                    raise OnlineError("Openverse's answer to SimpleCut's key was not understood.")
                self._token = token
                self._token_until = self.clock() + max(60.0, float(body.get("expires_in") or 3600)) - 60
            return {"Authorization": f"Bearer {self._token}"}

    # --- requests -------------------------------------------------------------------

    def _limit_error(self, resp: httpx.Response, search: bool) -> OnlineError:
        wait = _retry_after(resp)
        if search and (wait is None or wait > 120):
            self.limit_reached_until = self.clock() + (wait if wait is not None else 3600)
            self.searches_left = 0
            when = _wait_words(wait) if wait is not None else "later"
            msg = f"Openverse's daily searches for SimpleCut are used up. They come back {when}."
            return OnlineError(msg + ("" if self.connected else NOT_CONNECTED_HINT))
        return OnlineError(f"Openverse is getting too many requests right now. Try again {_wait_words(wait or 60)}.")

    def _seen_limits(self, resp: httpx.Response) -> None:
        """Remember how many searches are left today, from the rate-limit headers when Openverse sends them."""
        daily = {}
        for k, v in resp.headers.items():
            k = k.lower()
            if k.startswith("x-ratelimit-limit-") and v.strip().endswith("/day"):
                scope = k[len("x-ratelimit-limit-"):]
                avail = resp.headers.get(f"x-ratelimit-available-{scope}")
                if avail is not None and avail.strip().lstrip("-").isdigit():
                    daily[scope] = max(0, int(avail))
        if daily:
            search_scopes = [n for s, n in daily.items() if "search" in s]
            self.searches_left = min(search_scopes or daily.values())

    def _get(self, http: httpx.Client, url: str, params: dict | None = None, search: bool = False) -> httpx.Response:
        """GET with the token when connected: an expired or revoked token is fetched again once."""
        if search and self.limit_reached_until and self.clock() < self.limit_reached_until:
            wait = self.limit_reached_until - self.clock()
            raise OnlineError(f"Openverse's daily searches for SimpleCut are used up. They come back "
                              f"{_wait_words(wait)}." + ("" if self.connected else NOT_CONNECTED_HINT))
        resp = http.get(url, params=params, headers=self._bearer(http))
        if resp.status_code == 401 and self.connected:
            resp = http.get(url, params=params, headers=self._bearer(http, fresh=True))
        if resp.status_code == 429:
            raise self._limit_error(resp, search)
        if resp.status_code in (401, 403) and self.connected:
            raise OnlineError("Openverse didn't accept SimpleCut's key. Disconnect and connect Openverse again "
                              "in Settings › Music.")
        if search:
            self._seen_limits(resp)
            if resp.status_code < 400:
                self.limit_reached_until = None
        return resp

    def status(self, transport: httpx.BaseTransport | None = None, ask: bool = True) -> dict:
        """What Settings shows. `ask`: may ask Openverse whether the email link was clicked."""
        if self.limit_reached_until and self.clock() >= self.limit_reached_until:
            self.limit_reached_until = None
            self.searches_left = None
        return {"connected": self.connected, "searches_left": self.searches_left,
                "limit_reached_until": self.limit_reached_until,
                "verified": self.verified(transport) if ask else self._verified}

    def verified(self, transport: httpx.BaseTransport | None = None) -> bool | None:
        """Whether the user clicked Openverse's email link (higher limits apply only then). Asked at most every
        ten minutes until it is; None when not connected or Openverse doesn't say."""
        if not self.connected:
            return None
        if self._verified or self.clock() - self._verified_at < 600:
            return self._verified
        self._verified_at = self.clock()
        try:
            with _client(transport or self.transport, timeout=8) as http:
                resp = self._get(http, KEY_INFO)
                if resp.status_code < 400 and isinstance(_json(resp).get("verified"), bool):
                    self._verified = _json(resp)["verified"]
        except (httpx.HTTPError, OnlineError, ValueError):
            pass
        return self._verified

    def search(self, query: str, transport: httpx.BaseTransport | None = None, any_word: bool = False) -> list[dict]:
        """Songs for these words. Only the words are sent. Openverse finds songs that have every word somewhere, and has no
        "or" there. `any_word` looks in the songs' tags instead, where any of the words will do and songs with most of them
        come first."""
        q = " ".join(query.split())[:200]
        if not q:
            return []
        try:
            with _client(transport or self.transport) as http:
                resp = self._get(http, API, {"tags" if any_word else "q": q, "category": "music", "license": ",".join(LICENSES),
                                             "page_size": PAGE_SIZE}, search=True)
                resp.raise_for_status()
                rows = resp.json().get("results", [])
        except httpx.HTTPError:
            raise OnlineError("Couldn't reach Openverse. Check the internet connection.") from None
        return [x for x in map(_result, rows) if x]

    def related(self, openverse_id: str, transport: httpx.BaseTransport | None = None) -> list[dict]:
        """Songs Openverse finds like this one (doesn't count as a search)."""
        if not ID_RE.match(openverse_id):
            raise OnlineError("not an Openverse song")
        try:
            with _client(transport or self.transport) as http:
                resp = self._get(http, f"{API}{openverse_id}/related/")
                if resp.status_code == 404:
                    raise OnlineError("Openverse no longer lists this song.")
                resp.raise_for_status()
                rows = resp.json().get("results", [])
        except httpx.HTTPError:
            raise OnlineError("Couldn't reach Openverse. Check the internet connection.") from None
        return [x for x in map(_result, rows) if x and x["id"] != openverse_id]

    def thumb(self, openverse_id: str, transport: httpx.BaseTransport | None = None) -> bytes | None:
        """The song's cover picture, from Openverse's own thumbnail service; None when it has none."""
        if not ID_RE.match(openverse_id):
            raise OnlineError("not an Openverse song")
        try:
            with _client(transport or self.transport) as http:
                resp = self._get(http, f"{API}{openverse_id}/thumb/")
                if 400 <= resp.status_code < 500:  # none, or Openverse couldn't fetch it from the host
                    return None
                resp.raise_for_status()
                data = resp.content
        except httpx.HTTPError:
            raise OnlineError("Couldn't reach Openverse. Check the internet connection.") from None
        if not data or len(data) > MAX_THUMB_BYTES or not image_type(data):
            return None
        return data

    def download(self, openverse_id: str, folder: Path, transport: httpx.BaseTransport | None = None) -> tuple[Path, dict]:
        """Fetch the song's details from Openverse itself (never a URL the caller passes) and save the file in
        `folder`. Returns the file and the song's details. A song already downloaded is not fetched again."""
        if not ID_RE.match(openverse_id):
            raise OnlineError("not an Openverse song")
        part = None
        try:
            with _client(transport or self.transport, timeout=60) as http:
                resp = self._get(http, f"{API}{openverse_id}/")
                if resp.status_code == 404:
                    raise OnlineError("Openverse no longer lists this song.")
                resp.raise_for_status()
                song = _result(resp.json())
                if not song:
                    raise OnlineError("This song's license or file can't be used in a film.")
                ext = EXT[(resp.json().get("filetype") or "mp3").lower()]
                out = folder / f"{_safe(song['title'])} - {_safe(song['artist'] or 'Unknown')} ({openverse_id[:8]}){ext}"
                if out.exists():
                    return out, song
                folder.mkdir(parents=True, exist_ok=True)
                part = out.with_name(out.name + ".part")
                size = 0
                with http.stream("GET", song["preview"]) as r:  # the song's host: no Openverse token goes there
                    r.raise_for_status()
                    with part.open("wb") as f:
                        for chunk in r.iter_bytes():
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise OnlineError("This song's file is too large.")
                            f.write(chunk)
                if size == 0:
                    raise OnlineError("The song's host sent an empty file.")
                part.rename(out)
                return out, song
        except httpx.HTTPError:
            raise OnlineError("Couldn't download the song. Check the internet connection.") from None
        finally:
            if part is not None:
                part.unlink(missing_ok=True)


def _json(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def image_type(data: bytes) -> str | None:
    """The picture's media type from its first bytes; None if it isn't a picture SimpleCut shows."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _safe(text: str) -> str:
    return re.sub(r"[^\w\s.,'()&-]+", "", text).strip()[:60] or "Untitled"


# anonymous, for scripts and tests: the engine goes through a library's Openverse

def search(query: str, *, transport: httpx.BaseTransport | None = None) -> list[dict]:
    return Openverse(transport).search(query)


def download(openverse_id: str, folder: Path, *, transport: httpx.BaseTransport | None = None) -> tuple[Path, dict]:
    return Openverse(transport).download(openverse_id, folder)
