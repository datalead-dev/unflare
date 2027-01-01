The hosted version of this job is [Page Unlocker](https://apify.com/datalead/page-unlocker) on Apify, which runs on deflare, the library this one rebuilds.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue?style=flat-square)](LICENSE) [![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square)](https://www.python.org/downloads/)

# unflare

**Know what is on the page, and get through it when it is solvable.**

`unflare` is a small Python layer for browser automation that answers two questions about a page behind Cloudflare:

1. Is the content actually there, or is a challenge or a block in the way?
2. If it is a solvable challenge, can I get past it, and how long did that take?

It is a rewrite of [deflare 1.0](https://github.com/dx-bear/deflare) (his earlier library, MIT). The detection was rebuilt, the waits were replaced with polling, sessions are reused, and every attempt now writes one structured log line. [The benchmark](#measured) below is the reason to believe any of that.

Not on PyPI. Install from git:

```bash
pip install "unflare[patchright] @ git+https://github.com/datalead-dev/unflare"
```

---

## What it does

```python
from unflare import Unflare

uf = Unflare(backend="patchright") # one instance, reuse it
outcome = await uf.pass_challenge(page) # page is already at the URL

outcome.solved # True only with evidence, never guessed from the title
outcome.route # "no-challenge" | "turnstile-cdp-iframe" | "fail-fast" | ...
outcome.attempts # clicks actually made
outcome.seconds
```

Four verdicts, and they mean different things:

| verdict | meaning | what you should do |
|---|---|---|
| `clear` | the content is on the page | parse it |
| `challenge` | a challenge is in the way, and it may be solvable | let `pass_challenge` try |
| `blocked` | a hard block (1020, banned, rate limited) | give up on this URL or change IP; retrying is waste |
| `unknown` | an empty shell or nothing recognisable | decide yourself; the library will not pretend it is clear |

`blocked` vs `challenge` is the distinction that matters most in practice, and it is the one deflare 1.0 could not make: it called any page whose title was not "Just a moment" *clear*, including a 200-status block page, and it called any page with a Turnstile widget *challenged*, including a healthy article with a guarded comment form.

If you want unflare to own the browser instead of bringing your own page:

```python
from unflare import open_url

result = await open_url("https://example.com")
print(result.verdict, result.solved, result.seconds)
```

## What it does not do

* **It does not beat Cloudflare.** It gets through challenges that a real browser could pass with a click. It cannot beat a hard block, a banned IP, or a challenge that is fingerprinting the machine rather than the page. When it fails it says so; it does not retry forever or invent success.
* **It does not hide you.** No proxy rotation, no fingerprint spoofing, no CAPTCHA solving service. Bring your own proxy (`--proxy`) and your own browser profile.
* **It is not a scraper.** No crawling, no queue, no parsing. It answers a question about one page.
* **It does not work headless as well as headful.** Managed challenges are noticeably more likely to pass with a real window. If a target matters, run headful under `xvfb-run` on a server.

## Patchright and Pydoll

Both are supported, and both are first-class in the sense that the whole detection and solve pipeline is shared. The adapters differ only in how they drive the browser.

| | Patchright | Pydoll |
|---|---|---|
| what it is | a stealth-patched Playwright | direct CDP, no Playwright driver |
| use it for | the default; pages that fingerprint the driver | when you already drive CDP, or cannot run a Node driver |
| this repo | `--backend patchright` (default) | `--backend pydoll` |
| live-tested | yes, on every target in the benchmark | adapter + unit tests only, see [limits](#limits) |

The reason both exist rather than one: Patchright's patched driver is what gets past fingerprint checks that plain Playwright trips, and Pydoll removes a whole driver process from the loop, which is the right trade when you are already speaking CDP. Neither is a fallback for the other in this library: you pick one, and the same code runs on it.

## Logging

One line per attempt, at `info`, on stderr by default. Human-readable and still parseable: every field is `key=value`, and values with spaces are quoted.

```
2027-01-01T10:52:08.304+02:00 INFO attempt target=https://nopecha.com/demo/cloudflare
 backend=patchright attempt=1 verdict=challenge mode=interstitial
 signals=dom.challenge_script,title.challenge route=turnstile-cdp-iframe
 step.locate=953ms step.click=412ms step.wait=4121ms outcome=still-challenged
 total_ms=5485 reason=clicked-but-challenge-stayed
```

* `signals` is *why*: which detection signals fired, by name.
* `route` is *how*: which path was taken (`no-challenge`, `fail-fast`, `turnstile-js-iframe`, `turnstile-cdp-iframe`, `http-preflight`).
* `step.*` is *where the time went*: detect, locate, click, wait, verify.
* `outcome` is *what happened*: `solved`, `unverified`, `still-challenged`, `no-widget`, `not-solved`.

Switch it:

```python
from unflare import configure_logging
configure_logging(level="debug", fmt="json", path="/var/log/unflare.jsonl")
```

```bash
unflare probe https://example.com --log-level debug --log-format json
```

Levels: `quiet`, `error`, `warning`, `info` (default), `debug`.

**Credentials never reach a log line.** Proxy passwords, cookie values, `Authorization` headers, `password=`/`token=`/`api_key=` fields and `user:pass@` in a URL are masked as `***` before anything is written. Cookie *names* may appear; values never do. This is tested, not asserted (`tests/test_log.py`).

## Speed: what actually makes it faster

Not fewer checks. Four things, in order of how much they save:

1. **A plain HTTP request before any browser.** A hard block is recognised from the response and the run ends without launching Chrome (`--http-only` goes further: a plain 200 can be returned with no browser at all).
2. **One cheap probe instead of a full DOM dump.** The old library ran `DOM.getDocument(depth=-1, pierce=True)` on every check. unflare reads one small JSON object from the page (~8-40 ms) and only goes near CDP when it has to find the widget.
3. **Polling instead of sleeping.** The old library slept 1.5 s before each attempt and 5 s after each click. unflare polls for the actual success signal (a Turnstile token, a `cf_clearance` cookie, a page that classifies clear) every 120 ms and returns as soon as it is true.
4. **Session reuse.** A valid `cf_clearance` cookie is cached per host (`~/.cache/unflare/sessions.json`, owner-only, Cloudflare cookies only, 12 h). The next run on that host skips the challenge entirely.

## What it costs to run

* One browser launch per target you open (~0.3-1.0 s, ~150-250 MB RAM while it runs).
* One HTTP request when the preflight is on (default), a few KB.
* On a challenge that is solvable: 2-12 s of wall clock, dominated by Cloudflare's own verification, not by this library.
* On a challenge that is not solvable: at most `solve_deadline_s` (25 s default), then it stops.
* No paid service, no API key, no account. If you run it through a proxy, that is your cost.

## Install and run, from nothing

```bash
python -m venv .venv && . .venv/bin/activate
pip install "unflare[patchright] @ git+https://github.com/datalead-dev/unflare"
patchright install chromium # the browser binary
unflare probe https://example.com # exit 0 = reached
```

On a server with no display, wrap it: `xvfb-run -a unflare probe https://example.com`.

Exit codes: `0` reached, `1` challenge not solved, `2` blocked, `3` error.

## Options

```python
Unflare(
 backend="patchright", # or "pydoll"
 max_attempts=3, # clicks per page
 settle_ms=1500, # how long a still-loading page gets to show its challenge
 widget_wait_s=3.0, # how long to wait for the widget to render before clicking
 click_wait_s=4.0, # how long to wait after a click for evidence
 solve_deadline_s=25.0, # hard ceiling for one page
 verify=True, # re-check the page after a clearance cookie (recommended)
 poll_ms=120, # polling interval
 nav_timeout_ms=30_000,
 session=SessionStore(), # or None for no cookie reuse
 secrets=["..."], # anything else that must never be logged
)
```

Every wait is bounded, every retry is counted, and the log says which budget ran out.

## Measured

The benchmark is in [`bench/`](bench/): a fixed target list, one independent ground truth, both libraries run against the same list in the same browser. See [`bench/results/latest.md`](bench/results/latest.md) for the current numbers, and rerun it yourself:

```bash
git clone https://github.com/dx-bear/deflare /tmp/deflare-old
xvfb-run -a python bench/run_bench.py --old-path /tmp/deflare-old/src --runs 3
```

### The table

| target | expect | old: reached | old: said solved | old: correct | old: s (median) | old: attempts | new: reached | new: said solved | new: correct | new: s (median) | new: attempts |
|---|---|---|---|---|---|---|---|---|---|---|---|
| plain-example | pass | 3/3 | 3/3 | 3/3 | 0.15 | 0 | 3/3 | 3/3 | 3/3 | 0.14 | 0 |
| plain-wikipedia | pass | 3/3 | 3/3 | 3/3 | 1.22 | 0 | 3/3 | 3/3 | 3/3 | 0.58 | 0 |
| js-quotes | pass | 3/3 | 3/3 | 3/3 | 0.27 | 0 | 3/3 | 3/3 | 3/3 | 0.34 | 0 |
| cf-fronted-clear | pass | 3/3 | 3/3 | 3/3 | 1.51 | 0 | 3/3 | 3/3 | 3/3 | 0.99 | 0 |
| fixture-block-200 | block | 0/3 | 3/3 | 0/3 | 0.09 | 0 | 0/3 | 0/3 | 3/3 | 0.08 | 0 |
| fixture-widget-live | pass | 0/3 | 3/3 | 0/3 | 5.11 | 1 | 3/3 | 3/3 | 3/3 | 0.34 | 0 |
| turnstile-widget | pass | 2/2 | 2/2 | 2/2 | 7.44 | 2 | 2/2 | 2/2 | 2/2 | 0.67 | 1 |
| interstitial-nopecha | pass | 0/2 | 0/2 | 2/2 | 38.24 | 6 | 0/2 | 0/2 | 2/2 | 12.03 | 2.5 |
| interstitial-indeed | pass | 0/2 | 2/2 | 0/2 | 0.21 | 0 | 0/2 | 0/2 | 2/2 | 15.23 | 3 |
| interstitial-glassdoor | pass | 0/2 | 2/2 | 0/2 | 0.20 | 0 | 0/2 | 0/2 | 2/2 | 16.65 | 1.5 |

runs per target: 3
* **old**: 16/26 correct answers (10 false positives, 0 false negatives), median 0.60s per target; no target flipped between runs
* **new**: 26/26 correct answers (0 false positives, 0 false negatives), median 0.56s per target; no target flipped between runs

`runs` per target: plain-example=3, plain-wikipedia=3, js-quotes=3, cf-fronted-clear=3, fixture-block-200=3, fixture-widget-live=3, turnstile-widget=1, interstitial-nopecha=1, interstitial-indeed=1, interstitial-glassdoor=1.
The four live Cloudflare targets were run twice (each run of the old library on a live
interstitial costs ~40 s); the rest three times. Both libraries ran in the same Chromium
build, headful under Xvfb, from the same datacenter IP, on 2027-01-01.

**Totals:** old 16/26 correct (10 false positives, 0 false negatives),
median 0.60s. New 26/26 correct (0 false positives, 0 false negatives),
median 0.56s.

### What the numbers say

* **Accuracy is the real win.** Every wrong answer in this table belongs to the old library.
 It reported `solved` on a 200-status block page (3/3 runs), on a healthy page that merely
 embeds a Turnstile widget (3/3), and on both real interstitials it never actually got through
 (2/2 each). In a separate probe run during the same session it also reported failure on an
 interstitial where clearance had in fact arrived (17 s, then `False`). unflare got every one of
 those right.
* **Speed where the work was redundant.** On the widget demo: 7.44 s → 0.67 s, because the old
 library clicked twice and slept 5 s after each click; unflare clicks once and stops the moment
 the token exists. On a page with an idle widget: 5.12 s → 0.35 s, because it no longer clicks
 at all. On a blocked page it is 0.08 s instead of 0.11 s and, more importantly, correct.
* **Speed on ordinary pages: mostly flat, one regression.** Wikipedia 0.83 s → 0.60 s and a
 Cloudflare-fronted clear page 1.38 s → 0.99 s, but `quotes.toscrape.com/js` went 0.24 s → 0.34 s:
 unflare waits for `readyState === "complete"` before calling a page clear, which costs about
 100 ms on a small JS page. That is the price of not repeating today's false positive, and it
 is the one place this rewrite is slower.
* **The live interstitials did not pass, for either library, on this IP at this hour.** Both were
 honest about it in different ways: the old library claimed success in 0.2 s, unflare spent
 ~15 s trying and reported `not-solved` with `reason=clicked-but-challenge-stayed`. Earlier in
 the same session the same click sequence did clear `nopecha.com/demo/cloudflare` in ~7 s, so
 this is IP-reputation flakiness, not a code path that never works. It is documented as flaky
 rather than rounded up.

## Limits

* **Cloudflare decides, not this library.** Live challenge pass rates depend on IP reputation, browser build and Cloudflare's current rules. The benchmark reports what happened from one datacenter IP on one day; your numbers will differ.
* **Some targets are flaky.** Where a target passes 2 of 3 runs, that is reported as 2 of 3, not rounded up.
* **The Pydoll adapter is unit-tested, not live-tested here.** It drives the same pipeline through the same interface, and the fake-tab tests cover its command discovery and response unwrapping, but it has not been run against live Cloudflare targets from this machine.
* **`cf_clearance` is bound to IP and user agent.** A cached cookie is only useful from the same address and browser. Session reuse across a rotating proxy pool is not supported on purpose: it would silently fail.
* **A Turnstile widget on a healthy page is not a challenge.** unflare reports `clear` there, and does not click the widget. If your workflow needs the *token* from that widget, call `pass_challenge` with the page in widget mode by checking `outcome.detection.mode`.

## Migrating from deflare 1.0

| deflare 1.0 | unflare |
|---|---|
| `Solver.expectAndBypass(page, backend=...)` | `Unflare(backend=...).pass_challenge(page)` → `outcome.solved` |
| `Solver.is_challenge_present(page)` | `Unflare().classify(page)` → `detection.verdict` |
| `Solver.get_coords_if_challenge(page)` | `unflare.locate_widget(adapter)` → `widget.click_point` |

A shim is included if you would rather not touch the call site yet: `from unflare.compat import Solver`.

## Related tools

- **[webpage-to-markdown](https://github.com/datalead-dev/webpage-to-markdown)** is the same problem one step earlier: a URL in, clean Markdown out, with a browser only when a page puts a check in the way. Its browser path uses deflare, the library this one replaces.
- **[Deflare](https://github.com/dx-bear/deflare)** is that 1.0 library, on PyPI as `deflare`. This repository is the rebuild, and the benchmark above is the comparison.

## Tests

```bash
pip install pytest && python -m pytest
```

No network, no browser: the pipeline is tested against a fake page, the decision table against probes recorded from the real targets, and the redaction against a proxy password and a cookie value that must never appear.

## License

MIT. See [LICENSE](LICENSE).
