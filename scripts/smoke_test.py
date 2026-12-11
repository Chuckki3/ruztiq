#!/usr/bin/env python3
"""
End-to-end smoke test through the real API, for staging or production.

    python3 scripts/smoke_test.py --env production

Issues a temporary key for the client "smoke-test", runs the checks below,
then revokes the key (always, even if a check fails). Uses synthetic
customers only (IDs from 990000000) and references starting "SMOKE-", so
no partner data is read or changed. Never prints a key, token or ARN.

Checks
  1. No token                                -> 401
  2. Wrong key                               -> 403
  3. Valid transaction with the smoke key    -> 200
  4. Same request again                      -> 200, identical body (nothing new written)
  5. Negative amount                         -> 400
  6. Feedback on the smoke transaction       -> 200
  7. Feedback on an unknown reference        -> 404
  8. Shared (legacy) token, same reference   -> 409: legacy token still
     accepted, and another client cannot read the smoke client's result
"""

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

STACKS = {"production": "sentineliq", "staging": "ruztiq-staging"}
REGION = "eu-west-1"
SMOKE_CLIENT = "smoke-test"
FIRST_SYNTHETIC_CUSTOMER = 990000000


def call(url, body, token=None, timeout=30):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def transaction(reference, customer_id, amount=1500):
    return {
        "transaction_reference": reference,
        "customer_id": customer_id,
        "amount": amount,
        "merchant_name": "Smoke Test Merchant",
        "merchant_category": "Testing",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Abuja, Nigeria",
        "ip_address": "198.51.100.10",
        "status": "APPROVED",
        "currency": "NGN",
        "transaction_time": datetime.now(timezone.utc).isoformat(),
    }


def run_checks(score_url, smoke_key, legacy_token, now=None, rng=random):
    now = now or datetime.now(timezone.utc)
    feedback_url = score_url.rsplit("/", 1)[0] + "/feedback"
    reference = f"SMOKE-{now.strftime('%Y%m%dT%H%M%S')}-{rng.randint(1000, 9999)}"
    customer = FIRST_SYNTHETIC_CUSTOMER + rng.randint(1, 9999)
    payload = transaction(reference, customer)
    results = []

    def check(label, expected, status, ok=None):
        passed = status == expected if ok is None else ok
        results.append((label, expected, status, passed))

    status, _ = call(score_url, payload)
    check("No token", 401, status)

    status, _ = call(score_url, payload, token="rzq_0000000000000000_wrong")
    check("Wrong key", 403, status)

    status, first = call(score_url, payload, token=smoke_key)
    check("Valid transaction (smoke key)", 200, status)

    status, second = call(score_url, payload, token=smoke_key)
    check("Same request again: identical", 200, status, ok=(status == 200 and second == first))

    status, _ = call(score_url, transaction(reference + "-NEG", customer, amount=-5), token=smoke_key)
    check("Negative amount", 400, status)

    status, _ = call(feedback_url, {"transaction_reference": reference, "outcome": "LEGITIMATE", "note": "smoke test"}, token=smoke_key)
    check("Feedback on own transaction", 200, status)

    status, _ = call(feedback_url, {"transaction_reference": reference + "-UNKNOWN", "outcome": "LEGITIMATE"}, token=smoke_key)
    check("Feedback on unknown reference", 404, status)

    if legacy_token is None:
        results.append(("Legacy token, other client's reference", 409, "skipped", True))
    else:
        status, _ = call(score_url, payload, token=legacy_token)
        check("Legacy token, other client's reference", 409, status)

    return reference, results


def render(env, reference, results):
    lines = [f"# RuztIQ smoke test ({env})", "", f"Reference: {reference}", "", "| Check | Expected | Got | Result |", "|---|---|---|---|"]
    for label, expected, got, passed in results:
        lines.append(f"| {label} | {expected} | {got} | {'PASS' if passed else 'FAIL'} |")
    passed = sum(1 for *_, ok in results if ok)
    lines += ["", f"{passed}/{len(results)} passed"]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env", choices=sorted(STACKS), required=True)
    parser.add_argument("--skip-legacy", action="store_true", help="skip check 8 (legacy token)")
    args = parser.parse_args(argv)

    import boto3

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from manage_api_clients import TABLES, create_key, revoke_key

    cfn = boto3.client("cloudformation", region_name=REGION)
    (stack,) = cfn.describe_stacks(StackName=STACKS[args.env])["Stacks"]
    outputs = {o["OutputKey"]: o["OutputValue"] for o in stack.get("Outputs", [])}
    parameters = {p["ParameterKey"]: p.get("ParameterValue") for p in stack.get("Parameters", [])}
    score_url = outputs["ApiEndpoint"]

    legacy_token = None
    if not args.skip_legacy:
        secret = boto3.client("secretsmanager", region_name=REGION).get_secret_value(
            SecretId=parameters["ApiAuthSecretArn"]
        )
        legacy_token = json.loads(secret["SecretString"])["token"]

    table = boto3.resource("dynamodb", region_name=REGION).Table(TABLES[args.env])
    key_id, smoke_key = create_key(table, SMOKE_CLIENT, note="temporary smoke-test key")
    try:
        time.sleep(2)
        reference, results = run_checks(score_url, smoke_key, legacy_token)
    finally:
        revoke_key(table, key_id)
        print(f"Temporary key {key_id} revoked.", file=sys.stderr)

    print(render(args.env, reference, results))
    return 0 if all(ok for *_, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
