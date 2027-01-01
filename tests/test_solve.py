"""The pipeline: bounded attempts, no guessing, fail fast."""

from __future__ import annotations

import asyncio

import pytest

from conftest import FakeAdapter, probe
from unflare.errors import StepTimeout
from unflare.solve import Unflare
from unflare.verdict import Verdict


def make(adapter, **cfg):
    cfg.setdefault("poll_ms", 10)
    cfg.setdefault("click_wait_s", 0.15)
    cfg.setdefault("widget_wait_s", 0.05)
    cfg.setdefault("solve_deadline_s", 5)
    return Unflare(backend="fake", logger=None, **cfg)


def test_clear_page_costs_nothing(monkeypatch):
    adapter = FakeAdapter(probe())
    client = make(adapter)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is True
    assert outcome.route == "no-challenge"
    assert adapter.clicks == []
    assert adapter.probes == 1


def test_blocked_page_fails_fast_without_clicking():
    adapter = FakeAdapter(probe(title="Access denied", error_code=1020, text_head="Error 1020 access denied"))
    client = make(adapter)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is False
    assert outcome.route == "fail-fast"
    assert "blocked" in outcome.reason
    assert adapter.clicks == []
    assert outcome.attempts == 0


def test_widget_challenge_solves_on_first_click(widget):
    def click(adapter):
        adapter.state["turnstile_token_length"] = 40

    adapter = FakeAdapter(
        probe(title="Demo", text_length=20, turnstile_widgets=1, text_head="Cloudflare Turnstile"),
        widget=widget,
        on_click=click,
    )
    client = make(adapter)
    outcome = asyncio.run(client.solve_widget(adapter))
    assert outcome.solved is True
    assert outcome.attempts == 1
    assert adapter.clicks and adapter.clicks[0] == (widget.x + 30, widget.y + widget.height / 2)


def test_interstitial_needs_a_clearance_cookie_and_a_verified_reload(widget):
    def click(adapter):
        adapter.cookies_list.append({"name": "cf_clearance", "value": "secret-value", "domain": ".example.com"})

    def reload(adapter):
        adapter.state.update(
            dict(title="Real page", text_length=2400, challenge_script=False, text_head="the actual content")
        )

    adapter = FakeAdapter(
        probe(title="Just a moment...", text_length=0, challenge_script=True),
        widget=widget,
        on_click=click,
        on_reload=reload,
    )
    client = make(adapter)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is True
    assert outcome.verified is True
    assert adapter.reloads == 1


def test_clearance_without_a_readable_page_is_not_success(widget):
    """A cookie is not proof: if the page is still a challenge, say so."""

    def click(adapter):
        adapter.cookies_list.append({"name": "cf_clearance", "value": "v", "domain": ".example.com"})

    adapter = FakeAdapter(
        probe(title="Just a moment...", text_length=0, challenge_script=True),
        widget=widget,
        on_click=click,
    )
    client = make(adapter, max_attempts=1)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is False
    assert outcome.reason == "cleared-but-page-still-not-readable"


def test_attempts_are_bounded(widget):
    adapter = FakeAdapter(
        probe(title="Just a moment...", text_length=0, challenge_script=True), widget=widget
    )
    client = make(adapter, max_attempts=3)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is False
    assert outcome.attempts == 3
    assert len(adapter.clicks) == 3


def test_no_widget_does_not_loop_forever():
    adapter = FakeAdapter(probe(title="Just a moment...", text_length=0, challenge_script=True))
    client = make(adapter, max_attempts=2)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is False
    assert outcome.reason == "no-turnstile-widget-found"


def test_backend_error_surfaces_as_an_unflare_error():
    from unflare.errors import BackendError

    adapter = FakeAdapter(probe(), fail_probe=BackendError("page crashed"))
    client = make(adapter)
    with pytest.raises(BackendError):
        asyncio.run(client.pass_challenge(adapter))


def test_unknown_page_is_reported_not_guessed():
    adapter = FakeAdapter(probe(title="", text_length=0))
    client = make(adapter)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is False
    assert outcome.detection.verdict is Verdict.UNKNOWN


def test_open_restores_and_saves_the_session(widget):
    from unflare.session import SessionStore

    store = SessionStore(path=None)
    store._data = {
        "version": 1,
        "hosts": {
            "example.com": {
                "saved_at": __import__("time").time(),
                "cookies": [{"name": "cf_clearance", "value": "abc", "domain": "example.com", "path": "/"}],
            }
        },
    }

    def reload(adapter):
        pass

    adapter = FakeAdapter(
        probe(title="Just a moment...", text_length=0, challenge_script=True),
        widget=widget,
        cookies=[{"name": "cf_clearance", "value": "abc", "domain": "example.com"}],
        on_reload=reload,
    )
    client = make(adapter, verify=False)
    client.session = store
    asyncio.run(client.open(adapter, "https://example.com/"))
    assert adapter.added_cookies and adapter.added_cookies[0]["name"] == "cf_clearance"


def test_clean_url_drops_the_challenge_token():
    from unflare.solve import clean_url

    assert clean_url("https://x.com/a?__cf_chl_rt_tk=abc123&b=2") == "https://x.com/a?b=2"
    assert clean_url("https://x.com/a?__cf_chl_rt_tk=abc123") == "https://x.com/a"
    assert clean_url("https://x.com/a?b=2") == "https://x.com/a?b=2"


def test_idle_widget_is_clear_until_you_ask_for_it(widget):
    """A widget on a healthy page is a form guard: no click unless asked."""
    adapter = FakeAdapter(probe(title="Article", text_length=20, turnstile_widgets=1), widget=widget)
    client = make(adapter)
    assert asyncio.run(client.pass_challenge(adapter)).solved is True
    assert adapter.clicks == []


def test_solve_widget_clicks_and_waits_for_the_token(widget):
    def click(adapter):
        adapter.state["turnstile_token_length"] = 32

    adapter = FakeAdapter(probe(title="Demo", text_length=20, turnstile_widgets=1), widget=widget, on_click=click)
    client = make(adapter)
    outcome = asyncio.run(client.solve_widget(adapter))
    assert outcome.solved is True
    assert adapter.clicks


def test_a_page_that_navigates_mid_probe_is_retried():
    """Cloudflare redirects itself after clearance; that is not an error."""
    from unflare.errors import BackendError

    calls = {"n": 0}

    class Navigating(FakeAdapter):
        async def probe(self, timeout_ms: int = 10_000) -> dict:
            calls["n"] += 1
            if calls["n"] < 3:
                raise BackendError(
                    "page.evaluate failed: Page.evaluate: Execution context was destroyed, "
                    "most likely because of a navigation"
                )
            return dict(self.state)

    adapter = Navigating(probe())
    client = make(adapter)
    outcome = asyncio.run(client.pass_challenge(adapter))
    assert outcome.solved is True
    assert calls["n"] >= 3


def test_unknown_page_gets_a_bounded_second_look(widget):
    """A widget that renders late must still be found."""
    adapter = FakeAdapter(probe(title="", text_length=0))

    async def probe_later(self=None):
        adapter.state.update({"title": "Demo", "turnstile_widgets": 1, "text_length": 30})
        return dict(adapter.state)

    original = adapter.probe
    state = {"n": 0}

    async def probe_then_render(timeout_ms: int = 10_000):
        state["n"] += 1
        if state["n"] == 1:
            return await original()
        return await probe_later()

    adapter.probe = probe_then_render
    client = make(adapter, settle_ms=300)
    outcome = asyncio.run(client.solve_widget(adapter))
    assert outcome.detection.verdict is not None
    assert state["n"] > 1
