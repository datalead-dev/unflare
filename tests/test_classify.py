"""The decision table, driven by probes recorded from the real pages."""

from __future__ import annotations

import pytest

from unflare.signals import classify
from unflare.verdict import Verdict

# Each probe below mirrors what the live page actually returned when measured.

EXAMPLE_COM = dict(
    title="Example Domain", text_length=917, challenge_form=False, challenge_script=False,
    turnstile_widgets=0, url="https://example.com/",
)
NOPECHA_INTERSTITIAL = dict(
    title="Just a moment...", text_length=0, challenge_form=False, challenge_script=True,
    turnstile_widgets=1, url="https://nopecha.com/demo/cloudflare",
)
INDEED_INTERSTITIAL = dict(
    title="Security Check - Indeed.com", text_length=250, challenge_form=False, challenge_script=True,
    turnstile_widgets=1,
    text_head="Find jobs Company Reviews Find salaries Upload your resume Sign in Employers",
    url="https://www.indeed.com/",
)
GLASSDOOR_INTERSTITIAL = dict(
    title="Security | Glassdoor", text_length=860, challenge_form=False, challenge_script=True,
    turnstile_widgets=1, text_head="Humans only Glassdoor has been built on the contributions of real employees",
)
TURNSTILE_DEMO = dict(
    title="NopeCHA - Turnstile Demo", text_length=42, challenge_form=False, challenge_script=False,
    turnstile_widgets=2, text_head="Cloudflare Turnstile More info",
)
WIDGET_ON_ARTICLE = dict(
    title="How to scrape politely", text_length=3200, challenge_form=False, challenge_script=False,
    turnstile_widgets=1, text_head="A long article that happens to embed a Turnstile widget in its comment form.",
)
BLOCK_1020 = dict(
    title="Access denied | example.com used Cloudflare to restrict access", text_length=900,
    challenge_form=False, challenge_script=False, turnstile_widgets=0, error_code=1020,
    text_head="Error 1020 Ray ID: 8a1 Access denied What happened? This website is using a security service",
)
BLOCK_TEXT_ONLY = dict(
    title="example.com", text_length=700, challenge_form=False, challenge_script=False,
    turnstile_widgets=0, text_head="Sorry, you have been blocked. The owner of this website has banned your access.",
)


@pytest.mark.parametrize(
    "probe, verdict, mode",
    [
        (EXAMPLE_COM, Verdict.CLEAR, None),
        (WIDGET_ON_ARTICLE, Verdict.CLEAR, "widget-idle"),
        (NOPECHA_INTERSTITIAL, Verdict.CHALLENGE, "interstitial"),
        (INDEED_INTERSTITIAL, Verdict.CHALLENGE, "interstitial"),
        (GLASSDOOR_INTERSTITIAL, Verdict.CHALLENGE, "interstitial"),
        (TURNSTILE_DEMO, Verdict.CLEAR, "widget-idle"),
        (BLOCK_1020, Verdict.BLOCKED, None),
        (BLOCK_TEXT_ONLY, Verdict.BLOCKED, None),
    ],
)
def test_decision_table(probe, verdict, mode):
    detection = classify(probe)
    assert detection.verdict is verdict
    if mode:
        assert detection.mode == mode


def test_200_block_page_is_not_clear():
    """The bug that started this rewrite: a block page served with a 200."""
    detection = classify(BLOCK_TEXT_ONLY, status=200)
    assert detection.verdict is Verdict.BLOCKED
    assert "dom.block_page" in detection.signals


def test_challenge_page_is_not_clear_when_the_title_looks_normal():
    """indeed.com answers with a challenge and a title that is not 'Just a moment'."""
    detection = classify(INDEED_INTERSTITIAL, status=403)
    assert detection.verdict is Verdict.CHALLENGE
    assert "dom.challenge_script" in detection.signals


def test_widget_alone_is_not_a_challenge():
    detection = classify(WIDGET_ON_ARTICLE)
    assert detection.verdict is Verdict.CLEAR
    assert "dom.turnstile_widget" in detection.signals


def test_empty_page_is_unknown_not_clear():
    detection = classify(dict(title="", text_length=0, challenge_form=False, challenge_script=False, turnstile_widgets=0))
    assert detection.verdict is Verdict.UNKNOWN


def test_cf_mitigated_header_is_a_challenge():
    detection = classify(EXAMPLE_COM, status=403, headers={"cf-mitigated": "challenge"})
    assert detection.verdict is Verdict.CHALLENGE
    assert "http.cf_mitigated" in detection.signals


def test_signals_are_named():
    detection = classify(NOPECHA_INTERSTITIAL)
    assert detection.signals
    assert all("." in name for name in detection.signals)
