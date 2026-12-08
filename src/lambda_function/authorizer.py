
import hashlib
import hmac
import json
import logging
import os
import re

import boto3
from botocore.exceptions import BotoCoreError, ClientError


logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

secrets_manager = boto3.client(
    "secretsmanager",
    region_name=os.environ.get("AWS_REGION", "eu-west-1"),
)

SECRET_NAME = os.environ.get(
    "API_AUTH_SECRET_NAME",
    "sentineliq/api/auth",
)

# Per-client API keys live in this table (key_id -> client, hash, status).
API_CLIENTS_TABLE = os.environ.get("API_CLIENTS_TABLE", "")

# The single shared token in Secrets Manager. Kept for backward
# compatibility; switch off once every caller has a per-client key.
ALLOW_LEGACY_TOKEN = (
    os.environ.get("ALLOW_LEGACY_TOKEN", "true").strip().lower() == "true"
)

# Client identity reported for callers using the legacy shared token.
LEGACY_CLIENT_ID = "legacy"

# rzq_<16 hex key id>_<32-64 url-safe secret characters>
CLIENT_KEY_PATTERN = re.compile(
    r"rzq_(?P<key_id>[0-9a-f]{16})_(?P<secret>[A-Za-z0-9_-]{32,64})"
)

_api_clients_table = None


def _clients_table():
    """Lazily create the DynamoDB table handle (one per container)."""
    global _api_clients_table
    if _api_clients_table is None:
        _api_clients_table = boto3.resource(
            "dynamodb",
            region_name=os.environ.get("AWS_REGION", "eu-west-1"),
        ).Table(API_CLIENTS_TABLE)
    return _api_clients_table


def hash_client_secret(secret: str) -> str:
    """
    SHA-256 of a client key's secret part.

    Keys carry at least 192 bits of randomness, so a fast hash is
    appropriate (as for other high-entropy API keys); only the hash
    is stored.
    """
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def _deny_policy(principal_id: str, method_arn: str) -> dict:
    """Return an API Gateway IAM Deny policy."""
    return {
        "principalId": principal_id,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Action": "execute-api:Invoke",
                    "Effect": "Deny",
                    "Resource": method_arn,
                }
            ],
        },
    }


def _stage_wildcard_arn(method_arn: str) -> str:
    """
    Widen a method ARN to every route of the same API stage.

    API Gateway caches the authorizer's decision per Authorization value
    and reuses it for any route. An Allow scoped to one method
    (POST /score) would then wrongly deny the same key on POST /feedback
    for the cache lifetime.

    arn:aws:execute-api:<region>:<account>:<api id>/<stage>/<verb>/<path>
      -> arn:aws:execute-api:<region>:<account>:<api id>/<stage>/*/*
    """
    parts = method_arn.split("/", 2)
    if len(parts) < 2 or not parts[0].startswith("arn:"):
        return method_arn
    return f"{parts[0]}/{parts[1]}/*/*"


def _allow_policy(
    principal_id: str,
    method_arn: str,
    context: dict | None = None,
) -> dict:
    """Return an API Gateway IAM Allow policy for every route of the stage."""
    policy = {
        "principalId": principal_id,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Action": "execute-api:Invoke",
                    "Effect": "Allow",
                    "Resource": _stage_wildcard_arn(method_arn),
                }
            ],
        },
    }
    if context:
        # Passed to the backend as requestContext.authorizer.
        policy["context"] = context
    return policy


def _get_api_token() -> str:
    """Retrieve the expected API credential from Secrets Manager."""
    response = secrets_manager.get_secret_value(
        SecretId=SECRET_NAME
    )

    secret_string = response.get("SecretString")

    if not secret_string:
        raise ValueError("API authentication secret has no SecretString.")

    secret = json.loads(secret_string)
    token = secret.get("token")

    if not isinstance(token, str) or not token:
        raise ValueError(
            "API authentication secret does not contain a valid token."
        )

    return token


def _extract_bearer_token(event: dict) -> str | None:
    """Extract a Bearer token from the Authorization header."""
    headers = event.get("headers") or {}

    authorization = None

    for name, value in headers.items():
        if name.lower() == "authorization":
            authorization = value
            break

    if not authorization or not isinstance(authorization, str):
        return None

    parts = authorization.strip().split(None, 1)

    if len(parts) != 2:
        return None

    scheme, token = parts

    if scheme.lower() != "bearer" or not token:
        return None

    return token.strip()


def _authenticate_client_key(key_id: str, secret: str) -> dict | None:
    """
    Validate a per-client key. Returns the client record or None.

    The record must exist, be active, and match the secret's hash.
    """
    response = _clients_table().get_item(
        Key={"key_id": key_id},
        ConsistentRead=True,
    )
    record = response.get("Item")

    if not record or record.get("status") != "active":
        return None

    expected_hash = str(record.get("secret_hash", ""))
    if not hmac.compare_digest(hash_client_secret(secret), expected_hash):
        return None

    return record


def lambda_handler(event, context):
    """
    AWS Lambda REQUEST authorizer for the RuztIQ API.

    Expected request header:

        Authorization: Bearer <token>

    Two kinds of token are accepted:

    * A per-client API key, ``rzq_<key_id>_<secret>``, validated against
      the hashed record in the ApiClients table. The client is passed to
      the backend as requestContext.authorizer.client_id.
    * The legacy shared token from Secrets Manager, while
      ALLOW_LEGACY_TOKEN is "true". Reported as client "legacy".
    """
    method_arn = event.get("methodArn", "*")

    supplied_token = _extract_bearer_token(event)

    if not supplied_token:
        logger.warning("Authorization header missing or malformed.")
        return _deny_policy("anonymous", method_arn)

    client_key = CLIENT_KEY_PATTERN.fullmatch(supplied_token)

    if client_key and API_CLIENTS_TABLE:
        key_id = client_key.group("key_id")
        try:
            record = _authenticate_client_key(
                key_id,
                client_key.group("secret"),
            )
        except (ClientError, BotoCoreError):
            logger.exception("Unable to look up API client key.")
            return _deny_policy("authentication-error", method_arn)

        if record is None:
            logger.warning("API client key rejected | KeyId=%s", key_id)
            return _deny_policy("unauthorized", method_arn)

        client_id = str(record["client_id"])
        logger.info(
            "API authentication successful | Client=%s | KeyId=%s",
            client_id,
            key_id,
        )
        return _allow_policy(
            client_id,
            method_arn,
            {"client_id": client_id, "key_id": key_id},
        )

    if not ALLOW_LEGACY_TOKEN:
        logger.warning("Legacy shared token rejected: disabled.")
        return _deny_policy("unauthorized", method_arn)

    try:
        expected_token = _get_api_token()
    except (ClientError, BotoCoreError, ValueError, json.JSONDecodeError):
        logger.exception("Unable to retrieve API authentication credential.")
        return _deny_policy("authentication-error", method_arn)

    if not hmac.compare_digest(supplied_token, expected_token):
        logger.warning("API authentication failed.")
        return _deny_policy("unauthorized", method_arn)

    logger.info("API authentication successful | Client=legacy")
    return _allow_policy(
        "ruztiq-client",
        method_arn,
        {"client_id": LEGACY_CLIENT_ID},
    )
