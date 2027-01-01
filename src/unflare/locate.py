"""Find the Turnstile widget and work out where its checkbox is.

Two routes, cheap first:

``js-iframe``   a deep query through open shadow roots from the main document
``cdp-iframe``  CDP ``DOM.getDocument(pierce=True)`` then ``DOM.getBoxModel``,
                which also reaches closed shadow roots and iframe documents

The click point is the widget box's left inset, where Turnstile draws the
checkbox: ``x + 30``, vertically centred. The old deflare used the same offset;
it is kept because it is the one thing about the widget's geometry that has not
moved.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .page_api import PageAdapter

CHECKBOX_INSET_X = 30

JS_LOCATE = r"""
() => {
  const CF = /challenges\.cloudflare\.com|cdn-cgi\/challenge-platform/;
  function deep(root, out) {
    for (const f of root.querySelectorAll('iframe')) {
      if (CF.test(f.src || '')) out.push(f);
    }
    for (const el of root.querySelectorAll('*')) {
      if (el.shadowRoot) deep(el.shadowRoot, out);
    }
    return out;
  }
  let best = null;
  for (const f of deep(document, [])) {
    const r = f.getBoundingClientRect();
    if (r.width > 4 && r.height > 4 && (!best || r.width * r.height > best.w * best.h)) {
      best = {x: r.x, y: r.y, w: r.width, h: r.height, src: (f.src || '').slice(0, 80)};
    }
  }
  return best;
}
"""


@dataclass
class Widget:
    x: float
    y: float
    width: float
    height: float
    route: str
    src: str = ""

    @property
    def click_point(self) -> tuple[float, float]:
        return (self.x + CHECKBOX_INSET_X, self.y + self.height / 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": round(self.x),
            "y": round(self.y),
            "width": round(self.width),
            "height": round(self.height),
            "route": self.route,
        }


def _attrs(node: dict[str, Any]) -> dict[str, str]:
    raw = node.get("attributes") or []
    return dict(zip(raw[0::2], raw[1::2]))


def _walk(node: dict[str, Any], out: list[dict[str, Any]], limit: int = 20_000) -> list[dict[str, Any]]:
    stack = [node]
    seen = 0
    while stack and seen < limit:
        current = stack.pop()
        seen += 1
        out.append(current)
        stack.extend(current.get("children") or [])
        stack.extend(current.get("shadowRoots") or [])
        content = current.get("contentDocument")
        if content:
            stack.append(content)
    return out


async def _js_locate(adapter: PageAdapter) -> Widget | None:
    try:
        raw = await adapter.evaluate(JS_LOCATE, timeout_ms=5_000)
    except Exception:  # noqa: BLE001 - the CDP route is the fallback
        return None
    if isinstance(raw, dict) and raw.get("w", 0) > 4:
        return Widget(float(raw["x"]), float(raw["y"]), float(raw["w"]), float(raw["h"]), "js-iframe", str(raw.get("src", "")))
    return None


async def _cdp_locate(adapter: PageAdapter) -> Widget | None:
    try:
        document = await adapter.cdp("DOM.getDocument", {"depth": -1, "pierce": True})
    except Exception:  # noqa: BLE001
        return None
    root = document.get("root")
    if not isinstance(root, dict):
        return None
    nodes = _walk(root, [])
    candidates: list[Widget] = []
    for node in nodes:
        if node.get("nodeName") != "IFRAME":
            continue
        src = _attrs(node).get("src", "")
        if "challenges.cloudflare.com" not in src and "cdn-cgi/challenge-platform" not in src:
            continue
        backend_id = node.get("backendNodeId")
        if not backend_id:
            continue
        try:
            box = await adapter.cdp("DOM.getBoxModel", {"backendNodeId": backend_id})
        except Exception:  # noqa: BLE001
            continue
        rect = _rect_from_box(box)
        if rect:
            candidates.append(Widget(*rect, "cdp-iframe", src[:80]))
    if candidates:
        return max(candidates, key=lambda w: w.width * w.height)
    return None


def _rect_from_box(box: dict[str, Any]) -> tuple[float, float, float, float] | None:
    content = (box.get("model") or {}).get("content")
    if not content or len(content) < 6:
        return None
    xs, ys = content[0::2], content[1::2]
    x0, y0 = min(xs), min(ys)
    width, height = max(xs) - x0, max(ys) - y0
    if width <= 4 or height <= 4:
        return None
    return float(x0), float(y0), float(width), float(height)


async def locate_widget(adapter: PageAdapter) -> Widget | None:
    """Return the largest visible Turnstile widget, or None."""
    widget = await _js_locate(adapter)
    if widget is not None:
        return widget
    return await _cdp_locate(adapter)
