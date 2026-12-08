#!/usr/bin/env python3
"""
RuztIQ load test: send synthetic transactions to /score at a steady rate
and report latency, status codes and achieved throughput.

Uses only the Python standard library. Every transaction is synthetic
(customer ids 990100000+, references LOAD-<run>-<n>, merchant
"Load Test Store"), so it is safe for staging and easy to tell apart.
Never point it at production.

    export RUZTIQ_API_KEY="rzq_..."      # a dedicated, short-lived test key
    python3 scripts/load_test.py --endpoint https://<api-id>.execute-api.eu-west-1.amazonaws.com/Prod \\
        --rps 10 --duration 60

Step mode runs several rates back to back, e.g. to see where throttling
(HTTP 429) starts:

    python3 scripts/load_test.py --endpoint ... --steps 5,10,20,30 --duration 30
"""

import argparse
import json
import math
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

SYNTHETIC_CUSTOMER_BASE = 990100000
MERCHANTS = [("Load Test Store", "Groceries"), ("Load Test Fuel", "Fuel"), ("Load Test Pharmacy", "Health")]


def percentile(values, fraction):
    """Nearest-rank percentile of a list of numbers (None when empty)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def make_payload(run_id, n, customers, rng):
    merchant, category = rng.choice(MERCHANTS)
    return {
        "transaction_reference": f"LOAD-{run_id}-{n}",
        "customer_id": SYNTHETIC_CUSTOMER_BASE + rng.randrange(customers),
        "amount": round(rng.uniform(500, 50000), 2),
        "merchant_name": merchant,
        "merchant_category": category,
        "payment_method": rng.choice(["CARD", "TRANSFER", "USSD"]),
        "device_type": "MOBILE",
        "location": "Abuja, Nigeria",
        "ip_address": f"102.89.{rng.randrange(256)}.{rng.randrange(1, 255)}",
        "status": "APPROVED",
    }


def send(url, key, payload, timeout):
    """POST one transaction; returns (status, seconds). Status 0 = network error."""
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code
    except (urllib.error.URLError, TimeoutError, OSError):
        status = 0
    return status, time.perf_counter() - started


def run_step(url, key, rps, duration, run_id, customers, timeout, start_index=0,
             sender=send, sleep=time.sleep, clock=time.perf_counter, seed=None):
    """Send at `rps` for `duration` seconds; returns per-request results."""
    total = int(rps * duration)
    rng = random.Random(seed)
    payloads = [make_payload(run_id, start_index + n, customers, rng) for n in range(total)]
    results, lock = [], threading.Lock()

    def worker(payload):
        status, seconds = sender(url, key, payload, timeout)
        with lock:
            results.append((status, seconds))

    started = clock()
    with ThreadPoolExecutor(max_workers=max(4, int(rps * 2))) as pool:
        for n, payload in enumerate(payloads):
            # Open-loop pacing: request n is due at n / rps seconds.
            delay = started + n / rps - clock()
            if delay > 0:
                sleep(delay)
            pool.submit(worker, payload)
    elapsed = clock() - started
    return results, elapsed


def summarise(rps, results, elapsed):
    statuses = {}
    for status, _ in results:
        statuses[status] = statuses.get(status, 0) + 1
    ok = [seconds * 1000 for status, seconds in results if status == 200]
    return {
        "target_rps": rps,
        "sent": len(results),
        "achieved_rps": round(len(results) / elapsed, 2) if elapsed else None,
        "statuses": dict(sorted(statuses.items())),
        "success_rate": round(len(ok) / len(results), 4) if results else None,
        "latency_ms": {
            "p50": percentile(ok, 0.50),
            "p90": percentile(ok, 0.90),
            "p99": percentile(ok, 0.99),
            "max": max(ok) if ok else None,
        },
    }


def render(summary):
    latency = summary["latency_ms"]

    def ms(value):
        return "n/a" if value is None else f"{value:.0f} ms"

    statuses = ", ".join(
        f"{'network error' if code == 0 else code}: {count}" for code, count in summary["statuses"].items()
    )
    rate = "n/a" if summary["success_rate"] is None else f"{summary['success_rate'] * 100:.1f}%"
    return (
        f"Target {summary['target_rps']:g} req/s -> sent {summary['sent']} at {summary['achieved_rps']} req/s\n"
        f"  status codes: {statuses}\n"
        f"  success: {rate}\n"
        f"  latency (successful): p50 {ms(latency['p50'])}, p90 {ms(latency['p90'])}, "
        f"p99 {ms(latency['p99'])}, max {ms(latency['max'])}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description="RuztIQ /score load test (synthetic data only)")
    parser.add_argument("--endpoint", required=True, help="API base URL ending in /Prod (or the full /score URL)")
    parser.add_argument("--rps", type=float, default=10)
    parser.add_argument("--steps", help="comma-separated rates to run in turn, e.g. 5,10,20,30")
    parser.add_argument("--duration", type=float, default=60, help="seconds per rate")
    parser.add_argument("--customers", type=int, default=1000, help="size of the synthetic customer pool")
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--json", help="also write the results to this file")
    args = parser.parse_args(argv)

    key = os.environ.get("RUZTIQ_API_KEY", "")
    if not key:
        print("Set RUZTIQ_API_KEY to a dedicated test key.", file=sys.stderr)
        return 2
    url = args.endpoint.rstrip("/")
    if not url.endswith("/score"):
        url += "/score"
    if "sentineliq" in url or "production" in url:
        print("Refusing: this looks like a production endpoint.", file=sys.stderr)
        return 2

    rates = [float(r) for r in args.steps.split(",")] if args.steps else [args.rps]
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    print(f"Run {run_id}: {', '.join(f'{r:g}' for r in rates)} req/s for {args.duration:g}s each, "
          f"{args.customers} synthetic customers\n")

    summaries, index = [], 0
    for rate in rates:
        results, elapsed = run_step(url, key, rate, args.duration, run_id, args.customers, args.timeout, start_index=index)
        index += len(results)
        summary = summarise(rate, results, elapsed)
        summaries.append(summary)
        print(render(summary) + "\n")

    if args.json:
        with open(args.json, "w") as handle:
            json.dump({"run_id": run_id, "steps": summaries}, handle, indent=2)
        print(f"Wrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
