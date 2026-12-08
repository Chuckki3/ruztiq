#!/usr/bin/env python3
"""
RuztIQ recovery drill (pilot step P7): prove a DynamoDB table can be
restored from point-in-time recovery (PITR), and measure how long it takes.

For a staging table it:

  1. checks PITR is enabled and reads the restorable window,
  2. restores the table, as of the chosen time, into a NEW scratch table
     (<source>-drill-<UTC timestamp>); the source table is only read,
  3. waits for the scratch table to become ACTIVE and times it,
  4. compares item counts and every key between source and copy,
  5. deletes the scratch table (unless --keep).

Staging only: the script refuses any table that is not a "-staging" table,
and only ever deletes tables it created (names containing "-drill-").

Run with AWS credentials (see scripts/manage_api_clients.py for the
virtual environment):

    ~/.venvs/ruztiq/bin/python scripts/recovery_drill.py --table FraudResults-staging
"""

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

import boto3

STAGING_SUFFIX = "-staging"
DRILL_MARKER = "-drill-"
TABLE_KEYS = {
    "FraudResults": ["transaction_reference"],
    "Transactions": ["customer_id", "transaction_key"],
    "CustomerProfiles": ["customer_id"],
    "ApiClients": ["key_id"],
}


class DrillError(Exception):
    pass


def check_source(name):
    if not name.endswith(STAGING_SUFFIX):
        raise DrillError(
            f"refusing '{name}': the drill only restores '-staging' tables. "
            "Production recovery follows docs/RECOVERY_RUNBOOK.md with its own approval."
        )
    base = name[: -len(STAGING_SUFFIX)]
    if base not in TABLE_KEYS:
        raise DrillError(f"unknown RuztIQ table '{name}'")
    return TABLE_KEYS[base]


def drill_table_name(source, now):
    return f"{source}{DRILL_MARKER}{now.strftime('%Y%m%dT%H%M%S')}"


def restorable_window(client, table):
    description = client.describe_continuous_backups(TableName=table)["ContinuousBackupsDescription"]
    pitr = description.get("PointInTimeRecoveryDescription", {})
    if pitr.get("PointInTimeRecoveryStatus") != "ENABLED":
        raise DrillError(f"point-in-time recovery is not enabled on {table}")
    return pitr.get("EarliestRestorableDateTime"), pitr.get("LatestRestorableDateTime")


def wait_active(client, table, timeout_seconds, poll_seconds, clock=time.monotonic, sleep=time.sleep):
    started = clock()
    while True:
        status = client.describe_table(TableName=table)["Table"]["TableStatus"]
        if status == "ACTIVE":
            return clock() - started
        if clock() - started > timeout_seconds:
            raise DrillError(f"{table} not ACTIVE after {timeout_seconds}s (status {status})")
        sleep(poll_seconds)


def all_keys(client, table, key_names):
    names = {f"#k{i}": key for i, key in enumerate(key_names)}
    kwargs = {
        "TableName": table,
        "ProjectionExpression": ", ".join(names),
        "ExpressionAttributeNames": names,
        "ConsistentRead": True,
    }
    keys = set()
    while True:
        page = client.scan(**kwargs)
        for item in page.get("Items", []):
            keys.add(tuple(sorted((name, str(value)) for name, value in item.items())))
        if "LastEvaluatedKey" not in page:
            return keys
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def run_drill(client, source, restore_to=None, keep=False, timeout_seconds=3600,
              poll_seconds=15, now=None, log=print, sleep=time.sleep, clock=time.monotonic):
    """Run the drill; returns a result dict. Raises DrillError on failure."""
    key_names = check_source(source)
    now = now or datetime.now(timezone.utc)
    earliest, latest = restorable_window(client, source)
    log(f"Source:            {source}")
    log(f"Restorable window: {earliest} .. {latest}")

    target = drill_table_name(source, now)
    request = {
        "SourceTableName": source,
        "TargetTableName": target,
        "BillingModeOverride": "PAY_PER_REQUEST",
    }
    if restore_to:
        request["RestoreDateTime"] = restore_to
        log(f"Restoring as of:   {restore_to.isoformat()}")
    else:
        request["UseLatestRestorableTime"] = True
        log("Restoring as of:   latest restorable time")

    # Snapshot the source keys before restoring so the comparison is fair:
    # anything written after the restore point is reported, not hidden.
    source_keys = all_keys(client, source, key_names)

    log(f"Restoring into:    {target}")
    started = clock()
    # If this call fails nothing was created, so there is nothing to clean
    # up and the original error is reported unchanged.
    client.restore_table_to_point_in_time(**request)
    try:
        restore_seconds = wait_active(client, target, timeout_seconds, poll_seconds, clock=clock, sleep=sleep)
        restored_keys = all_keys(client, target, key_names)
        missing = source_keys - restored_keys
        extra = restored_keys - source_keys
        result = {
            "source": source,
            "target": target,
            "restore_seconds": round(restore_seconds, 1),
            "total_seconds": round(clock() - started, 1),
            "source_items": len(source_keys),
            "restored_items": len(restored_keys),
            "missing_in_copy": len(missing),
            "only_in_copy": len(extra),
            "kept": keep,
        }
        log(f"ACTIVE after:      {result['restore_seconds']} s")
        log(f"Items:             source {len(source_keys)}, copy {len(restored_keys)}")
        log(f"Missing in copy:   {len(missing)} (written after the restore point, or lost)")
        log(f"Only in copy:      {len(extra)} (deleted from the source after the restore point)")
        # Pass only if the copy holds exactly the source's items. Run the
        # drill when nothing is writing to the table: items written within
        # the last few minutes may be after the latest restorable time.
        result["passed"] = len(restored_keys) > 0 and not missing and not extra
        if missing:
            log("Note: missing items usually mean writes after the restore point; re-run when the table is idle.")
        return result
    finally:
        if not keep:
            if DRILL_MARKER not in target:  # never delete anything the drill did not create
                raise DrillError(f"refusing to delete {target}")
            log(f"Deleting scratch:  {target}")
            client.delete_table(TableName=target)


def main(argv=None):
    parser = argparse.ArgumentParser(description="RuztIQ point-in-time recovery drill (staging only)")
    parser.add_argument("--table", required=True, help="e.g. FraudResults-staging")
    parser.add_argument("--region", default="eu-west-1")
    parser.add_argument("--minutes-ago", type=int, help="restore as of N minutes ago (default: latest)")
    parser.add_argument("--keep", action="store_true", help="keep the scratch table for inspection")
    parser.add_argument("--timeout-minutes", type=int, default=60)
    args = parser.parse_args(argv)

    restore_to = None
    if args.minutes_ago is not None:
        restore_to = datetime.now(timezone.utc) - timedelta(minutes=args.minutes_ago)

    client = boto3.client("dynamodb", region_name=args.region)
    try:
        result = run_drill(
            client,
            args.table,
            restore_to=restore_to,
            keep=args.keep,
            timeout_seconds=args.timeout_minutes * 60,
        )
    except DrillError as exc:
        print(f"Drill failed: {exc}", file=sys.stderr)
        return 1

    print("\nRESULT:", "PASSED" if result["passed"] else "FAILED")
    print(f"Restore time (RTO evidence): {result['restore_seconds']} s for {result['restored_items']} items")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
