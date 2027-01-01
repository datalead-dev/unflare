"""One plain HTTP request before any browser starts.

This is the cheapest thing unflare does, and on plenty of targets it is the only
thing it needs to do:

* a plain 200 with readable HTML: no browser launch at all
* a hard block: fail in a few hundred milliseconds instead of launching Chrome
* a challenge: hand over to the browser already knowing what to expect

It uses the standard library, so it adds no dependency and cannot fail because
of a missing package.
"""

from __future__ import annotations

import gzip
import io
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from typing import Any

from .signals import looks_like_challenge_response

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

MAX_BODY = 96 * 1024


@dataclass
class Preflight:
    url: str
    status: int | None = None
    headers: dict[str, str] = field(default_factory=dict)
    body: str = ""
    hint: str = "unknown"        # plain | challenge | blocked | unknown
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status is not None and not self.error

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "status": self.status,
            "hint": self.hint,
            "error": self.error,
            "server": self.headers.get("server", ""),
            "cf_mitigated": self.headers.get("cf-mitigated", ""),
            "bytes": len(self.body),
        }


def _decode(raw: bytes, encoding: str) -> str:
    encoding = (encoding or "").lower()
    try:
        if encoding == "gzip":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
        elif encoding == "deflate":
            raw = zlib.decompress(raw)
    except OSError:
        pass
    return raw.decode("utf-8", "replace")


def preflight(url: str, timeout_s: float = 10.0, proxy: str | None = None) -> Preflight:
    """Fetch ``url`` once, without a browser. Never raises."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate",
        },
    )
    opener = urllib.request.build_opener()
    if proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    result = Preflight(url=url)
    try:
        with opener.open(request, timeout=timeout_s) as response:
            result.status = getattr(response, "status", None)
            result.headers = {k.lower(): v for k, v in response.headers.items()}
            raw = response.read(MAX_BODY)
            result.body = _decode(raw, result.headers.get("content-encoding", ""))
    except urllib.error.HTTPError as exc:
        result.status = exc.code
        result.headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        try:
            result.body = _decode(exc.read(MAX_BODY), result.headers.get("content-encoding", ""))
        except Exception:  # noqa: BLE001
            result.body = ""
    except (urllib.error.URLError, OSError, ValueError) as exc:
        result.error = str(exc)
        return result
    result.hint = looks_like_challenge_response(result.status, result.headers, result.body)
    return result
