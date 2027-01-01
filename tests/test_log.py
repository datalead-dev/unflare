"""Logging is a feature: one line per attempt, parseable, and never a secret."""

from __future__ import annotations

import io
import json

from unflare.log import Logger, Redactor

PROXY = "http://user:hunter2@proxy.example:8080"
COOKIE_VALUE = "cf-clearance-token-value-1234567890"


def test_human_line_is_readable_and_parseable():
    stream = io.StringIO()
    log = Logger(level="info", fmt="human", stream=stream)
    log.attempt(target="https://example.com", attempt=1, verdict="challenge", signals=["title.challenge"], route="turnstile-click", outcome="solved", total_ms=1234)
    line = stream.getvalue().strip()
    assert "attempt" in line
    assert "target=https://example.com" in line
    assert "signals=title.challenge" in line
    assert "outcome=solved" in line
    assert "total_ms=1234" in line


def test_json_line_is_one_object():
    stream = io.StringIO()
    log = Logger(level="info", fmt="json", stream=stream)
    log.attempt(target="https://example.com", attempt=2, verdict="clear", outcome="solved")
    record = json.loads(stream.getvalue().strip())
    assert record["event"] == "attempt"
    assert record["attempt"] == 2
    assert record["target"] == "https://example.com"


def test_proxy_password_never_appears():
    stream = io.StringIO()
    log = Logger(level="debug", fmt="human", stream=stream, redactor=Redactor(["hunter2"]))
    log.attempt(target="https://example.com", proxy=PROXY, note=f"using {PROXY}")
    output = stream.getvalue()
    assert "hunter2" not in output
    assert "***" in output


def test_cookie_values_never_appear():
    stream = io.StringIO()
    log = Logger(level="debug", fmt="json", stream=stream)
    log.attempt(target="https://example.com", cookies=[{"name": "cf_clearance", "value": COOKIE_VALUE}])
    output = stream.getvalue()
    assert COOKIE_VALUE not in output
    assert "***" in output


def test_secret_fields_are_masked_by_name():
    stream = io.StringIO()
    log = Logger(level="info", fmt="human", stream=stream)
    log.attempt(target="https://example.com", password="p", token="t", api_key="k", authorization="Bearer abc")
    output = stream.getvalue()
    for value in ("p", "t", "k", "Bearer abc"):
        assert f"={value}" not in output


def test_level_filtering():
    stream = io.StringIO()
    log = Logger(level="warning", fmt="human", stream=stream)
    log.attempt(target="https://example.com")
    log.debug("detect", target="https://example.com")
    assert stream.getvalue() == ""


def test_redactor_masks_url_userinfo():
    redactor = Redactor()
    cleaned = redactor.scrub("proxy=http://bob:s3cret@10.0.0.1:8080 token=abc123")
    assert "s3cret" not in cleaned
    assert "abc123" not in cleaned


def test_logging_never_raises_on_a_bad_sink():
    class Broken(io.StringIO):
        def write(self, _):
            raise OSError("disk full")

    log = Logger(level="info", stream=Broken())
    log.attempt(target="https://example.com")  # must not raise
