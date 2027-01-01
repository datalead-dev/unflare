"""What unflare looks at, and how it decides.

The decision table is a pure function of one probe: a small JSON object read
from the live page in a single ``evaluate`` call, plus the HTTP status and
headers when they are known. Keeping it pure is what makes it testable without
a network, and what lets a log line name the exact signal that fired.

Signals, cheapest first:

``http.cf_mitigated``    Cloudflare said ``cf-mitigated: challenge`` on the response
``http.status``          403/429/503 on the first response
``title.challenge``      the title is a known interstitial title
``dom.challenge_form``   the classic interstitial DOM (``#challenge-form`` and friends)
``dom.challenge_script`` the interstitial script from ``/cdn-cgi/challenge-platform/``
``dom.challenge_text``   interstitial copy ("performing security verification", ...)
``dom.block_page``       a hard block (1020, banned, rate limited)
``dom.turnstile_widget`` a Turnstile widget is on the page
``content.present``      the page has readable text
"""

from __future__ import annotations

import time
from typing import Any

from .verdict import Detection, Verdict

# A Turnstile widget is a form guard on plenty of healthy pages. Content above
# this many characters means the page itself is readable, so a widget alone must
# not be called a challenge.
CONTENT_MIN = 120

CHALLENGE_TITLES = (
    "just a moment",
    "attention required",
    "security check",
    "checking your browser",
    "verifying you are human",
    "one more step",
    "please wait",
    "ddos-guard",
    "security verification",
)

BLOCK_TITLES = (
    "access denied",
    "you have been blocked",
    "403 forbidden",
)

CHALLENGE_TEXT = (
    "performing security verification",
    "checking your browser",
    "verify you are human",
    "verifying you are human",
    "enable javascript and cookies to continue",
    "this website uses a security service",
    "humans only",
    "one more step",
    "just a moment",
    "ddos protection by",
)

BLOCK_TEXT = (
    "you have been blocked",
    "the owner of this website has banned",
    "error 1020",
    "error 1015",
    "access denied",
    "attention required",
    "rate limited",
    "you are being rate limited",
    "this website is using a security service to protect itself from online attacks",
)

BLOCK_ERROR_CODES = {1006, 1007, 1008, 1010, 1015, 1020}

# One evaluate call. It must stay cheap: no walking of every element, no
# shadow-root traversal (that is what the CDP route is for).
PROBE_JS = r"""
() => {
  const d = document;
  const body = d.body;
  const text = body ? (body.innerText || '') : '';
  const q = (s) => !!d.querySelector(s);
  const inputs = d.querySelectorAll('input[name="cf-turnstile-response"]');
  let token = 0;
  for (const i of inputs) { if ((i.value || '').length > token) token = i.value.length; }
  let errorCode = null;
  const codeEl = d.querySelector('.cf-error-code, [data-cf-error-code]');
  if (codeEl) {
    const raw = (codeEl.getAttribute('data-cf-error-code') || codeEl.textContent || '');
    const m = raw.match(/(\d{3,4})/);
    if (m) errorCode = parseInt(m[1], 10);
  }
  let challengeScript = false;
  for (const s of d.querySelectorAll('script[src]')) {
    if ((s.src || '').indexOf('/cdn-cgi/challenge-platform/') !== -1) { challengeScript = true; break; }
  }
  return {
    ready: d.readyState,
    title: (d.title || '').slice(0, 200),
    text_length: text.length,
    text_head: text.slice(0, 1200),
    challenge_form: q('#challenge-form, #challenge-stage, #cf-challenge-running, #cf-please-wait, #challenge-error-text, #cf-please-wait'),
    challenge_script: challengeScript,
    turnstile_widgets: inputs.length + d.querySelectorAll('.cf-turnstile, [data-sitekey]').length,
    turnstile_token_length: token,
    error_code: errorCode,
    url: location.href,
  };
}
"""


def _lower(value: Any) -> str:
    return str(value or "").lower()


def classify(
    probe: dict[str, Any],
    *,
    status: int | None = None,
    headers: dict[str, str] | None = None,
    url: str = "",
    elapsed_ms: int = 0,
) -> Detection:
    """Turn one probe into a verdict, listing the signals that fired."""
    headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    title = _lower(probe.get("title"))
    text = _lower(probe.get("text_head"))
    text_length = int(probe.get("text_length") or 0)
    error_code = probe.get("error_code")
    widgets = int(probe.get("turnstile_widgets") or 0)
    signals: list[str] = []

    # 1. Hard blocks come first: no amount of retrying clears a 1020.
    blocked = False
    if isinstance(error_code, int) and error_code in BLOCK_ERROR_CODES:
        signals.append("dom.block_page")
        blocked = True
    if any(marker in text for marker in BLOCK_TEXT) or any(marker in title for marker in BLOCK_TITLES):
        if "dom.block_page" not in signals:
            signals.append("dom.block_page")
        blocked = True
    if status in (403, 429, 503) and headers.get("cf-mitigated") == "challenge":
        # A challenge, not a block: 403 + cf-mitigated means "solve me".
        blocked = False
    if blocked:
        return Detection(
            verdict=Verdict.BLOCKED,
            signals=signals,
            title=str(probe.get("title") or ""),
            url=url or str(probe.get("url") or ""),
            status=status,
            text_length=text_length,
            elapsed_ms=elapsed_ms,
            detail={"error_code": error_code},
        )

    # 2. A challenge in the way.
    challenge = False
    if probe.get("challenge_form"):
        signals.append("dom.challenge_form")
        challenge = True
    if probe.get("challenge_script"):
        signals.append("dom.challenge_script")
        challenge = True
    if any(marker in title for marker in CHALLENGE_TITLES):
        signals.append("title.challenge")
        challenge = True
    if headers.get("cf-mitigated") == "challenge":
        signals.append("http.cf_mitigated")
        challenge = True
    # Interstitial copy only counts while the page is still thin. On a real
    # article the same words are just text on the page.
    if text_length < 1200 and any(marker in text for marker in CHALLENGE_TEXT):
        if "dom.challenge_text" not in signals:
            signals.append("dom.challenge_text")
        challenge = True

    if challenge:
        mode = "interstitial"
        return Detection(
            verdict=Verdict.CHALLENGE,
            signals=signals,
            mode=mode,
            title=str(probe.get("title") or ""),
            url=url or str(probe.get("url") or ""),
            status=status,
            text_length=text_length,
            elapsed_ms=elapsed_ms,
            detail={"widgets": widgets},
        )

    # 3. A Turnstile widget with nothing in the way: a form guard, not a block.
    if widgets:
        if text_length >= CONTENT_MIN:
            return Detection(
                verdict=Verdict.CLEAR,
                signals=["dom.turnstile_widget", "content.present"],
                mode="widget-idle",
                title=str(probe.get("title") or ""),
                url=url or str(probe.get("url") or ""),
                status=status,
                text_length=text_length,
                elapsed_ms=elapsed_ms,
                detail={"widgets": widgets},
            )
        return Detection(
            verdict=Verdict.CHALLENGE,
            signals=["dom.turnstile_widget"],
            mode="widget",
            title=str(probe.get("title") or ""),
            url=url or str(probe.get("url") or ""),
            status=status,
            text_length=text_length,
            elapsed_ms=elapsed_ms,
            detail={"widgets": widgets},
        )

    # 4. Readable page, nothing in the way.
    if text_length >= CONTENT_MIN:
        return Detection(
            verdict=Verdict.CLEAR,
            signals=["content.present"],
            title=str(probe.get("title") or ""),
            url=url or str(probe.get("url") or ""),
            status=status,
            text_length=text_length,
            elapsed_ms=elapsed_ms,
        )

    # 5. Nothing to go on. Saying CLEAR here is how a library ends up lying
    #    about an empty shell, so say UNKNOWN and let the caller decide.
    return Detection(
        verdict=Verdict.UNKNOWN,
        signals=["content.thin"],
        title=str(probe.get("title") or ""),
        url=url or str(probe.get("url") or ""),
        status=status,
        text_length=text_length,
        elapsed_ms=elapsed_ms,
    )


def looks_like_challenge_response(status: int | None, headers: dict[str, str] | None, body: str) -> str:
    """Classify a raw HTTP response, before any browser is started.

    Returns ``"plain"``, ``"challenge"``, ``"blocked"`` or ``"unknown"``. This is
    the preflight that lets unflare skip a browser launch entirely.
    """
    headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    lowered = _lower(body)
    if headers.get("cf-mitigated") == "challenge":
        return "challenge"
    if any(marker in lowered for marker in BLOCK_TEXT):
        return "blocked"
    if any(marker in lowered for marker in CHALLENGE_TEXT):
        return "challenge"
    if status in (403, 429, 503):
        return "challenge" if "cloudflare" in headers.get("server", "").lower() else "unknown"
    if status and 200 <= status < 300:
        return "plain"
    return "unknown"


def new_timer() -> int:
    return int(time.monotonic() * 1000)
