#!/usr/bin/env python3
"""
Block unsafe CloudFormation change sets before they are executed.

Reads `aws cloudformation describe-change-set` JSON (file or stdin) and
fails (exit 1) unless every change is one of:

  * Add                                  any resource
  * Modify with Replacement "False"      any resource
  * Modify with Replacement "Conditional" only AWS::Lambda::Permission
                                          (SAM's API permissions report this
                                          on every API change; the function
                                          they point at is not replaced)
  * Remove                               only AWS::ApiGateway::Deployment
                                          (SAM replaces the API snapshot
                                          whenever routes change; it holds
                                          no data)

Everything else, above all any replacement or removal of a table, a
function, a role, the alarm topic or its email subscription, stops the
deploy for a human to review.

    aws cloudformation describe-change-set --change-set-name "$ARN" > cs.json
    python3 scripts/check_changeset.py cs.json
"""

import json
import sys

CONDITIONAL_OK = {"AWS::Lambda::Permission"}
REMOVE_OK = {"AWS::ApiGateway::Deployment"}


def review(change_set):
    """Return (allowed_rows, blocked_rows); each row describes one change."""
    allowed, blocked = [], []
    for change in change_set.get("Changes", []):
        resource = change.get("ResourceChange", {})
        action = resource.get("Action", "?")
        kind = resource.get("ResourceType", "?")
        replacement = resource.get("Replacement") or "N/A"
        row = {
            "action": action,
            "logical_id": resource.get("LogicalResourceId", "?"),
            "type": kind,
            "replacement": replacement,
        }
        if action == "Add":
            ok = True
        elif action == "Modify":
            ok = replacement == "False" or (replacement == "Conditional" and kind in CONDITIONAL_OK)
        elif action in ("Remove", "Delete"):
            ok = kind in REMOVE_OK
        else:  # Import, Dynamic, anything new: let a human look
            ok = False
        (allowed if ok else blocked).append(row)
    return allowed, blocked


def render(allowed, blocked):
    lines = ["| Result | Action | Resource | Type | Replacement |", "|---|---|---|---|---|"]
    for verdict, rows in (("BLOCKED", blocked), ("ok", allowed)):
        for row in rows:
            lines.append(
                f"| {verdict} | {row['action']} | {row['logical_id']} | {row['type']} | {row['replacement']} |"
            )
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    text = open(argv[0]).read() if argv else sys.stdin.read()
    change_set = json.loads(text)

    allowed, blocked = review(change_set)
    print(render(allowed, blocked))
    if blocked:
        print(f"\nBLOCKED: {len(blocked)} change(s) need a human review; nothing was deployed.")
        return 1
    print(f"\nSafe to execute: {len(allowed)} change(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
