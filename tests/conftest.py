"""A fake page, so the whole pipeline can be tested without a browser."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from unflare.locate import JS_LOCATE, Widget  # noqa: E402
from unflare.page_api import PageAdapter  # noqa: E402


class FakeAdapter(PageAdapter):
    backend = "fake"

    def __init__(
        self,
        probe: dict,
        *,
        widget: Widget | None = None,
        cookies: list[dict] | None = None,
        on_click=None,
        on_reload=None,
        dom: dict | None = None,
        fail_probe: Exception | None = None,
    ) -> None:
        self.state = dict(probe)
        self.widget = widget
        self.cookies_list = list(cookies or [])
        self.on_click = on_click
        self.on_reload = on_reload
        self.dom = dom
        self.fail_probe = fail_probe
        self.clicks: list[tuple[float, float]] = []
        self.reloads = 0
        self.probes = 0
        self.added_cookies: list[dict] = []
        self.gotos: list[str] = []

    async def probe(self, timeout_ms: int = 10_000) -> dict:
        self.probes += 1
        if self.fail_probe is not None:
            raise self.fail_probe
        return dict(self.state)

    async def evaluate(self, script: str, timeout_ms: int = 10_000):
        if script is JS_LOCATE:
            if self.widget is None:
                return None
            return {"x": self.widget.x, "y": self.widget.y, "w": self.widget.width, "h": self.widget.height, "src": "fake"}
        return self.state.get("title", "")

    async def title(self, timeout_ms: int = 5_000) -> str:
        return str(self.state.get("title", ""))

    async def goto(self, url: str, timeout_ms: int = 30_000):
        self.gotos.append(url)
        return 200, url

    async def reload(self, timeout_ms: int = 30_000) -> None:
        self.reloads += 1
        if self.on_reload:
            self.on_reload(self)

    async def cookies(self) -> list[dict]:
        return list(self.cookies_list)

    async def add_cookies(self, cookies: list[dict]) -> None:
        self.added_cookies.extend(cookies)

    async def click(self, x: float, y: float) -> None:
        self.clicks.append((x, y))
        if self.on_click:
            self.on_click(self)

    async def cdp(self, method: str, params: dict | None = None) -> dict:
        if method == "DOM.getDocument" and self.dom is not None:
            return self.dom
        if method == "DOM.getBoxModel":
            return {"model": {"content": [10, 20, 310, 20, 310, 85, 10, 85]}}
        return {}


def probe(**overrides) -> dict:
    base = {
        "ready": "complete",
        "title": "Example Domain",
        "text_length": 917,
        "text_head": "This domain is for use in illustrative examples in documents.",
        "challenge_form": False,
        "challenge_script": False,
        "turnstile_widgets": 0,
        "turnstile_token_length": 0,
        "error_code": None,
        "url": "https://example.com/",
    }
    base.update(overrides)
    return base


@pytest.fixture
def widget() -> Widget:
    return Widget(x=100, y=200, width=300, height=65, route="js-iframe")
