#!/usr/bin/env python3
"""Measure deflare 1.0 and unflare on the same targets, in the same browser.

    # the old library has to be checked out somewhere:
    git clone https://github.com/dx-bear/deflare /tmp/deflare-old

    python bench/run_bench.py --old-path /tmp/deflare-old/src --runs 3

Every run gets a fresh browser context, and both libraries are measured by the
same independent ground truth (``ground_truth.py``), never by their own verdict.
The script prints a markdown table and writes the raw records to
``bench/results/``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import logging
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(HERE))

import ground_truth  # noqa: E402
import fixtures_server  # noqa: E402
from unflare import Unflare  # noqa: E402
from unflare.page_api import PatchrightAdapter  # noqa: E402

ATTEMPT_RE = re.compile(r"Attempt (\d+)")


def load_targets(path: Path) -> list[dict[str, Any]]:
    return json.loads(path.read_text())["targets"]


def resolve(target: dict[str, Any], base_url: str) -> dict[str, Any]:
    url = target["url"]
    if not url.startswith("http"):
        url = base_url + url
    return {**target, "url": url}


async def run_old(page, adapter, target, timeout_s: float) -> dict[str, Any]:
    from deflare import Solver  # noqa: PLC0415 - the point is to import the old library

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    logger = logging.getLogger("deflare.solver")
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    started = time.time()
    error = ""
    reported = False
    try:
        await adapter.goto(target["url"], int(timeout_s * 1000))
        with contextlib.redirect_stdout(buffer):
            reported = await asyncio.wait_for(
                Solver.expectAndBypass(page, backend="patchright", wait_seconds=5, max_attempts=6),
                timeout_s,
            )
    except asyncio.TimeoutError:
        error = f"timed out after {timeout_s:.0f}s"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    finally:
        logger.removeHandler(handler)
    seconds = time.time() - started
    attempts = [int(m) for m in ATTEMPT_RE.findall(buffer.getvalue())]
    return {
        "reported_solved": bool(reported),
        "seconds": seconds,
        "attempts": max(attempts) if attempts else 0,
        "route": "deflare-1.0",
        "verdict": "",
        "reason": error,
    }


async def run_new(page, adapter, target, timeout_s: float) -> dict[str, Any]:
    client = Unflare(backend="patchright", verify=True)
    started = time.time()
    error = ""
    outcome = None
    try:
        outcome = await asyncio.wait_for(
            client.open(page, target["url"], force_widget=target["kind"] == "turnstile"), timeout_s
        )
    except asyncio.TimeoutError:
        error = f"timed out after {timeout_s:.0f}s"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    seconds = time.time() - started
    return {
        "reported_solved": bool(outcome.solved) if outcome else False,
        "seconds": seconds,
        "attempts": outcome.attempts if outcome else 0,
        "route": outcome.route if outcome else "",
        "verdict": outcome.detection.verdict.value if outcome else "",
        "reason": error or (outcome.reason if outcome else ""),
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--old-path", default="", help="path to the deflare 1.0 src directory")
    parser.add_argument("--impl", default="both", choices=("old", "new", "both"))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--targets", default=str(HERE / "targets.json"))
    parser.add_argument("--only", default="", help="comma separated target ids")
    parser.add_argument("--timeout", type=float, default=70.0, help="per-target budget in seconds")
    parser.add_argument("--headful", action="store_true", default=True)
    parser.add_argument("--out", default=str(HERE / "results" / f"bench-{int(time.time())}.json"))
    parser.add_argument("--append", action="store_true", help="add to an existing --out file instead of replacing it")
    args = parser.parse_args()

    if args.impl in ("old", "both"):
        if not args.old_path:
            print("--old-path is required to measure the old library", file=sys.stderr)
            return 2
        sys.path.insert(0, args.old_path)

    base_url, server = fixtures_server.start()
    targets = [resolve(t, base_url) for t in load_targets(Path(args.targets))]
    if args.only:
        wanted = {t.strip() for t in args.only.split(",")}
        targets = [t for t in targets if t["id"] in wanted]

    from patchright.async_api import async_playwright

    records: list[dict[str, Any]] = []
    impls = ["old", "new"] if args.impl == "both" else [args.impl]
    try:
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=not args.headful)
            for run in range(1, args.runs + 1):
                for target in targets:
                    for impl in impls:
                        context = await browser.new_context()
                        page = await context.new_page()
                        adapter = PatchrightAdapter(page)
                        print(f"run {run} {impl:>3} {target['id']:<24}", end=" ", flush=True)
                        try:
                            measured = await (
                                run_old(page, adapter, target, args.timeout)
                                if impl == "old"
                                else run_new(page, adapter, target, args.timeout)
                            )
                            truth = await ground_truth.measure(page, adapter, target, base_url)
                        except Exception as exc:  # noqa: BLE001
                            measured = {
                                "reported_solved": False, "seconds": 0.0, "attempts": 0,
                                "route": "", "verdict": "", "reason": f"{type(exc).__name__}: {exc}",
                            }
                            truth = {"reached": False, "evidence": "measurement failed"}
                        record = {
                            "run": run,
                            "impl": impl,
                            "target": target["id"],
                            "kind": target["kind"],
                            "expect": target["expect"],
                            "url": target["url"],
                            **measured,
                            "ground_truth_reached": truth["reached"],
                            "ground_truth_evidence": truth["evidence"],
                            "correct": bool(measured["reported_solved"]) == bool(truth["reached"]),
                        }
                        records.append(record)
                        print(
                            f"{record['seconds']:6.2f}s  said={str(record['reported_solved']):<5} "
                            f"reached={str(record['ground_truth_reached']):<5} "
                            f"{'OK ' if record['correct'] else 'WRONG'} {record['reason'][:40]}",
                            flush=True,
                        )
                        await context.close()
            await browser.close()
    finally:
        server.shutdown()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.append and out.exists():
        try:
            existing = json.loads(out.read_text()).get("records", [])
        except (OSError, json.JSONDecodeError):
            existing = []
        records = existing + records
    out.write_text(json.dumps({"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "records": records}, indent=1))
    table = render(records, impls, args.runs)
    print()
    print(table)
    (out.parent / "latest.md").write_text(table + "\n")
    print(f"\nraw records: {out}")
    return 0


def render(records: list[dict[str, Any]], impls: list[str], runs: int) -> str:
    by_key: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records:
        by_key.setdefault((record["target"], record["impl"]), []).append(record)
    target_ids = list(dict.fromkeys(r["target"] for r in records))

    header = "| target | expect | " + " | ".join(
        f"{impl}: reached | {impl}: said solved | {impl}: correct | {impl}: s (median) | {impl}: attempts"
        for impl in impls
    ) + " |"
    divider = "|---" * (2 + 5 * len(impls)) + "|"
    lines = [header, divider]
    for target_id in target_ids:
        row = [target_id, by_key[(target_id, impls[0])][0]["expect"]]
        for impl in impls:
            group = by_key.get((target_id, impl), [])
            if not group:
                row.extend(["-"] * 5)
                continue
            reached = sum(1 for r in group if r["ground_truth_reached"])
            said = sum(1 for r in group if r["reported_solved"])
            correct = sum(1 for r in group if r["correct"])
            seconds = statistics.median(r["seconds"] for r in group)
            attempts = statistics.median(r["attempts"] for r in group)
            row.extend([f"{reached}/{len(group)}", f"{said}/{len(group)}", f"{correct}/{len(group)}", f"{seconds:.2f}", f"{attempts:g}"])
        lines.append("| " + " | ".join(row) + " |")

    lines.append("")
    lines.append(f"runs per target: {runs}")
    for impl in impls:
        group = [r for r in records if r["impl"] == impl]
        if not group:
            continue
        correct = sum(1 for r in group if r["correct"])
        false_positives = [r for r in group if r["reported_solved"] and not r["ground_truth_reached"]]
        false_negatives = [r for r in group if not r["reported_solved"] and r["ground_truth_reached"]]
        flaky = sorted({
            r["target"] for r in group
            if len({x["ground_truth_reached"] for x in group if x["target"] == r["target"]}) > 1
        })
        lines.append(
            f"* **{impl}**: {correct}/{len(group)} correct answers "
            f"({false_positives.__len__()} false positives, {false_negatives.__len__()} false negatives), "
            f"median {statistics.median(r['seconds'] for r in group):.2f}s per target"
            + (f"; flaky targets: {', '.join(flaky)}" if flaky else "; no target flipped between runs")
        )
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
