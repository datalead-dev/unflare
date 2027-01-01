"""Convenience: give unflare a URL and let it own the browser.

Most people dropping this into a scraper already have a page, and should use
:class:`unflare.Unflare` directly. ``open_url`` is for the other case: a script,
a cron job, a CLI call that just wants the page.

The browser is always closed, including when anything raises.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

from .errors import BackendError, BackendUnavailable, NavigationError, StepTimeout
from .log import Logger, get_logger
from .page_api import PydollAdapter, PatchrightAdapter, require_patchright
from .preflight import Preflight, preflight as run_preflight
from .session import SessionStore
from .solve import Unflare
from .verdict import Verdict


@dataclass
class PageResult:
    url: str
    final_url: str = ""
    status: int | None = None
    title: str = ""
    verdict: Verdict = Verdict.UNKNOWN
    solved: bool = False
    seconds: float = 0.0
    attempts: int = 0
    route: str = ""
    reason: str = ""
    rendered: bool = True
    html: str = ""
    preflight: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "final_url": self.final_url,
            "status": self.status,
            "title": self.title,
            "verdict": self.verdict.value,
            "solved": self.solved,
            "seconds": round(self.seconds, 3),
            "attempts": self.attempts,
            "route": self.route,
            "reason": self.reason,
            "rendered": self.rendered,
            "html_length": len(self.html),
            "preflight": self.preflight,
        }


async def _launch_patchright(*, headless: bool, proxy: str | None, logger: Logger) -> tuple[Any, Any, Any]:
    api = require_patchright()
    playwright = await api.async_playwright().start()
    launch: dict[str, Any] = {"headless": headless}
    if proxy:
        launch["proxy"] = {"server": proxy}
    try:
        browser = await playwright.chromium.launch(**launch)
    except Exception as exc:  # noqa: BLE001
        await playwright.stop()
        raise BackendError(
            "could not launch Chromium through Patchright. Install a browser with "
            "`patchright install chromium`, or run `unflare probe --headful` on a "
            f"machine with a display. Original error: {exc}"
        ) from exc
    context = await browser.new_context()
    page = await context.new_page()
    return playwright, browser, page


async def _launch_pydoll(*, headless: bool, proxy: str | None) -> tuple[Any, Any]:
    try:
        from pydoll.browser.chromium import Chrome
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise BackendUnavailable(
            "the pydoll backend is not installed. Install it with: pip install \"unflare[pydoll]\""
        ) from exc
    try:
        from pydoll.browser.options import ChromiumOptions

        options = ChromiumOptions()
        if hasattr(options, "headless"):
            options.headless = headless
        if proxy:
            options.add_argument(f"--proxy-server={proxy}")
    except Exception:  # noqa: BLE001 - older Pydoll has no options module
        options = None
    try:
        browser = Chrome(options=options) if options is not None else Chrome()
        tab = await browser.start()
    except Exception as exc:  # noqa: BLE001
        raise BackendError(f"could not launch Chromium through Pydoll: {exc}") from exc
    return browser, tab


async def open_url(
    url: str,
    *,
    backend: str = "patchright",
    headless: bool = True,
    proxy: str | None = None,
    timeout_s: float = 45.0,
    session: bool | SessionStore | None = None,
    preflight: bool = True,
    http_only: bool = False,
    html: bool = True,
    logger: Logger | None = None,
    **config: Any,
) -> PageResult:
    """Open ``url`` in a browser unflare manages, and report what happened.

    ``http_only=True`` lets a plain 200 answer be returned from the HTTP
    preflight without launching a browser at all. That is only safe when the
    caller does not need JavaScript to run; it is off by default.
    """
    log = logger or get_logger()
    started = asyncio.get_event_loop().time()
    result = PageResult(url=url)
    secret_list = [proxy] if proxy and "://" in proxy else []
    client = Unflare(backend=backend, logger=log, secrets=secret_list, **config)
    if isinstance(session, SessionStore):
        client.session = session
    elif session is True:
        client.session = SessionStore()

    pre: Preflight | None = None
    if preflight:
        pre = await asyncio.to_thread(run_preflight, url, min(timeout_s, 15.0), proxy)
        result.preflight = pre.to_dict()
        if pre.hint == "blocked" and pre.status in (403, 429, 503):
            # No browser: the answer will not change by rendering it.
            result.status = pre.status
            result.verdict = Verdict.BLOCKED
            result.reason = "http-response-is-a-hard-block"
            result.route = "http-preflight"
            result.solved = False
            result.seconds = asyncio.get_event_loop().time() - started
            log.attempt(
                target=url, backend="none", attempt=0, verdict="blocked",
                signals=["http.preflight"], route="http-preflight", outcome="not-solved",
                reason=result.reason, total_ms=int(result.seconds * 1000),
            )
            return result
        if http_only and pre.hint == "plain":
            result.status = pre.status
            result.html = pre.body
            result.verdict = Verdict.CLEAR
            result.solved = True
            result.rendered = False
            result.route = "http-preflight"
            result.reason = "plain-200-without-javascript"
            result.seconds = asyncio.get_event_loop().time() - started
            return result

    launch_started = asyncio.get_event_loop().time()
    playwright = browser_handle = page = None
    try:
        if backend == "pydoll":
            browser_handle, tab = await _launch_pydoll(headless=headless, proxy=proxy)
            adapter = PydollAdapter(tab)
            page = adapter
        else:
            playwright, browser_handle, raw_page = await _launch_patchright(
                headless=headless, proxy=proxy, logger=log
            )
            page = PatchrightAdapter(raw_page)
        log.debug("launch", target=url, backend=backend, launch_ms=int((asyncio.get_event_loop().time() - launch_started) * 1000))

        outcome = await asyncio.wait_for(client.open(page, url), timeout_s)
        result.final_url = client._url or url
        result.status = client._status
        result.verdict = outcome.detection.verdict
        result.solved = outcome.solved
        result.attempts = outcome.attempts
        result.route = outcome.route
        result.reason = outcome.reason
        if html:
            try:
                if isinstance(page, PatchrightAdapter):
                    result.html = await asyncio.wait_for(raw_page.content(), 10)
                else:
                    result.html = str(await page.evaluate("document.documentElement.outerHTML", 10_000) or "")
            except (StepTimeout, BackendError, asyncio.TimeoutError):
                result.html = ""
        result.title = outcome.final.title if outcome.final else outcome.detection.title
    except asyncio.TimeoutError as exc:
        raise StepTimeout(f"opening {url} exceeded {timeout_s:.0f} s") from exc
    finally:
        result.seconds = asyncio.get_event_loop().time() - started
        if backend == "pydoll" and browser_handle is not None:
            try:
                await asyncio.wait_for(browser_handle.close(), 10)
            except Exception:  # noqa: BLE001
                pass
        elif playwright is not None:
            try:
                if browser_handle is not None:
                    await asyncio.wait_for(browser_handle.close(), 10)
            except Exception:  # noqa: BLE001
                pass
            try:
                await asyncio.wait_for(playwright.stop(), 10)
            except Exception:  # noqa: BLE001
                pass
    return result
