"""The cookie cache: small, tolerant, and only Cloudflare's own cookies."""

from __future__ import annotations

import json
import os
import time

from unflare.session import SessionStore

URL = "https://example.com/page"


def test_save_then_load(tmp_path):
    store = SessionStore(path=str(tmp_path / "s.json"))
    store.save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com", "path": "/"}])
    loaded = SessionStore(path=str(tmp_path / "s.json")).load(URL)
    assert [c["name"] for c in loaded] == ["cf_clearance"]


def test_application_cookies_are_not_stored(tmp_path):
    store = SessionStore(path=str(tmp_path / "s.json"))
    store.save(URL, [
        {"name": "sessionid", "value": "user-login", "domain": "example.com"},
        {"name": "cf_clearance", "value": "v", "domain": "example.com"},
    ])
    names = [c["name"] for c in store.load(URL)]
    assert names == ["cf_clearance"]
    assert "user-login" not in (tmp_path / "s.json").read_text()


def test_expired_cookies_are_dropped(tmp_path):
    store = SessionStore(path=str(tmp_path / "s.json"))
    store.save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com", "expires": time.time() - 10}])
    assert store.load(URL) == []


def test_old_entries_expire(tmp_path):
    store = SessionStore(path=str(tmp_path / "s.json"), max_age_hours=0)
    store.save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com"}])
    time.sleep(0.01)
    assert store.load(URL) == []


def test_corrupt_file_is_survivable(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{not json")
    store = SessionStore(path=str(path))
    assert store.load(URL) == []
    store.save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com"}])
    assert json.loads(path.read_text())["version"] == 1


def test_file_is_owner_only(tmp_path):
    path = tmp_path / "s.json"
    SessionStore(path=str(path)).save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com"}])
    assert oct(os.stat(path).st_mode)[-3:] == "600"


def test_missing_path_does_not_raise(tmp_path):
    store = SessionStore(path=str(tmp_path / "nope" / "deep" / "s.json"))
    store.save(URL, [{"name": "cf_clearance", "value": "v", "domain": "example.com"}])
    assert store.load(URL)
