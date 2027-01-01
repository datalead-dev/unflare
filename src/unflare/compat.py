"""A small migration shim for code written against deflare 1.0.

unflare is a rewrite, not a rename, so the old call shapes cannot all be kept.
This module maps the two public entry points people actually used. It exists so
a port is a one-line change, not a rewrite of the call site.

Old::

    from deflare import Solver
    ok = await Solver.expectAndBypass(page, backend="patchright")

New::

    from unflare import Unflare
    outcome = await Unflare(backend="patchright").pass_challenge(page)
    ok = outcome.solved
"""

from __future__ import annotations

from typing import Any

from .solve import Unflare


class Solver:
    """Deflare 1.0's class name, backed by unflare."""

    @classmethod
    async def expectAndBypass(  # noqa: N802 - the old public name
        cls,
        page: Any,
        backend: str = "patchright",
        wait_seconds: float = 5,
        max_attempts: int = 10,
    ) -> bool:
        client = Unflare(
            page=page,
            backend=backend,
            max_attempts=max(1, min(int(max_attempts), 5)),
            click_wait_s=float(wait_seconds),
        )
        outcome = await client.pass_challenge(page)
        return outcome.solved

    @classmethod
    async def is_challenge_present(cls, page: Any, backend: str = "patchright") -> bool:
        client = Unflare(page=page, backend=backend, verify=False)
        detection = await client.classify(page)
        from .verdict import Verdict

        return detection.verdict in (Verdict.CHALLENGE, Verdict.BLOCKED)

    @classmethod
    async def get_coords_if_challenge(cls, page: Any, backend: str = "patchright") -> dict[str, Any] | None:
        from . import locate
        from .verdict import Verdict

        client = Unflare(page=page, backend=backend, verify=False)
        detection = await client.classify(page)
        if detection.verdict is not Verdict.CHALLENGE:
            return None
        widget = await locate.locate_widget(client._adapter(page))
        if widget is None:
            return None
        x, y = widget.click_point
        return {
            "found": True,
            "x": widget.x,
            "y": widget.y,
            "width": widget.width,
            "height": widget.height,
            "checkbox_x": x,
            "checkbox_y": y,
            "src": widget.route,
        }


CfSolver = Solver
