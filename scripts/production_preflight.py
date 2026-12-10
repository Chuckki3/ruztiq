#!/usr/bin/env python3
"""
Read-only production preflight for the RuztIQ upgrade.

Records what is live in the production stack before any change, saves the
currently deployed template and parameters for rollback, and prints a
summary that is safe to share (no account ID, ARNs, secret values or
customer data).

It cannot change AWS: every client is wrapped so that only describe_*,
get_* and list_* calls are possible.

    python3 scripts/production_preflight.py --rollback-dir ~/ruztiq-private/prod-rollback

The rollback directory holds the deployed template and parameter values
(the secret ARN among them). Keep it private; never commit it.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

STACK = "sentineliq"
REGION = "eu-west-1"
TABLES = ("Transactions", "CustomerProfiles", "FraudResults")
LAMBDA_CONCURRENCY_QUOTA = "L-B99A9384"
MIN_CONCURRENCY = 100
READ_ONLY_PREFIXES = ("describe_", "get_", "list_")
# Resource types SAM generates from AWS::Serverless::* resources.
SAM_GENERATED = (
    "AWS::IAM::Role",
    "AWS::Lambda::Permission",
    "AWS::ApiGateway::RestApi",
    "AWS::ApiGateway::Deployment",
    "AWS::ApiGateway::Stage",
)

ACCOUNT_ID = re.compile(r"\b\d{12}\b")
ARN = re.compile(r"arn:aws[a-z-]*:[^\s\"']+")


class NotReadOnly(RuntimeError):
    pass


class ReadOnlyClient:
    """Lets through only describe_*, get_* and list_* calls."""

    def __init__(self, client):
        self._client = client

    def __getattr__(self, name):
        if name == "get_paginator":
            return self._client.get_paginator
        if not name.startswith(READ_ONLY_PREFIXES):
            raise NotReadOnly(f"{name} is not a read-only call")
        return getattr(self._client, name)


def redact(text):
    text = ARN.sub("<arn>", str(text))
    return ACCOUNT_ID.sub("<account>", text)


# ----------------------------------------------------------------------
# Checks
# ----------------------------------------------------------------------


def stack_summary(cfn, stack=STACK):
    (described,) = cfn.describe_stacks(StackName=stack)["Stacks"]
    return {
        "status": described["StackStatus"],
        "last_updated": str(described.get("LastUpdatedTime") or described.get("CreationTime")),
        "parameters": {p["ParameterKey"]: p.get("ParameterValue", "") for p in described.get("Parameters", [])},
    }


def deployed_resources(cfn, stack=STACK):
    resources = {}
    for page in cfn.get_paginator("list_stack_resources").paginate(StackName=stack):
        for resource in page["StackResourceSummaries"]:
            resources[resource["LogicalResourceId"]] = {
                "type": resource["ResourceType"],
                "status": resource["ResourceStatus"],
            }
    return resources


def save_rollback(cfn, summary, rollback_dir, stack=STACK, now=None):
    now = now or datetime.now(timezone.utc)
    target = Path(rollback_dir).expanduser() / f"{stack}-{now.strftime('%Y%m%dT%H%M%SZ')}"
    target.mkdir(parents=True, exist_ok=False)
    os.chmod(target, 0o700)
    body = cfn.get_template(StackName=stack, TemplateStage="Original")["TemplateBody"]
    if not isinstance(body, str):
        body = json.dumps(body, indent=2, default=str)
    (target / "template.original").write_text(body)
    (target / "parameters.json").write_text(json.dumps(summary["parameters"], indent=2))
    for name in ("template.original", "parameters.json"):
        os.chmod(target / name, 0o600)
    return target


def table_checks(dynamodb, tables=TABLES):
    results = {}
    for name in tables:
        table = dynamodb.describe_table(TableName=name)["Table"]
        backups = dynamodb.describe_continuous_backups(TableName=name)["ContinuousBackupsDescription"]
        pitr = backups.get("PointInTimeRecoveryDescription", {})
        results[name] = {
            "status": table["TableStatus"],
            "items_approx": table.get("ItemCount", 0),
            "deletion_protection": bool(table.get("DeletionProtectionEnabled", False)),
            "pitr": pitr.get("PointInTimeRecoveryStatus", "DISABLED"),
            "earliest_restore": str(pitr.get("EarliestRestorableDateTime", "")),
        }
    return results


def lambda_capacity(lambda_client, quotas):
    settings = lambda_client.get_account_settings()["AccountLimit"]
    pending = []
    try:
        history = quotas.list_requested_service_quota_change_history_by_quota(
            ServiceCode="lambda", QuotaCode=LAMBDA_CONCURRENCY_QUOTA
        )["RequestedQuotas"]
        pending = [
            {"status": r["Status"], "desired": r["DesiredValue"]}
            for r in history
            if r["Status"] in ("PENDING", "CASE_OPENED")
        ]
    except Exception as error:  # quota history is informative only
        pending = [{"status": f"unavailable ({type(error).__name__})", "desired": None}]
    return {
        "limit": settings["ConcurrentExecutions"],
        "unreserved": settings["UnreservedConcurrentExecutions"],
        "pending_requests": pending,
    }


def alarm_names(cloudwatch, stack=STACK):
    names = []
    for page in cloudwatch.get_paginator("describe_alarms").paginate(AlarmNamePrefix=f"{stack}-"):
        names.extend(alarm["AlarmName"] for alarm in page["MetricAlarms"])
    return sorted(names)


def repo_resources(template_path):
    from tests.cfn_template import load_template

    template = load_template(Path(template_path).read_text())
    return {logical: body["Type"] for logical, body in template["Resources"].items()}


def compare(deployed, repo):
    """Predict the change set's shape from logical IDs (the change set itself is authoritative)."""
    would_add = sorted(name for name in repo if name not in deployed)
    would_remove = sorted(
        name
        for name, info in deployed.items()
        if name not in repo and info["type"] not in SAM_GENERATED
    )
    return {"would_add": would_add, "would_remove": would_remove}


def gates(summary, tables, capacity, plan):
    checks = [
        ("Stack is in a stable state", summary["status"].endswith("_COMPLETE") and "ROLLBACK" not in summary["status"]),
        ("Point-in-time recovery on all production tables", all(t["pitr"] == "ENABLED" for t in tables.values())),
        (f"Lambda concurrency limit >= {MIN_CONCURRENCY}", capacity["limit"] >= MIN_CONCURRENCY),
        ("No production resource would be removed (by logical ID)", not plan["would_remove"]),
    ]
    return checks


def render(summary, resources, tables, capacity, alarms, plan, checks, rollback_path):
    lines = ["# RuztIQ production preflight (read-only)", ""]
    lines.append(f"Stack `{STACK}`: **{summary['status']}**, last updated {summary['last_updated']}")
    lines.append(f"Parameters set: {', '.join(sorted(summary['parameters'])) or 'none'} (values not shown)")
    lines.append(f"Deployed resources: {len(resources)}")
    lines.append("")
    lines.append("| Table | Status | Items (approx.) | PITR | Earliest restore | Deletion protection |")
    lines.append("|---|---|---|---|---|---|")
    for name, t in tables.items():
        lines.append(
            f"| {name} | {t['status']} | {t['items_approx']} | {t['pitr']} | {t['earliest_restore'] or '-'} | {'on' if t['deletion_protection'] else 'off'} |"
        )
    lines.append("")
    lines.append(f"Lambda concurrency limit: {capacity['limit']} (unreserved {capacity['unreserved']})")
    for request in capacity["pending_requests"]:
        lines.append(f"Quota request: {request['status']} -> {request['desired']}")
    lines.append(f"Alarms: {', '.join(alarms) or 'none'}")
    lines.append("")
    lines.append(f"Upgrade would add (top-level): {', '.join(plan['would_add']) or 'nothing'}")
    lines.append(f"Upgrade would remove: {', '.join(plan['would_remove']) or 'nothing'}")
    lines.append("")
    lines.append("| Gate | Result |")
    lines.append("|---|---|")
    for label, ok in checks:
        lines.append(f"| {label} | {'PASS' if ok else 'NOT YET'} |")
    lines.append("")
    lines.append(f"Rollback copy saved locally: {'yes' if rollback_path else 'no'} (path not shown)")
    return redact("\n".join(lines))


def run(session, rollback_dir, template_path):
    def client(name):
        return ReadOnlyClient(session.client(name, region_name=REGION))

    cfn = client("cloudformation")
    summary = stack_summary(cfn)
    resources = deployed_resources(cfn)
    rollback_path = save_rollback(cfn, summary, rollback_dir)
    tables = table_checks(client("dynamodb"))
    capacity = lambda_capacity(client("lambda"), client("service-quotas"))
    alarms = alarm_names(client("cloudwatch"))
    plan = compare(resources, repo_resources(template_path))
    checks = gates(summary, tables, capacity, plan)
    print(render(summary, resources, tables, capacity, alarms, plan, checks, rollback_path))
    print(f"\n(Local only, do not paste) rollback copy: {rollback_path}", file=sys.stderr)
    return 0 if all(ok for _, ok in checks) else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rollback-dir", required=True, help="private local folder for the rollback copy")
    parser.add_argument("--template", default="infrastructure/template.yaml")
    args = parser.parse_args(argv)
    import boto3

    return run(boto3.session.Session(), args.rollback_dir, args.template)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.exit(main())
