"""Exceptions raised by unflare.

Everything unflare raises is a subclass of :class:`UnflareError`, so a caller can
wrap one ``except`` around the library and get a message worth reading. Backend
errors (Playwright, Patchright, Pydoll, CDP) are re-raised as
:class:`BackendError` with the original text kept in ``detail``.
"""

from __future__ import annotations


class UnflareError(Exception):
    """Base class for every error unflare raises."""


class BackendError(UnflareError):
    """The browser backend failed: launch, navigation, evaluation or CDP."""


class BackendUnavailable(BackendError):
    """A backend was asked for but its package is not installed."""


class NavigationError(UnflareError):
    """The page could not be loaded (DNS, TLS, timeout, bad URL)."""


class StepTimeout(UnflareError):
    """A single step exceeded its own time budget."""


class PageBlocked(UnflareError):
    """The page is blocked and retrying will not help (hard Cloudflare block)."""


class ChallengeNotSolved(UnflareError):
    """The challenge was still present after the allowed attempts."""
