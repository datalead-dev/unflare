"""Cookie reuse between runs.

A ``cf_clearance`` cookie is what Cloudflare hands back once it has decided a
visitor is fine. While it is still valid, the next run can skip the whole
challenge. That is the cheapest speed win in the library: no browser dance, no
clicks, no waiting.

Only Cloudflare's own cookies are stored. Application session cookies are not,
because caching someone's logged-in session is not this library's business.

The store is a small JSON file, written atomically and readable only by its
owner. Cookie values are never logged.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from typing import Any

CLOUDFLARE_COOKIES = (
    "cf_clearance",
    "__cf_bm",
    "__cfwaitingroom",
    "cf_chl_2",
    "cf_chl_prog",
    "cf_chl_seq",
)

DEFAULT_PATH = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "unflare", "sessions.json"
)


def _host(url: str) -> str:
    from urllib.parse import urlparse

    return (urlparse(url).hostname or "").lower()


def _relevant(name: str) -> bool:
    return any(name == c or name.startswith(c) for c in CLOUDFLARE_COOKIES)


class SessionStore:
    """A tiny, boring, crash-tolerant cookie cache."""

    def __init__(self, path: str | None = DEFAULT_PATH, max_age_hours: float | None = 12.0) -> None:
        self.path = path
        self.max_age_seconds = None if max_age_hours is None else max_age_hours * 3600
        self._data: dict[str, Any] | None = None

    # -- storage --------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        if self._data is not None:
            return self._data
        if not self.path or not os.path.exists(self.path):
            self._data = {"version": 1, "hosts": {}}
            return self._data
        try:
            with open(self.path, encoding="utf-8") as handle:
                raw = json.load(handle)
            if not isinstance(raw, dict) or not isinstance(raw.get("hosts"), dict):
                raise ValueError("unexpected shape")
        except (OSError, ValueError, json.JSONDecodeError):
            # A corrupt cache is not worth an exception: start clean.
            raw = {"version": 1, "hosts": {}}
        self._data = raw
        return self._data

    def _flush(self) -> None:
        if not self.path:
            return
        data = self._load()
        directory = os.path.dirname(os.path.abspath(self.path))
        try:
            os.makedirs(directory, exist_ok=True)
            handle, tmp = tempfile.mkstemp(dir=directory, prefix=".sessions-", suffix=".json")
            with os.fdopen(handle, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            # Never break a run because the cache could not be written.
            pass

    # -- api ------------------------------------------------------------
    def load(self, url: str) -> list[dict[str, Any]]:
        host = _host(url)
        if not host:
            return []
        entry = (self._load()["hosts"] or {}).get(host)
        if not isinstance(entry, dict):
            return []
        saved_at = float(entry.get("saved_at") or 0)
        if self.max_age_seconds is not None and time.time() - saved_at > self.max_age_seconds:
            return []
        now = time.time()
        cookies: list[dict[str, Any]] = []
        for cookie in entry.get("cookies") or []:
            if not isinstance(cookie, dict) or not cookie.get("name"):
                continue
            expires = cookie.get("expires")
            if isinstance(expires, (int, float)) and 0 < expires < now:
                continue
            cookies.append(cookie)
        return cookies

    def save(self, url: str, cookies: list[dict[str, Any]]) -> None:
        host = _host(url)
        if not host:
            return
        keep = []
        for cookie in cookies:
            if not isinstance(cookie, dict):
                continue
            name = str(cookie.get("name") or "")
            if not name or not _relevant(name):
                continue
            keep.append(
                {
                    "name": name,
                    "value": cookie.get("value", ""),
                    "domain": cookie.get("domain") or host,
                    "path": cookie.get("path") or "/",
                    "expires": cookie.get("expires", -1),
                    "secure": bool(cookie.get("secure", True)),
                    "httpOnly": bool(cookie.get("httpOnly", False)),
                }
            )
        if not keep:
            return
        data = self._load()
        data["hosts"][host] = {"saved_at": time.time(), "cookies": keep}
        self._flush()

    def clear(self, url: str) -> None:
        host = _host(url)
        data = self._load()
        if host and host in data["hosts"]:
            del data["hosts"][host]
            self._flush()

    def hosts(self) -> list[str]:
        return sorted((self._load()["hosts"] or {}).keys())
