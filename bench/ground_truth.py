"""Measure the page independently of the library being tested.

The library's own verdict is never used as the truth. For every target the
benchmark asks the page itself: is the content there, or is something still in
the way?
"""

from __future__ import annotations

from typing import Any

CHALLENGE_MARKERS = (
    "just a moment",
    "performing security verification",
    "checking your browser",
    "verify you are human",
    "humans only",
    "enable javascript and cookies",
)

BLOCK_MARKERS = ("access denied", "you have been blocked", "error 1020", "attention required")

STATE_JS = r"""
() => {
  const text = document.body ? document.body.innerText : '';
  return {
    title: document.title || '',
    text: text,
    text_length: text.length,
    challenge_script: [...document.querySelectorAll('script[src]')].some(
      (s) => (s.src || '').indexOf('/cdn-cgi/challenge-platform/') !== -1),
    token: (() => {
      let n = 0;
      for (const i of document.querySelectorAll('input[name="cf-turnstile-response"]')) {
        if ((i.value || '').length > n) n = i.value.length;
      }
      return n;
    })(),
  };
}
"""


async def measure(page, adapter, target: dict[str, Any], base_url: str) -> dict[str, Any]:
    """Return ``{"reached": bool, "evidence": str}`` for one target."""
    kind = target["kind"]
    url = target["url"] if target["url"].startswith("http") else base_url + target["url"]

    if kind == "fixture-block":
        state = await adapter.evaluate(STATE_JS)
        blocked = any(m in state["text"].lower() for m in BLOCK_MARKERS)
        return {"reached": False, "evidence": "known block page" if blocked else "fixture did not render"}

    if kind == "turnstile":
        state = await adapter.evaluate(STATE_JS)
        return {"reached": state["token"] >= 20, "evidence": f"turnstile token length {state['token']}"}

    if kind == "interstitial":
        cookies = await adapter.cookies()
        clearance = any(str(c.get("name")) == "cf_clearance" for c in cookies)
        if not clearance:
            return {"reached": False, "evidence": "no cf_clearance cookie"}
        # Go back to the clean address and see whether the page is really there.
        from unflare.solve import clean_url

        try:
            await adapter.goto(clean_url(url), 25_000)
        except Exception as exc:  # noqa: BLE001
            return {"reached": False, "evidence": f"reload failed: {exc}"}
        state = await adapter.evaluate(STATE_JS)
        text = state["text"].lower()
        still = state["challenge_script"] or any(m in text for m in CHALLENGE_MARKERS)
        return {
            "reached": (not still) and state["text_length"] > 200,
            "evidence": f"cf_clearance yes, text {state['text_length']} chars, challenge={bool(still)}",
        }

    # plain / js / fixture-widget
    state = await adapter.evaluate(STATE_JS)
    text = state["text"].lower()
    marker = str(target.get("marker", "")).lower()
    still = state["challenge_script"] or any(m in text[:600] for m in CHALLENGE_MARKERS)
    ok = (not still) and (marker in text if marker else state["text_length"] > 200)
    return {"reached": bool(ok), "evidence": f"marker={bool(marker in text) if marker else None} challenge={bool(still)}"}
