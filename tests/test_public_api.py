from __future__ import annotations

import asyncio

import pytest

from conftest import FakeAdapter, probe


def test_public_names():
    import unflare

    assert unflare.__version__
    for name in ("Unflare", "Verdict", "Outcome", "Detection", "SessionStore", "configure_logging"):
        assert hasattr(unflare, name)


def test_unknown_option_is_rejected_clearly():
    from unflare import Unflare

    with pytest.raises(TypeError, match="unknown option"):
        Unflare(typo_option=1)


def test_missing_page_is_a_clear_error():
    from unflare import BackendError, Unflare

    with pytest.raises(BackendError, match="no page"):
        asyncio.run(Unflare().classify())


def test_compat_shim_matches_the_old_call_shape():
    from unflare.compat import Solver

    adapter = FakeAdapter(probe())
    assert asyncio.run(Solver.expectAndBypass(adapter, backend="patchright")) is True


def test_verdict_values_are_stable_strings():
    from unflare import Verdict

    assert [v.value for v in Verdict] == ["clear", "challenge", "blocked", "unknown"]
