"""Structured logging with redaction.

One line per event. Two formats:

``human``  readable in a terminal, still parseable because every field is
           ``key=value`` and multi-word values are quoted::

   2027-01-01T10:50:12.301+02:00 INFO  attempt target="https://nopecha.com/demo/cloudflare"
       backend=patchright attempt=1 verdict=challenge mode=interstitial
       signals=title.challenge,dom.challenge_script route=turnstile-click
       step.detect=41ms step.locate=63ms step.click=48ms step.wait=1080ms
       outcome=solved total_ms=1232

``json``   one JSON object per line, for a log shipper.

Redaction runs on every value before it is written. Passwords, tokens,
authorization headers, cookie values and credentials embedded in a proxy or
target URL never reach the output. Register anything else that must be scrubbed
with ``configure(secrets=[...])``.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Iterable, TextIO

LEVELS: dict[str, int] = {
    "quiet": 100,
    "error": 40,
    "warning": 30,
    "warn": 30,
    "info": 20,
    "debug": 10,
}

# Field names whose value is never printed, whatever it holds.
_SECRET_FIELDS = {
    "password",
    "passwd",
    "pass",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "auth",
    "cookie",
    "cookies",
    "set-cookie",
    "proxy_password",
    "proxy_pass",
    "credentials",
    "session_token",
    "access_token",
}

_URL_USERINFO = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<user>[^/@\s:]+):(?P<pw>[^/@\s]+)@")
_QUERY_SECRET = re.compile(
    r"(?P<key>[?&](?:token|key|api_key|apikey|password|passwd|secret|sig|signature)=)(?P<val>[^&\s]+)",
    re.IGNORECASE,
)
_KV_SECRET = re.compile(
    r"(?P<key>\b(?:password|passwd|secret|token|api_key|apikey|authorization)\s*[=:]\s*)(?P<val>[^\s,;\"']+)",
    re.IGNORECASE,
)

MASK = "***"


class Redactor:
    """Removes credentials from anything about to be logged."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # Longest first so a secret that contains another is masked whole.
        self._secrets = sorted({s for s in secrets if s and len(s) >= 3}, key=len, reverse=True)

    def add(self, secret: str | None) -> None:
        if secret and len(secret) >= 3 and secret not in self._secrets:
            self._secrets.append(secret)
            self._secrets.sort(key=len, reverse=True)

    def scrub(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, MASK)
        text = _URL_USERINFO.sub(lambda m: f"{m.group('scheme')}{m.group('user')}:{MASK}@", text)
        text = _QUERY_SECRET.sub(lambda m: f"{m.group('key')}{MASK}", text)
        text = _KV_SECRET.sub(lambda m: f"{m.group('key')}{MASK}", text)
        return text

    def cookie_names(self, cookies: Iterable[Any]) -> str:
        """Cookie values are never logged; only their names are."""
        names: list[str] = []
        for cookie in cookies:
            if isinstance(cookie, dict):
                name = cookie.get("name")
            else:
                name = getattr(cookie, "name", None)
            if name:
                names.append(str(name))
        return ",".join(sorted(set(names)))


def _format_value(key: str, value: Any, redactor: Redactor) -> str:
    if key.lower() in _SECRET_FIELDS or key.lower().endswith("_password"):
        return MASK
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple, set)):
        return ",".join(_format_value(key, v, redactor) for v in value) or "none"
    text = redactor.scrub(str(value))
    if not text:
        return '""'
    if any(ch in text for ch in ' "=\n\t'):
        return json.dumps(text, ensure_ascii=False)
    return text


class Logger:
    """Writes unflare's one-line records."""

    def __init__(
        self,
        level: str | int = "info",
        fmt: str = "human",
        stream: TextIO | None = None,
        path: str | None = None,
        redactor: Redactor | None = None,
        base: dict[str, Any] | None = None,
    ) -> None:
        self.level = self._parse_level(level)
        self.fmt = "json" if str(fmt).lower() == "json" else "human"
        self.redactor = redactor or Redactor()
        self.base = dict(base or {})
        self.stream = stream
        self._path = path
        self._file: TextIO | None = None
        if path:
            directory = os.path.dirname(os.path.abspath(path))
            if directory:
                os.makedirs(directory, exist_ok=True)

    @staticmethod
    def _parse_level(level: str | int) -> int:
        if isinstance(level, int):
            return level
        key = str(level).strip().lower()
        if key not in LEVELS:
            raise ValueError(
                f"unknown log level {level!r}; use one of {', '.join(sorted(LEVELS))}"
            )
        return LEVELS[key]

    def bind(self, **fields: Any) -> "Logger":
        """A copy of this logger carrying extra fields on every line."""
        child = Logger.__new__(Logger)
        child.level = self.level
        child.fmt = self.fmt
        child.redactor = self.redactor
        child.base = {**self.base, **fields}
        child.stream = self.stream
        child._path = self._path
        child._file = self._file
        return child

    def enabled(self, level: str) -> bool:
        return LEVELS.get(level.lower(), 20) >= self.level

    def _sink(self) -> TextIO:
        if self._path:
            if self._file is None or self._file.closed:
                self._file = open(self._path, "a", encoding="utf-8")
            return self._file
        return self.stream or sys.stderr

    def _emit(self, level: str, event: str, fields: dict[str, Any]) -> None:
        if not self.enabled(level):
            return
        now = datetime.now().astimezone()
        merged = {**self.base, **fields}
        if self.fmt == "json":
            record: dict[str, Any] = {
                "ts": now.isoformat(timespec="milliseconds"),
                "level": level,
                "event": event,
            }
            for key, value in merged.items():
                if key.lower() in _SECRET_FIELDS:
                    record[key] = MASK
                elif isinstance(value, (str, int, float, bool)) or value is None:
                    record[key] = self.redactor.scrub(value) if isinstance(value, str) else value
                else:
                    record[key] = self.redactor.scrub(str(value))
            line = json.dumps(record, ensure_ascii=False)
        else:
            parts = [now.isoformat(timespec="milliseconds"), f"{level.upper():<5}", event]
            for key, value in merged.items():
                parts.append(f"{key}={_format_value(key, value, self.redactor)}")
            line = " ".join(parts)
        try:
            sink = self._sink()
            sink.write(line + "\n")
            sink.flush()
        except (OSError, ValueError):
            # Logging must never break the caller's run.
            pass

    # -- public helpers -------------------------------------------------
    def debug(self, event: str, **fields: Any) -> None:
        self._emit("debug", event, fields)

    def info(self, event: str, **fields: Any) -> None:
        self._emit("info", event, fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._emit("warning", event, fields)

    def error(self, event: str, **fields: Any) -> None:
        self._emit("error", event, fields)

    def attempt(self, **fields: Any) -> None:
        """One line per solve attempt. This is the record the README promises."""
        self._emit("info", "attempt", fields)

    def close(self) -> None:
        if self._file and not self._file.closed:
            self._file.close()


_DEFAULT = Logger()


def configure(
    level: str | int = "info",
    fmt: str = "human",
    path: str | None = None,
    stream: TextIO | None = None,
    secrets: Iterable[str] = (),
) -> Logger:
    """Set the module-wide logger used when a caller does not pass its own."""
    global _DEFAULT
    redactor = Redactor(secrets)
    _DEFAULT = Logger(level=level, fmt=fmt, path=path, stream=stream, redactor=redactor)
    return _DEFAULT


def get_logger() -> Logger:
    return _DEFAULT


def now_ms() -> int:
    return int(time.monotonic() * 1000)
