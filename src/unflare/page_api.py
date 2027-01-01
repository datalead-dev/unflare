"""One small interface over the two supported backends.

Everything above this module talks to a :class:`PageAdapter`, never to
Patchright or Pydoll directly. That is what keeps the detection and solve logic
identical on both, and what lets the tests drive the whole pipeline with a fake
page and no browser at all.

* Patchright (a stealth-patched Playwright) is the default. It keeps Playwright's
  ergonomics, and its patched driver is what gets past fingerprint checks that
  plain Playwright trips.
* Pydoll speaks CDP directly with no Playwright driver process in between. It is
  the lighter of the two, and it is the one to use when you already drive CDP
  yourself or when you cannot run a Node driver at all.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .errors import BackendError, BackendUnavailable, NavigationError, StepTimeout
from .signals import PROBE_JS


class PageAdapter:
    """The operations unflare needs from a browser page."""

    backend = "abstract"

    async def evaluate(self, script: str, timeout_ms: int = 10_000) -> Any:  # pragma: no cover
        raise NotImplementedError

    async def probe(self, timeout_ms: int = 10_000) -> dict[str, Any]:
        raw = await self.evaluate(PROBE_JS, timeout_ms=timeout_ms)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise BackendError(f"probe returned unparseable JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise BackendError(f"probe returned {type(raw).__name__}, expected an object")
        return raw

    async def title(self, timeout_ms: int = 5_000) -> str:  # pragma: no cover
        raise NotImplementedError

    async def goto(self, url: str, timeout_ms: int = 30_000) -> tuple[int | None, str]:  # pragma: no cover
        raise NotImplementedError

    async def reload(self, timeout_ms: int = 30_000) -> None:  # pragma: no cover
        raise NotImplementedError

    async def cookies(self) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    async def add_cookies(self, cookies: list[dict[str, Any]]) -> None:  # pragma: no cover
        raise NotImplementedError

    async def click(self, x: float, y: float) -> None:  # pragma: no cover
        raise NotImplementedError

    async def cdp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    async def aclose(self) -> None:
        return None

    def cookie_names(self) -> set[str]:  # pragma: no cover - overridden
        return set()


def _cookies_of(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        raw = raw.get("cookies") or []
    out: list[dict[str, Any]] = []
    for cookie in raw or []:
        if isinstance(cookie, dict):
            out.append(cookie)
        else:
            out.append(
                {
                    "name": getattr(cookie, "name", ""),
                    "value": getattr(cookie, "value", ""),
                    "domain": getattr(cookie, "domain", ""),
                    "path": getattr(cookie, "path", "/"),
                }
            )
    return out


class PatchrightAdapter(PageAdapter):
    """Wraps a ``patchright.async_api.Page``."""

    backend = "patchright"

    def __init__(self, page: Any) -> None:
        if page is None:
            raise BackendError("PatchrightAdapter needs a page; got None")
        self.page = page
        self._cdp: Any = None

    async def _session(self) -> Any:
        if self._cdp is None:
            try:
                self._cdp = await self.page.context.new_cdp_session(self.page)
            except Exception as exc:  # noqa: BLE001 - backend error surface
                raise BackendError(
                    "could not open a CDP session on this page. The browser must be "
                    "Chromium-based and started by Patchright or Playwright."
                ) from exc
        return self._cdp

    async def evaluate(self, script: str, timeout_ms: int = 10_000) -> Any:
        try:
            return await asyncio.wait_for(self.page.evaluate(script), timeout_ms / 1000)
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"page.evaluate exceeded {timeout_ms} ms") from exc
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"page.evaluate failed: {exc}") from exc

    async def title(self, timeout_ms: int = 5_000) -> str:
        try:
            return await asyncio.wait_for(self.page.title(), timeout_ms / 1000) or ""
        except asyncio.TimeoutError:
            return ""
        except Exception:  # noqa: BLE001 - a title is never worth failing a run over
            return ""

    async def goto(self, url: str, timeout_ms: int = 30_000) -> tuple[int | None, str]:
        try:
            response = await self.page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"navigation to {url} exceeded {timeout_ms} ms") from exc
        except Exception as exc:  # noqa: BLE001
            raise NavigationError(f"could not load {url}: {exc}") from exc
        status = getattr(response, "status", None) if response is not None else None
        return status, getattr(self.page, "url", url)

    async def reload(self, timeout_ms: int = 30_000) -> None:
        try:
            await self.page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"reload exceeded {timeout_ms} ms") from exc
        except Exception as exc:  # noqa: BLE001
            raise NavigationError(f"reload failed: {exc}") from exc

    async def cookies(self) -> list[dict[str, Any]]:
        try:
            return _cookies_of(await self.page.context.cookies())
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"could not read cookies: {exc}") from exc

    async def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        if not cookies:
            return
        try:
            await self.page.context.add_cookies(cookies)
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"could not set cookies: {exc}") from exc

    async def click(self, x: float, y: float) -> None:
        try:
            # A short human-shaped move first: a click with no approach at all is
            # one of the cheapest bot signals to look for.
            await self.page.mouse.move(max(x - 60, 0), max(y - 24, 0))
            await asyncio.sleep(0.05)
            await self.page.mouse.move(x - 6, y - 2, steps=4)
            await asyncio.sleep(0.03)
            await self.page.mouse.click(x, y)
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"mouse click at ({x:.0f},{y:.0f}) failed: {exc}") from exc

    async def cdp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        session = await self._session()
        try:
            result = await session.send(method, params or {})
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"CDP {method} failed: {exc}") from exc
        return result if isinstance(result, dict) else {}

    async def aclose(self) -> None:
        if self._cdp is not None:
            try:
                await self._cdp.detach()
            except Exception:  # noqa: BLE001
                pass
            self._cdp = None


class PydollAdapter(PageAdapter):
    """Wraps a Pydoll ``Tab`` (``pydoll.browser.chromium.Chrome`` → ``tab``)."""

    backend = "pydoll"

    def __init__(self, tab: Any) -> None:
        if tab is None:
            raise BackendError("PydollAdapter needs a tab; got None")
        self.tab = tab
        self._cookies: list[dict[str, Any]] | None = None

    # -- plumbing -------------------------------------------------------
    @staticmethod
    def _unwrap(response: Any) -> Any:
        """Flatten the nested shapes Pydoll returns for script results."""
        if not isinstance(response, dict):
            return response
        if "result" in response and isinstance(response["result"], dict):
            inner = response["result"]
            if "value" in inner:
                return inner["value"]
            if "result" in inner and isinstance(inner["result"], dict):
                return inner["result"].get("value", inner["result"])
            return inner
        if "value" in response:
            return response["value"]
        return response

    def _command(self) -> Any:
        for owner in (self.tab, getattr(self.tab, "_connection", None)):
            if owner is None:
                continue
            for name in ("execute_command", "_execute_command"):
                fn = getattr(owner, name, None)
                if fn is not None:
                    return fn
        raise BackendError(
            "this Pydoll tab exposes no CDP command method (looked for "
            "execute_command / _execute_command on the tab and its connection)"
        )

    async def evaluate(self, script: str, timeout_ms: int = 10_000) -> Any:
        stripped = script.strip()
        body = stripped if stripped.startswith("return") else "return " + stripped
        executor = getattr(self.tab, "execute_script", None) or getattr(self.tab, "evaluate_script", None)
        try:
            if executor is not None:
                result = await asyncio.wait_for(executor(body), timeout_ms / 1000)
            else:
                result = await asyncio.wait_for(
                    self._command()(
                        {
                            "method": "Runtime.evaluate",
                            "params": {
                                "expression": f"(function(){{ {body} }})()",
                                "returnByValue": True,
                                "awaitPromise": True,
                            },
                        }
                    ),
                    timeout_ms / 1000,
                )
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"script exceeded {timeout_ms} ms") from exc
        except BackendError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"script execution failed: {exc}") from exc
        return self._unwrap(result)

    async def title(self, timeout_ms: int = 5_000) -> str:
        try:
            value = await self.evaluate("document.title", timeout_ms=timeout_ms)
        except (BackendError, StepTimeout):
            return ""
        return value if isinstance(value, str) else ""

    async def goto(self, url: str, timeout_ms: int = 30_000) -> tuple[int | None, str]:
        try:
            await asyncio.wait_for(self.tab.go_to(url), timeout_ms / 1000)
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"navigation to {url} exceeded {timeout_ms} ms") from exc
        except Exception as exc:  # noqa: BLE001
            raise NavigationError(f"could not load {url}: {exc}") from exc
        return None, url

    async def reload(self, timeout_ms: int = 30_000) -> None:
        try:
            await asyncio.wait_for(self.tab.refresh(), timeout_ms / 1000)
        except asyncio.TimeoutError as exc:
            raise StepTimeout(f"reload exceeded {timeout_ms} ms") from exc
        except Exception as exc:  # noqa: BLE001
            raise NavigationError(f"reload failed: {exc}") from exc

    async def cookies(self) -> list[dict[str, Any]]:
        try:
            result = await self.cdp("Network.getAllCookies", {})
        except BackendError:
            return self._cookies or []
        cookies = _cookies_of(result)
        if cookies:
            self._cookies = cookies
        return cookies or (self._cookies or [])

    async def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        for cookie in cookies:
            params = {
                "name": cookie.get("name", ""),
                "value": cookie.get("value", ""),
                "domain": cookie.get("domain", ""),
                "path": cookie.get("path", "/"),
                "secure": bool(cookie.get("secure", True)),
                "httpOnly": bool(cookie.get("httpOnly", False)),
            }
            if cookie.get("expires"):
                params["expires"] = cookie["expires"]
            try:
                await self.cdp("Network.setCookie", params)
            except BackendError:
                # One rejected cookie must not sink the session restore.
                continue

    async def click(self, x: float, y: float) -> None:
        base = {"x": float(int(x)), "y": float(int(y))}
        try:
            await self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": base["x"] - 60, "y": base["y"] - 24})
            await asyncio.sleep(0.05)
            await self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", **base})
            await asyncio.sleep(0.03)
            await self.cdp("Input.dispatchMouseEvent", {"type": "mousePressed", **base, "button": "left", "clickCount": 1})
            await asyncio.sleep(0.04)
            await self.cdp("Input.dispatchMouseEvent", {"type": "mouseReleased", **base, "button": "left", "clickCount": 1})
        except BackendError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"mouse click at ({x:.0f},{y:.0f}) failed: {exc}") from exc

    async def cdp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        command = {"method": method, "params": params or {}}
        try:
            result = await self._command()(command)
        except BackendError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"CDP {method} failed: {exc}") from exc
        return result if isinstance(result, dict) else {}


def as_adapter(page: Any, backend: str | None = None) -> PageAdapter:
    """Wrap a page or tab in the right adapter.

    ``backend`` may be omitted when the object is recognisable: a Patchright or
    Playwright page has ``goto`` and ``mouse``; a Pydoll tab has ``go_to``.
    """
    if isinstance(page, PageAdapter):
        return page
    if backend is None:
        backend = "pydoll" if hasattr(page, "go_to") and not hasattr(page, "mouse") else "patchright"
    backend = str(backend).lower()
    if backend in ("patchright", "playwright"):
        return PatchrightAdapter(page)
    if backend == "pydoll":
        return PydollAdapter(page)
    raise BackendError(f"unknown backend {backend!r}; use 'patchright' or 'pydoll'")


def require_patchright() -> Any:
    try:
        import patchright.async_api as api  # noqa: F401
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise BackendUnavailable(
            "the patchright backend is not installed. Install it with: "
            "pip install \"unflare[patchright]\""
        ) from exc
    return api
