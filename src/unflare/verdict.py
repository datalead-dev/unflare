"""The vocabulary unflare uses to describe what it found on a page."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Verdict(str, Enum):
    """What kind of page unflare is looking at.

    ``CLEAR``     the content is there; nothing is in the way.
    ``CHALLENGE`` a challenge is in the way and it may be solvable.
    ``BLOCKED``   a hard block (1020, banned, rate-limited). Retrying is waste.
    ``UNKNOWN``   not enough evidence: an empty shell, a blank page, a 404 body.
    """

    CLEAR = "clear"
    CHALLENGE = "challenge"
    BLOCKED = "blocked"
    UNKNOWN = "unknown"


@dataclass
class Detection:
    """The result of classifying one page state.

    ``signals`` holds the names of the checks that fired, so a log line can say
    *why* a page was called blocked instead of just that it was.
    """

    verdict: Verdict
    signals: list[str] = field(default_factory=list)
    mode: str | None = None          # "interstitial" | "widget" when CHALLENGE
    title: str = ""
    url: str = ""
    status: int | None = None
    text_length: int = 0
    elapsed_ms: int = 0
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def is_clear(self) -> bool:
        return self.verdict is Verdict.CLEAR

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "mode": self.mode,
            "signals": list(self.signals),
            "title": self.title,
            "url": self.url,
            "status": self.status,
            "text_length": self.text_length,
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass
class Outcome:
    """The result of trying to get through a challenge.

    ``solved`` is only ever True when unflare saw positive evidence that the page
    is now reachable: a Turnstile token for a widget, or a ``cf_clearance`` cookie
    plus a re-check of the page for an interstitial. It is not inferred from the
    page title.
    """

    solved: bool
    detection: Detection
    attempts: int = 0
    seconds: float = 0.0
    route: str = "none"
    reason: str = ""
    verified: bool = False
    final: Detection | None = None
    steps_ms: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "solved": self.solved,
            "route": self.route,
            "reason": self.reason,
            "attempts": self.attempts,
            "seconds": round(self.seconds, 3),
            "verified": self.verified,
            "verdict": self.detection.verdict.value,
            "mode": self.detection.mode,
            "signals": list(self.detection.signals),
            "steps_ms": dict(self.steps_ms),
            "final_verdict": self.final.verdict.value if self.final else None,
        }
