"""The pipeline: classify, then get through the challenge if there is one.

Design rules, in the order they matter:

1. **Never guess.** A page is only reported as solved when there is positive
   evidence: a Turnstile token for a widget, or ``cf_clearance`` plus a re-check
   of the page for an interstitial. Titles are not evidence.
2. **Do the least work that answers the question.** One cheap probe answers most
   pages. The browser is not asked to do a full DOM dump unless the cheap route
   could not find the widget.
3. **Every wait is bounded.** Attempts, the click wait, the settle window and
   the whole solve each have their own budget, and the log says which one ran out.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import locate, signals
from .errors import BackendError, ChallengeNotSolved, StepTimeout
from .log import Logger, get_logger
from .page_api import PageAdapter, as_adapter
from .session import SessionStore
from .verdict import Detection, Outcome, Verdict

# Cloudflare puts a single-use token in the URL of a challenge it served. Reloading
# that exact URL starts a fresh challenge, which is why verification has to go back
# to the clean address.
def clean_url(url: str) -> str:
    """Drop Cloudflare's per-challenge query parameters from a URL."""
    if not url or "__cf_chl" not in url:
        return url
    parts = urlsplit(url)
    pairs = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not k.startswith("__cf_chl")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


DEFAULTS: dict[str, Any] = {
    "max_attempts": 3,
    "settle_ms": 1500,
    "widget_wait_s": 3.0,
    "click_wait_s": 4.0,
    "solve_deadline_s": 25.0,
    "poll_ms": 120,
    "nav_timeout_ms": 30_000,
    "verify": True,
    "grace_s": 2.5,
}


class Unflare:
    """Detect what is on the page, and get through it when it is solvable.

    The same instance can be reused across pages; pass the page to each call::

        uf = Unflare(backend="patchright")
        outcome = await uf.pass_challenge(page)
        if not outcome.solved:
            print(outcome.reason)
    """

    def __init__(
        self,
        page: Any | None = None,
        *,
        backend: str | None = None,
        logger: Logger | None = None,
        session: SessionStore | None = None,
        secrets: list[str] | None = None,
        **config: Any,
    ) -> None:
        unknown = set(config) - set(DEFAULTS)
        if unknown:
            raise TypeError(f"unknown option(s): {', '.join(sorted(unknown))}")
        self.config = {**DEFAULTS, **config}
        self.page = page
        self.backend = backend
        self.log = logger or get_logger()
        if secrets:
            for secret in secrets:
                self.log.redactor.add(secret)
        self.session = session
        self._adapter_cache: PageAdapter | None = None
        self._status: int | None = None
        self._headers: dict[str, str] = {}
        self._url = ""

    # -- plumbing -------------------------------------------------------
    def _adapter(self, page: Any | None = None) -> PageAdapter:
        target = page if page is not None else self.page
        if target is None:
            raise BackendError("no page: pass a page/tab to the call, or to Unflare(page=...)")
        if isinstance(target, PageAdapter):
            return target
        if target is self.page and self._adapter_cache is not None:
            return self._adapter_cache
        adapter = as_adapter(target, self.backend)
        if target is self.page:
            self._adapter_cache = adapter
            self.backend = adapter.backend
        return adapter

    async def _probe(self, adapter: PageAdapter) -> dict[str, Any]:
        """Read the probe, tolerating a page that navigates while we look.

        Cloudflare's interstitial often redirects itself the moment clearance
        lands. That destroys the JavaScript context mid-call, which is not a
        failure of the page: wait for the new document and read it again.
        """
        last: Exception | None = None
        for attempt in range(3):
            try:
                return await adapter.probe()
            except BackendError as exc:
                last = exc
                text = str(exc).lower()
                if not any(k in text for k in ("context was destroyed", "navigat", "execution context")):
                    raise
                await asyncio.sleep(0.2 * (attempt + 1))
        assert last is not None
        raise last

    def _classify_probe(self, probe: dict[str, Any], elapsed_ms: int = 0) -> Detection:
        return signals.classify(
            probe,
            status=self._status,
            headers=self._headers,
            url=self._url,
            elapsed_ms=elapsed_ms,
        )

    # -- detection ------------------------------------------------------
    async def classify(self, page: Any | None = None) -> Detection:
        """Classify the current page without clicking anything."""
        adapter = self._adapter(page)
        started = signals.new_timer()
        probe = await self._probe(adapter)
        detection = self._classify_probe(probe, signals.new_timer() - started)
        self.log.debug(
            "detect",
            target=detection.url or self._url,
            verdict=detection.verdict.value,
            mode=detection.mode,
            signals=detection.signals,
            text_length=detection.text_length,
            detect_ms=detection.elapsed_ms,
        )
        return detection

    async def _settle(self, adapter: PageAdapter) -> Detection:
        """Probe once, and give a still-loading page a bounded chance to show its
        challenge. A page that is already ``complete`` is not waited on: on every
        real Cloudflare interstitial measured for this library the challenge
        script is in the first HTML, so the first probe already sees it.
        """
        started = signals.new_timer()
        probe = await self._probe(adapter)
        detection = self._classify_probe(probe, signals.new_timer() - started)
        # A challenge or a block is already the answer. CLEAR and UNKNOWN both
        # get a bounded second look: a widget can render late, and an empty shell
        # is worth waiting on for a moment before it is called unknown.
        if detection.verdict in (Verdict.CHALLENGE, Verdict.BLOCKED):
            return detection
        if detection.verdict is Verdict.CLEAR and probe.get("ready") == "complete":
            return detection
        deadline = time.monotonic() + self.config["settle_ms"] / 1000
        while time.monotonic() < deadline:
            await asyncio.sleep(self.config["poll_ms"] / 1000)
            probe = await self._probe(adapter)
            detection = self._classify_probe(probe, signals.new_timer() - started)
            if detection.verdict in (Verdict.CHALLENGE, Verdict.BLOCKED):
                return detection
            if detection.verdict is Verdict.CLEAR and probe.get("ready") == "complete":
                return detection
        return detection

    # -- solving --------------------------------------------------------
    async def pass_challenge(self, page: Any | None = None, *, force_widget: bool = False) -> Outcome:
        """Get through a challenge if one is present. Returns an :class:`Outcome`.

        Raises only for things the caller must handle: a backend failure, a
        navigation failure, or a page that could not be read at all.
        """
        adapter = self._adapter(page)
        started = time.monotonic()
        deadline = started + float(self.config["solve_deadline_s"])
        steps: dict[str, int] = {"detect": 0, "locate": 0, "click": 0, "wait": 0, "verify": 0}
        base = {"target": clean_url(self._url) or "", "backend": adapter.backend}

        step_started = signals.new_timer()
        detection = await self._settle(adapter)
        steps["detect"] += signals.new_timer() - step_started

        if force_widget and detection.mode == "widget-idle":
            # The caller wants the widget's token, not just "the page is fine".
            detection = replace(detection, verdict=Verdict.CHALLENGE, mode="widget",
                                signals=detection.signals + ["forced.widget"])

        if detection.verdict is Verdict.CLEAR:
            return self._finish(
                Outcome(
                    solved=True,
                    detection=detection,
                    route="no-challenge",
                    reason="page-is-clear",
                    seconds=time.monotonic() - started,
                    steps_ms=steps,
                ),
                base,
            )
        if detection.verdict is Verdict.BLOCKED:
            self.log.warning("blocked", **base, signals=detection.signals, title=detection.title)
            return self._finish(
                Outcome(
                    solved=False,
                    detection=detection,
                    route="fail-fast",
                    reason="page-is-blocked-and-retrying-will-not-help",
                    seconds=time.monotonic() - started,
                    steps_ms=steps,
                ),
                base,
            )
        if detection.verdict is Verdict.UNKNOWN:
            return self._finish(
                Outcome(
                    solved=False,
                    detection=detection,
                    route="fail-fast",
                    reason="page-has-no-readable-content-and-no-known-markers",
                    seconds=time.monotonic() - started,
                    steps_ms=steps,
                ),
                base,
            )

        attempts = 0
        last_reason = "no-attempt-ran"
        while attempts < int(self.config["max_attempts"]):
            if time.monotonic() >= deadline:
                last_reason = "solve-deadline-exhausted"
                break
            attempts += 1
            attempt_started = time.monotonic()
            attempt_steps: dict[str, int] = {}

            step_started = signals.new_timer()
            widget = await locate.locate_widget(adapter)
            if widget is None:
                widget = await self._wait_for_widget(adapter, deadline)
            attempt_steps["locate"] = signals.new_timer() - step_started
            steps["locate"] += attempt_steps["locate"]

            if widget is None:
                # Nothing to click. It may have cleared on its own while we looked.
                detection = await self.classify(adapter)
                if detection.verdict is Verdict.CLEAR:
                    return self._finish(
                        Outcome(
                            solved=True,
                            detection=detection,
                            attempts=attempts,
                            route="waited-out",
                            reason="challenge-cleared-without-a-click",
                            seconds=time.monotonic() - started,
                            steps_ms=steps,
                        ),
                        base,
                    )
                last_reason = "no-turnstile-widget-found"
                self._log_attempt(
                    base, attempts, detection, route="locate", outcome="no-widget",
                    attempt_started=attempt_started, steps=attempt_steps, reason=last_reason,
                )
                await self._backoff(attempts, deadline)
                continue

            x, y = widget.click_point
            step_started = signals.new_timer()
            await adapter.click(x, y)
            attempt_steps["click"] = signals.new_timer() - step_started
            steps["click"] += attempt_steps["click"]

            step_started = signals.new_timer()
            solved = await self._wait_success(adapter, detection.mode, deadline)
            attempt_steps["wait"] = signals.new_timer() - step_started
            steps["wait"] += attempt_steps["wait"]

            if solved:
                final: Detection | None = None
                verified = True
                if self.config["verify"] and detection.mode == "interstitial":
                    step_started = signals.new_timer()
                    final = await self._verify_reload(adapter)
                    attempt_steps["verify"] = signals.new_timer() - step_started
                    steps["verify"] += attempt_steps["verify"]
                    verified = final.verdict is Verdict.CLEAR
                outcome = Outcome(
                    solved=verified,
                    detection=detection,
                    attempts=attempts,
                    route=f"turnstile-{widget.route}",
                    reason="verified" if verified else "cleared-but-page-still-not-readable",
                    seconds=time.monotonic() - started,
                    verified=verified,
                    final=final,
                    steps_ms=steps,
                )
                self._log_attempt(
                    base, attempts, detection, route=outcome.route,
                    outcome="solved" if verified else "unverified",
                    attempt_started=attempt_started, steps=attempt_steps,
                    reason=outcome.reason, final=final,
                )
                return outcome

            last_reason = "clicked-but-challenge-stayed"
            self._log_attempt(
                base, attempts, detection, route=f"turnstile-{widget.route}",
                outcome="still-challenged", attempt_started=attempt_started,
                steps=attempt_steps, reason=last_reason,
            )
            await self._backoff(attempts, deadline)

        outcome = Outcome(
            solved=False,
            detection=detection,
            attempts=attempts,
            route="turnstile",
            reason=last_reason,
            seconds=time.monotonic() - started,
            steps_ms=steps,
        )
        self.log.warning(
            "give-up", **base, attempts=attempts, reason=last_reason,
            total_ms=int(outcome.seconds * 1000),
        )
        return outcome

    async def solve_or_raise(self, page: Any | None = None) -> Outcome:
        """``pass_challenge`` but raising when the page is not reachable."""
        outcome = await self.pass_challenge(page)
        if outcome.solved:
            return outcome
        if outcome.detection.verdict is Verdict.BLOCKED:
            from .errors import PageBlocked

            raise PageBlocked(outcome.reason)
        raise ChallengeNotSolved(f"{outcome.reason} after {outcome.attempts} attempt(s)")
        # pragma: no cover

    # -- open: navigate, solve, remember ---------------------------------
    async def solve_widget(self, page: Any | None = None) -> Outcome:
        """Click a Turnstile widget and wait for its token.

        Use this when you need the token itself (a guarded form), not just to know
        whether the page is reachable. ``pass_challenge`` deliberately leaves an
        idle widget alone.
        """
        return await self.pass_challenge(page, force_widget=True)

    async def open(self, page: Any, url: str, *, session: bool | None = None, force_widget: bool = False) -> Outcome:
        """Navigate to ``url``, get through what is in the way, and report."""
        adapter = self._adapter(page)
        use_session = self.session is not None if session is None else session
        if use_session and self.session is not None:
            cookies = self.session.load(url)
            if cookies:
                await adapter.add_cookies(cookies)
                self.log.debug("session", target=url, cookies=len(cookies), note="restored")

        status, final_url = await adapter.goto(url, self.config["nav_timeout_ms"])
        self._status = status
        self._url = final_url or url
        self._headers = {}
        outcome = await self.pass_challenge(adapter, force_widget=force_widget)
        if outcome.solved and use_session and self.session is not None:
            try:
                self.session.save(self._url, await adapter.cookies())
            except BackendError:
                pass
        return outcome

    # -- helpers --------------------------------------------------------
    async def _wait_for_widget(self, adapter: PageAdapter, deadline: float) -> locate.Widget | None:
        end = min(time.monotonic() + float(self.config["widget_wait_s"]), deadline)
        while time.monotonic() < end:
            await asyncio.sleep(self.config["poll_ms"] / 1000)
            widget = await locate.locate_widget(adapter)
            if widget is not None:
                return widget
        return None

    async def _wait_success(self, adapter: PageAdapter, mode: str | None, deadline: float) -> bool:
        end = min(time.monotonic() + float(self.config["click_wait_s"]), deadline)
        while time.monotonic() < end:
            try:
                if mode == "widget":
                    probe = await self._probe(adapter)
                    if int(probe.get("turnstile_token_length") or 0) >= 20:
                        return True
                else:
                    probe = await self._probe(adapter)
                    detection = self._classify_probe(probe)
                    if detection.verdict is Verdict.CLEAR:
                        return True
                    cookies = await adapter.cookies()
                    if any(str(c.get("name")) == "cf_clearance" for c in cookies):
                        # Clearance is in. Cloudflare's page usually redirects
                        # itself to the clean address; give it a moment so the
                        # verification below does not interrupt that redirect.
                        grace_end = min(time.monotonic() + self.config["grace_s"], end)
                        while time.monotonic() < grace_end:
                            await asyncio.sleep(self.config["poll_ms"] / 1000)
                            if self._classify_probe(await self._probe(adapter)).verdict is Verdict.CLEAR:
                                return True
                        return True
            except StepTimeout:
                pass
            await asyncio.sleep(self.config["poll_ms"] / 1000)
        return False

    async def _verify_reload(self, adapter: PageAdapter) -> Detection:
        """Go back to the page and look again. A clearance cookie on its own is not proof.

        The reload goes to the clean address: the URL Cloudflare served carries a
        single-use challenge token, and asking for that URL again starts a new
        challenge.
        """
        target = clean_url(self._url)
        try:
            if target and target != self._url:
                await adapter.goto(target, self.config["nav_timeout_ms"])
            else:
                await adapter.reload(self.config["nav_timeout_ms"])
        except (BackendError, StepTimeout):
            return Detection(verdict=Verdict.UNKNOWN, signals=["verify.reload-failed"], url=self._url)
        return await self._settle(adapter)

    async def _backoff(self, attempt: int, deadline: float) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        await asyncio.sleep(min(0.35 * attempt, remaining))

    def _finish(self, outcome: Outcome, base: dict[str, Any]) -> Outcome:
        self._log_attempt(
            base, outcome.attempts, outcome.detection, route=outcome.route,
            outcome="solved" if outcome.solved else "not-solved",
            attempt_started=time.monotonic() - outcome.seconds,
            steps=outcome.steps_ms, reason=outcome.reason, final=outcome.final,
            force=True,
        )
        return outcome

    def _log_attempt(
        self,
        base: dict[str, Any],
        attempt: int,
        detection: Detection,
        *,
        route: str,
        outcome: str,
        attempt_started: float,
        steps: dict[str, int],
        reason: str = "",
        final: Detection | None = None,
        force: bool = False,
    ) -> None:
        fields: dict[str, Any] = {
            **base,
            "attempt": attempt,
            "verdict": detection.verdict.value,
            "mode": detection.mode or "none",
            "signals": detection.signals or ["none"],
            "route": route,
            "outcome": outcome,
        }
        for name, value in steps.items():
            if value:
                fields[f"step.{name}"] = f"{int(value)}ms"
        fields["total_ms"] = int((time.monotonic() - attempt_started) * 1000)
        if reason:
            fields["reason"] = reason
        if final is not None:
            fields["final_verdict"] = final.verdict.value
        if force or outcome in ("solved", "unverified", "still-challenged", "no-widget"):
            self.log.attempt(**fields)
        else:
            self.log.debug("attempt", **fields)
