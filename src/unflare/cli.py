"""Command line: check one URL without writing a script.

    unflare probe https://example.com
    unflare probe https://example.com --json --log-level debug
    unflare classify https://example.com          # detection only, no clicking

Exit codes: 0 reached, 1 challenge not solved, 2 blocked, 3 error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from . import __version__
from .browser import open_url
from .errors import UnflareError
from .log import Logger
from .verdict import Verdict

EXIT_OK = 0
EXIT_NOT_SOLVED = 1
EXIT_BLOCKED = 2
EXIT_ERROR = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="unflare", description="Cloudflare challenge detection and solving.")
    parser.add_argument("--version", action="version", version=f"unflare {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(target: argparse.ArgumentParser) -> None:
        target.add_argument("url", help="page to open")
        target.add_argument("--backend", choices=("patchright", "pydoll"), default="patchright")
        target.add_argument("--headful", action="store_true", help="show the browser window (needs a display)")
        target.add_argument("--proxy", default=None, help="proxy URL; its password is never logged")
        target.add_argument("--timeout", type=float, default=45.0, help="whole-run budget in seconds")
        target.add_argument("--log-level", default="info", choices=("quiet", "error", "warning", "info", "debug"))
        target.add_argument("--log-format", default="human", choices=("human", "json"))
        target.add_argument("--log-file", default=None, help="also write the log here")
        target.add_argument("--json", action="store_true", help="print the result as JSON")

    probe = sub.add_parser("probe", help="open the page, solve what can be solved, report")
    common(probe)
    probe.add_argument("--no-session", action="store_true", help="do not reuse or store cookies")
    probe.add_argument("--http-only", action="store_true", help="skip the browser when the page is a plain 200")
    probe.add_argument("--no-preflight", action="store_true", help="skip the plain HTTP request before the browser")
    probe.add_argument("--html", action="store_true", help="print the page HTML to stdout")

    classify = sub.add_parser("classify", help="report what is on the page without clicking")
    common(classify)
    return parser


def _logger(args: argparse.Namespace) -> Logger:
    return Logger(level=args.log_level, fmt=args.log_format, path=args.log_file)


async def _run_probe(args: argparse.Namespace) -> int:
    log = _logger(args)
    result = await open_url(
        args.url,
        backend=args.backend,
        headless=not args.headful,
        proxy=args.proxy,
        timeout_s=args.timeout,
        session=False if args.no_session else True,
        preflight=not args.no_preflight,
        http_only=args.http_only,
        html=args.html or args.json,
        logger=log,
    )
    if args.json:
        payload: dict[str, Any] = result.to_dict()
        if args.html:
            payload["html"] = result.html
        print(json.dumps(payload, indent=2))
    else:
        print(f"{result.verdict.value}: {result.final_url or result.url}")
        print(f"solved={result.solved} route={result.route} attempts={result.attempts} seconds={result.seconds:.2f}")
        if result.reason:
            print(f"reason: {result.reason}")
        if args.html:
            print(result.html)
    if result.solved:
        return EXIT_OK
    return EXIT_BLOCKED if result.verdict is Verdict.BLOCKED else EXIT_NOT_SOLVED


async def _run_classify(args: argparse.Namespace) -> int:
    from .page_api import PatchrightAdapter
    from .solve import Unflare

    log = _logger(args)
    if args.backend != "patchright":
        print("classify currently supports --backend patchright only", file=sys.stderr)
        return EXIT_ERROR
    from .page_api import require_patchright

    api = require_patchright()
    playwright = await api.async_playwright().start()
    browser = None
    try:
        browser = await playwright.chromium.launch(headless=not args.headful)
        page = await browser.new_page()
        client = Unflare(backend="patchright", logger=log, verify=False)
        adapter = PatchrightAdapter(page)
        status, final_url = await adapter.goto(args.url, int(args.timeout * 1000))
        client._status, client._url = status, final_url
        detection = await client.classify(adapter)
        if args.json:
            print(json.dumps(detection.to_dict(), indent=2))
        else:
            print(f"{detection.verdict.value} mode={detection.mode} signals={','.join(detection.signals)}")
        return EXIT_OK if detection.verdict is Verdict.CLEAR else EXIT_NOT_SOLVED
    finally:
        if browser is not None:
            await browser.close()
        await playwright.stop()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "probe":
            return asyncio.run(_run_probe(args))
        return asyncio.run(_run_classify(args))
    except UnflareError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:  # pragma: no cover
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
