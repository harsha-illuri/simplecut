"""A stand-in Openverse for the app's UI tests: SIMPLECUT_OPENVERSE_FAKE=1 makes the engine answer every Openverse
request from here, so tests and screenshots never reach api.openverse.org or spend its daily searches.

Songs are invented (titles from a fixed list, artist "Fixture Band"); cover pictures are generated gradients.
Searches containing "zznothing", "zzdown" or "zzlimit" answer with no songs, an outage, or the daily limit.
"""

from __future__ import annotations

import hashlib
import struct
import zlib

import httpx

TITLES = ["Golden Hour", "Paper Boats", "Slow Tide", "Summer Lanterns", "Back Roads", "Kite Day", "Warm Static",
          "First Snow", "Little Parade", "Harbour Lights", "Driftwood", "Sunday Bikes", "Open Windows", "Long Way Home",
          "Fireflies", "Morning Dock", "Sea Glass", "Cartwheels"]


def _id(i: int) -> str:
    return f"{i:08x}-f1c7-4000-8000-{i:012x}"


def _row(i: int) -> dict:
    title = TITLES[i % len(TITLES)]
    return {"id": _id(i), "title": title, "creator": "Fixture Band", "license": ["by", "cc0", "by-nc"][i % 3],
            "license_version": "4.0", "duration": 90000 + 7000 * i, "filetype": "mp3", "genres": ["acoustic"],
            "url": f"https://fixture.invalid/{i}.mp3", "foreign_landing_url": f"https://fixture.invalid/{i}",
            "source": "fixture", "thumbnail": f"https://fixture.invalid/{i}.png",
            "tags": [{"name": "instrumental" if i % 4 else "vocals"}, {"name": "acoustic"}]}


def _png(seed: str, size: int = 96) -> bytes:
    """A diagonal two-colour gradient, as a PNG."""
    h = hashlib.sha1(seed.encode()).digest()
    a, b = h[:3], h[3:6]
    rows = b""
    for y in range(size):
        rows += b"\0"
        for x in range(size):
            t = (x + y) / (2 * size - 2)
            rows += bytes(int(a[c] * (1 - t) * 0.8 + b[c] * t * 0.9) for c in range(3))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def _handle(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if req.url.host != "api.openverse.org":
        return httpx.Response(404)
    if path == "/v1/audio/":
        q = req.url.params.get("tags") or req.url.params.get("q", "")
        if "zznothing" in q:  # the tests' words for each state the browser can be in
            return httpx.Response(200, json={"results": []})
        if "zzdown" in q:
            return httpx.Response(503)
        if "zzlimit" in q:
            return httpx.Response(429, json={"detail": "Request was throttled."})
        start = sum(map(ord, q)) % 7
        return httpx.Response(200, json={"results": [_row(start + i) for i in range(8)]})
    parts = path.strip("/").split("/")  # v1 audio <id> [related|thumb]
    if len(parts) >= 3 and parts[1] == "audio":
        i = int(parts[2][:8], 16)
        if len(parts) == 3:
            return httpx.Response(200, json=_row(i))
        if parts[3] == "related":
            return httpx.Response(200, json={"results": [_row(i + k) for k in range(1, 7)]})
        if parts[3] == "thumb":
            return httpx.Response(200, content=_png(parts[2]), headers={"content-type": "image/png"})
    if path.startswith("/v1/rate_limit"):
        return httpx.Response(200, json={"verified": False})
    return httpx.Response(404)


def transport() -> httpx.MockTransport:
    return httpx.MockTransport(_handle)
