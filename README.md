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

uf = Unflare(backend="patchright")          # one instance, reuse it
outcome = await uf.pass_challenge(page)     # page is already at the URL

outcome.solved      # True only with evidence, never guessed from the title
outcome.route       # "no-challenge" | "turnstile-cdp-iframe" | "fail-fast" | ...
outcome.attempts    # clicks actually made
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
2027-01-01T10:52:08.304+02:00 INFO  attempt target=https://nopecha.com/demo/cloudflare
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
patchright install chromium          # the browser binary
unflare probe https://example.com    # exit 0 = reached
```

On a server with no display, wrap it: `xvfb-run -a unflare probe https://example.com`.

Exit codes: `0` reached, `1` challenge not solved, `2` blocked, `3` error.

## Options

```python
Unflare(
    backend="patchright",   # or "pydoll"
    max_attempts=3,         # clicks per page
    settle_ms=1500,         # how long a still-loading page gets to show its challenge
    widget_wait_s=3.0,      # how long to wait for the widget to render before clicking
    click_wait_s=4.0,       # how long to wait after a click for evidence
    solve_deadline_s=25.0,  # hard ceiling for one page
    verify=True,            # re-check the page after a clearance cookie (recommended)
    poll_ms=120,            # polling interval
    nav_timeout_ms=30_000,
    session=SessionStore(), # or None for no cookie reuse
    secrets=["..."],        # anything else that must never be logged
)
```

Every wait is bounded, every retry is counted, and the log says which budget ran out.

## Measured

The benchmark is in [`bench/`](bench/): a fixed target list, one independent ground truth, both libraries run against the same list in the same browser. See [`bench/results/latest.md`](bench/results/latest.md) for the current numbers, and rerun it yourself:

```bash
git clone https://github.com/dx-bear/deflare /tmp/deflare-old
xvfb-run -a python bench/run_bench.py --old-path /tmp/deflare-old/src --runs 3
```

<!--BENCH_TABLE-->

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

## Tests

```bash
pip install pytest && python -m pytest
```

No network, no browser: the pipeline is tested against a fake page, the decision table against probes recorded from the real targets, and the redaction against a proxy password and a cookie value that must never appear.

## License

MIT. See [LICENSE](LICENSE).
