#!/usr/bin/env python3
"""
Manage RuztIQ per-client API keys.

Needs boto3. On macOS with Homebrew Python, use a virtual environment
outside the repository (one-time setup):

    python3 -m venv ~/.venvs/ruztiq
    ~/.venvs/ruztiq/bin/pip install boto3==1.43.62

then run it with ~/.venvs/ruztiq/bin/python in place of python3 below.

Run from the repository root with AWS credentials for the target account:

    python3 scripts/manage_api_clients.py --env staging create --client hostcap
    python3 scripts/manage_api_clients.py --env staging list
    python3 scripts/manage_api_clients.py --env staging revoke --key-id 0123456789abcdef

A new key is printed ONCE. Only a SHA-256 hash of its secret part is stored,
so a lost key cannot be recovered: issue a new one and revoke the old one.

API Gateway caches authorizer decisions for up to 5 minutes, so a revoked
key can keep working for that long.
"""

import argparse
import hashlib
import re
import secrets
import sys
from datetime import datetime, timezone

import boto3
from botocore.exceptions import ClientError

TABLES = {
    "production": "ApiClients",
    "staging": "ApiClients-staging",
}

CLIENT_ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{1,40}")
KEY_ID_PATTERN = re.compile(r"[0-9a-f]{16}")
RESERVED_CLIENT_IDS = {"legacy", "anonymous", "unauthorized"}


def hash_secret(secret: str) -> str:
    """Must match src/lambda_function/authorizer.hash_client_secret."""
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def new_key():
    """Return (key_id, secret, full_key). 64-bit id, 256-bit secret."""
    key_id = secrets.token_hex(8)
    secret = secrets.token_urlsafe(32)
    return key_id, secret, f"rzq_{key_id}_{secret}"


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_key(table, client_id, note=""):
    if not CLIENT_ID_PATTERN.fullmatch(client_id) or client_id in RESERVED_CLIENT_IDS:
        raise ValueError(
            "client id must be 2-41 lowercase letters, digits or hyphens, "
            f"starting with a letter or digit, and not one of {sorted(RESERVED_CLIENT_IDS)}"
        )

    key_id, secret, full_key = new_key()
    item = {
        "key_id": key_id,
        "client_id": client_id,
        "secret_hash": hash_secret(secret),
        "status": "active",
        "created_at": _now(),
    }
    if note:
        item["note"] = note[:200]

    table.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(key_id)",
    )
    return key_id, full_key


def list_keys(table):
    items, kwargs = [], {}
    while True:
        response = table.scan(**kwargs)
        items.extend(response.get("Items", []))
        if "LastEvaluatedKey" not in response:
            break
        kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
    return sorted(
        (
            {
                key: item.get(key, "")
                for key in ("client_id", "key_id", "status", "created_at", "revoked_at", "note")
            }
            for item in items
        ),
        key=lambda row: (row["client_id"], row["created_at"]),
    )


def revoke_key(table, key_id):
    if not KEY_ID_PATTERN.fullmatch(key_id):
        raise ValueError("key id must be 16 lowercase hex characters")
    table.update_item(
        Key={"key_id": key_id},
        UpdateExpression="SET #s = :revoked, revoked_at = :now",
        ConditionExpression="attribute_exists(key_id)",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":revoked": "revoked", ":now": _now()},
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env", choices=sorted(TABLES), required=True)
    parser.add_argument("--region", default="eu-west-1")
    commands = parser.add_subparsers(dest="command", required=True)

    create = commands.add_parser("create", help="issue a new key for a client")
    create.add_argument("--client", required=True, help="client id, e.g. hostcap")
    create.add_argument("--note", default="", help="optional label, e.g. 'pilot key'")

    commands.add_parser("list", help="list keys (never shows secrets)")

    revoke = commands.add_parser("revoke", help="revoke a key")
    revoke.add_argument("--key-id", required=True)

    args = parser.parse_args(argv)
    table = boto3.resource("dynamodb", region_name=args.region).Table(TABLES[args.env])

    try:
        if args.command == "create":
            key_id, full_key = create_key(table, args.client, args.note)
            print(f"Created key {key_id} for client '{args.client}' in {args.env}.")
            print("Copy this key now. It is shown only once and cannot be recovered:\n")
            print(f"    {full_key}\n")
            print("Callers send it as:  Authorization: Bearer <key>")
        elif args.command == "list":
            rows = list_keys(table)
            if not rows:
                print("No keys.")
            for row in rows:
                line = f"{row['client_id']:<20} {row['key_id']}  {row['status']:<8} created {row['created_at']}"
                if row["revoked_at"]:
                    line += f"  revoked {row['revoked_at']}"
                if row["note"]:
                    line += f"  ({row['note']})"
                print(line)
        elif args.command == "revoke":
            revoke_key(table, args.key_id)
            print(f"Revoked {args.key_id}. Cached authorizations can last up to 5 minutes.")
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if code == "ConditionalCheckFailedException" and args.command == "revoke":
            print(f"Error: no key with id {args.key_id}", file=sys.stderr)
        else:
            print(f"AWS error: {code}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
