#!/usr/bin/env python3
"""
Measure RuztIQ's decisions against reported outcomes (pilot step P5).

Partners report outcomes with POST /feedback. This report compares those
outcomes with what RuztIQ decided at scoring time:

    actual fraud  = CONFIRMED_FRAUD or CHARGEBACK
    actual legit  = LEGITIMATE

for two policies a partner might adopt:

    flagged = REVIEW or DECLINE   (send for review or block)
    blocked = DECLINE only

and reports, for each policy:

    catch rate (recall)  share of actual fraud that RuztIQ flagged/blocked
    precision            share of flagged/blocked transactions that were fraud
    false-positive rate  share of legitimate transactions flagged/blocked

Transactions without feedback are excluded unless
--unlabelled-as-legitimate is given (a common shadow-pilot assumption once
the partner's chargeback window has passed).

Run from the repository root with AWS credentials (see
scripts/manage_api_clients.py for the one-time virtual environment):

    ~/.venvs/ruztiq/bin/python scripts/accuracy_report.py --env staging
    ~/.venvs/ruztiq/bin/python scripts/accuracy_report.py --env staging --client hostcap --since 2026-12-01
"""

import argparse
import csv
import sys
from datetime import datetime, timezone

import boto3

TABLES = {"production": "FraudResults", "staging": "FraudResults-staging"}
FRAUD_OUTCOMES = {"CONFIRMED_FRAUD", "CHARGEBACK"}
LEGIT_OUTCOMES = {"LEGITIMATE"}
POLICIES = {
    "flagged (REVIEW or DECLINE)": {"REVIEW", "DECLINE"},
    "blocked (DECLINE)": {"DECLINE"},
}
FIELDS = (
    "transaction_reference",
    "client_id",
    "decision",
    "risk_score",
    "evaluated_at",
    "feedback_outcome",
)


def _ratio(numerator, denominator):
    return None if denominator == 0 else numerator / denominator


def _parse_time(value):
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def compute_report(items, client=None, since=None, unlabelled_as_legitimate=False):
    """Pure computation over fraud-result items (plain dicts)."""
    selected, unlabelled = [], 0
    for item in items:
        owner = item.get("client_id") or "legacy"
        if client and owner != client:
            continue
        if since:
            evaluated = _parse_time(item.get("evaluated_at"))
            if evaluated is None or evaluated < since:
                continue
        outcome = item.get("feedback_outcome")
        if outcome in FRAUD_OUTCOMES:
            actual = True
        elif outcome in LEGIT_OUTCOMES:
            actual = False
        elif unlabelled_as_legitimate:
            actual = False
            unlabelled += 1
        else:
            unlabelled += 1
            continue
        selected.append((str(item.get("decision", "")).upper(), actual))

    fraud = sum(1 for _, actual in selected if actual)
    report = {
        "evaluated": len(selected),
        "actual_fraud": fraud,
        "actual_legitimate": len(selected) - fraud,
        "unlabelled": unlabelled,
        "unlabelled_counted_as_legitimate": unlabelled_as_legitimate,
        "policies": {},
    }
    for name, positive in POLICIES.items():
        tp = sum(1 for decision, actual in selected if decision in positive and actual)
        fp = sum(1 for decision, actual in selected if decision in positive and not actual)
        fn = sum(1 for decision, actual in selected if decision not in positive and actual)
        tn = sum(1 for decision, actual in selected if decision not in positive and not actual)
        report["policies"][name] = {
            "true_positive": tp,
            "false_positive": fp,
            "false_negative": fn,
            "true_negative": tn,
            "catch_rate": _ratio(tp, tp + fn),
            "precision": _ratio(tp, tp + fp),
            "false_positive_rate": _ratio(fp, fp + tn),
        }
    return report


def _pct(value):
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render(report, title):
    lines = [title, "=" * len(title)]
    lines.append(
        f"Transactions with an outcome: {report['evaluated']} "
        f"({report['actual_fraud']} fraud, {report['actual_legitimate']} legitimate)"
    )
    if report["unlabelled_counted_as_legitimate"]:
        lines.append(f"  of which {report['unlabelled']} had no feedback and were counted as legitimate")
    else:
        lines.append(f"Without feedback (excluded): {report['unlabelled']}")
    if report["evaluated"] == 0:
        lines.append("\nNo outcomes yet: ask the partner to report outcomes with POST /feedback.")
        return "\n".join(lines)
    for name, m in report["policies"].items():
        lines += [
            "",
            f"If RuztIQ's {name} decisions had been acted on:",
            f"  catch rate (fraud caught)      {_pct(m['catch_rate'])}   ({m['true_positive']} of {m['true_positive'] + m['false_negative']} fraud)",
            f"  precision (flags that were fraud) {_pct(m['precision'])}   ({m['true_positive']} of {m['true_positive'] + m['false_positive']} flagged)",
            f"  false-positive rate            {_pct(m['false_positive_rate'])}   ({m['false_positive']} of {m['false_positive'] + m['true_negative']} legitimate)",
        ]
    if report["evaluated"] < 30:
        lines.append(
            f"\nNote: only {report['evaluated']} outcomes; treat these figures as early indications."
        )
    return "\n".join(lines)


def scan_results(table):
    names = {f"#f{i}": field for i, field in enumerate(FIELDS)}
    kwargs = {
        "ProjectionExpression": ", ".join(names),
        "ExpressionAttributeNames": names,
    }
    while True:
        response = table.scan(**kwargs)
        yield from response.get("Items", [])
        if "LastEvaluatedKey" not in response:
            return
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]


def main(argv=None):
    parser = argparse.ArgumentParser(description="RuztIQ accuracy report from partner feedback")
    parser.add_argument("--env", choices=sorted(TABLES), required=True)
    parser.add_argument("--region", default="eu-west-1")
    parser.add_argument("--client", help="only this client id")
    parser.add_argument("--since", help="only transactions scored on or after this date, e.g. 2026-12-01")
    parser.add_argument("--unlabelled-as-legitimate", action="store_true")
    parser.add_argument("--csv", help="also write per-transaction rows to this file")
    args = parser.parse_args(argv)

    since = _parse_time(args.since) if args.since else None
    if args.since and since is None:
        print("Error: --since must be a date such as 2026-12-01", file=sys.stderr)
        return 2

    table = boto3.resource("dynamodb", region_name=args.region).Table(TABLES[args.env])
    items = list(scan_results(table))

    report = compute_report(items, args.client, since, args.unlabelled_as_legitimate)
    scope = f"{args.env}" + (f", client {args.client}" if args.client else "") + (f", since {args.since}" if args.since else "")
    print(render(report, f"RuztIQ accuracy report ({scope})"))

    if args.csv:
        with open(args.csv, "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            for item in items:
                if args.client and (item.get("client_id") or "legacy") != args.client:
                    continue
                writer.writerow({field: item.get(field, "") for field in FIELDS})
        print(f"\nWrote {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
