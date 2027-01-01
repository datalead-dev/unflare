"""unflare: Cloudflare challenge detection and solving for browser automation.

    >>> from unflare import Unflare
    >>> uf = Unflare(backend="patchright")
    >>> outcome = await uf.pass_challenge(page)
    >>> outcome.solved, outcome.route, outcome.attempts

What it is: one small, boring layer that answers "is something in the way on
this page, and can I get past it?" and says why in a log line.

What it is not: a scraper, a proxy manager, a headless-browser replacement, or a
promise that any particular page will let you in. Cloudflare decides that.
"""

from __future__ import annotations

from .errors import (
    BackendError,
    BackendUnavailable,
    ChallengeNotSolved,
    NavigationError,
    PageBlocked,
    StepTimeout,
    UnflareError,
)
from .locate import Widget, locate_widget
from .log import Logger, Redactor, configure as configure_logging
from .preflight import Preflight, preflight
from .session import SessionStore
from .solve import Unflare
from .verdict import Detection, Outcome, Verdict

__version__ = "1.0.0"

__all__ = [
    "Unflare",
    "Verdict",
    "Detection",
    "Outcome",
    "Widget",
    "locate_widget",
    "SessionStore",
    "Preflight",
    "preflight",
    "Logger",
    "Redactor",
    "configure_logging",
    "UnflareError",
    "BackendError",
    "BackendUnavailable",
    "NavigationError",
    "PageBlocked",
    "ChallengeNotSolved",
    "StepTimeout",
    "__version__",
]
