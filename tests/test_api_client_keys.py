"""
Per-client API keys (pilot step P3): the admin script, the authorizer and
the client attribution that flows from it, against an emulated DynamoDB.
"""

import json
from unittest.mock import patch

import boto3
import pytest

moto = pytest.importorskip("moto")

from scripts import manage_api_clients as admin  # noqa: E402
from src.lambda_function import authorizer  # noqa: E402

METHOD_ARN = "arn:aws:execute-api:eu-west-1:123456789012:abcdef1234/Prod/POST/score"


@pytest.fixture
def clients_table(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_REGION": "eu-west-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)

    with moto.mock_aws():
        from tests.cfn_template import Resolver, load_template

        definition = next(
            d for d in Resolver(load_template()).table_definitions()
            if d["TableName"] == "ApiClients"
        )
        boto3.client("dynamodb", region_name="eu-west-1").create_table(**definition)

        monkeypatch.setattr(authorizer, "API_CLIENTS_TABLE", "ApiClients")
        monkeypatch.setattr(authorizer, "_api_clients_table", None)
        monkeypatch.setattr(authorizer, "ALLOW_LEGACY_TOKEN", True)
        yield boto3.resource("dynamodb", region_name="eu-west-1").Table("ApiClients")


def authorize(token):
    return authorizer.lambda_handler(
        {"headers": {"Authorization": f"Bearer {token}"}, "methodArn": METHOD_ARN},
        None,
    )


def effect(policy):
    return policy["policyDocument"]["Statement"][0]["Effect"]


# ----------------------------------------------------------------------
# Issuing keys
# ----------------------------------------------------------------------


def test_created_key_has_expected_format_and_only_its_hash_is_stored(clients_table):
    key_id, full_key = admin.create_key(clients_table, "hostcap", "pilot")

    assert authorizer.CLIENT_KEY_PATTERN.fullmatch(full_key)
    secret = full_key.split("_", 2)[2]

    item = clients_table.get_item(Key={"key_id": key_id})["Item"]
    assert item["client_id"] == "hostcap"
    assert item["status"] == "active"
    assert item["note"] == "pilot"
    assert item["secret_hash"] == authorizer.hash_client_secret(secret)
    assert secret not in json.dumps(item)


def test_hash_functions_agree():
    assert admin.hash_secret("abc") == authorizer.hash_client_secret("abc")


@pytest.mark.parametrize(
    "client_id", ["legacy", "Hostcap", "a", "has space", "-lead", "x" * 42]
)
def test_invalid_client_ids_are_refused(clients_table, client_id):
    with pytest.raises(ValueError):
        admin.create_key(clients_table, client_id)


def test_list_never_exposes_secrets(clients_table):
    admin.create_key(clients_table, "hostcap")
    admin.create_key(clients_table, "lasercards")

    rows = admin.list_keys(clients_table)

    assert [row["client_id"] for row in rows] == ["hostcap", "lasercards"]
    assert all("secret_hash" not in row for row in rows)


def test_cli_create_prints_the_key_once(clients_table, capsys):
    with patch.object(admin.boto3, "resource", return_value=boto3.resource("dynamodb", region_name="eu-west-1")):
        assert admin.main(["--env", "production", "create", "--client", "hostcap"]) == 0
    output = capsys.readouterr().out
    assert output.count("rzq_") == 1


def test_cli_revoke_unknown_key_fails_cleanly(clients_table, capsys):
    with patch.object(admin.boto3, "resource", return_value=boto3.resource("dynamodb", region_name="eu-west-1")):
        assert admin.main(["--env", "production", "revoke", "--key-id", "0" * 16]) == 1
    assert "no key with id" in capsys.readouterr().err


# ----------------------------------------------------------------------
# Authorizer
# ----------------------------------------------------------------------


def test_valid_client_key_is_allowed_with_client_context(clients_table):
    key_id, full_key = admin.create_key(clients_table, "hostcap")

    policy = authorize(full_key)

    assert effect(policy) == "Allow"
    assert policy["principalId"] == "hostcap"
    assert policy["context"] == {"client_id": "hostcap", "key_id": key_id}


def test_revoked_key_is_denied(clients_table):
    key_id, full_key = admin.create_key(clients_table, "hostcap")
    admin.revoke_key(clients_table, key_id)

    assert effect(authorize(full_key)) == "Deny"
    item = clients_table.get_item(Key={"key_id": key_id})["Item"]
    assert item["status"] == "revoked" and item["revoked_at"]


def test_wrong_secret_for_a_real_key_id_is_denied(clients_table):
    key_id, _ = admin.create_key(clients_table, "hostcap")

    assert effect(authorize(f"rzq_{key_id}_{'A' * 43}")) == "Deny"


def test_unknown_key_id_is_denied(clients_table):
    assert effect(authorize(f"rzq_{'f' * 16}_{'A' * 43}")) == "Deny"


def test_one_clients_key_never_authorizes_as_another(clients_table):
    _, hostcap_key = admin.create_key(clients_table, "hostcap")
    _, other_key = admin.create_key(clients_table, "lasercards")

    assert authorize(hostcap_key)["context"]["client_id"] == "hostcap"
    assert authorize(other_key)["context"]["client_id"] == "lasercards"


def test_rotation_keeps_both_keys_valid_until_the_old_one_is_revoked(clients_table):
    old_id, old_key = admin.create_key(clients_table, "hostcap")
    _, new_key = admin.create_key(clients_table, "hostcap")

    assert effect(authorize(old_key)) == effect(authorize(new_key)) == "Allow"
    admin.revoke_key(clients_table, old_id)
    assert effect(authorize(old_key)) == "Deny"
    assert effect(authorize(new_key)) == "Allow"


def test_lookup_failure_denies(clients_table, monkeypatch):
    _, full_key = admin.create_key(clients_table, "hostcap")
    monkeypatch.setattr(authorizer, "API_CLIENTS_TABLE", "DoesNotExist")
    monkeypatch.setattr(authorizer, "_api_clients_table", None)

    policy = authorize(full_key)

    assert effect(policy) == "Deny"
    assert policy["principalId"] == "authentication-error"


@patch("src.lambda_function.authorizer._get_api_token", return_value="shared-token")
def test_legacy_token_still_works_and_is_attributed(mock_token, clients_table):
    policy = authorize("shared-token")

    assert effect(policy) == "Allow"
    assert policy["context"] == {"client_id": "legacy"}


@patch("src.lambda_function.authorizer._get_api_token", return_value="shared-token")
def test_legacy_token_can_be_switched_off(mock_token, clients_table, monkeypatch):
    _, full_key = admin.create_key(clients_table, "hostcap")
    monkeypatch.setattr(authorizer, "ALLOW_LEGACY_TOKEN", False)

    assert effect(authorize("shared-token")) == "Deny"
    mock_token.assert_not_called()
    assert effect(authorize(full_key)) == "Allow"


@patch("src.lambda_function.authorizer._get_api_token", return_value="shared-token")
def test_client_keys_never_fall_through_to_the_legacy_check(mock_token, clients_table):
    """A well-formed but invalid client key is denied, not tried as legacy."""
    assert effect(authorize(f"rzq_{'a' * 16}_{'B' * 43}")) == "Deny"
    mock_token.assert_not_called()


# ----------------------------------------------------------------------
# Attribution and cross-client protection, end to end
# ----------------------------------------------------------------------


@pytest.fixture
def full_stack(clients_table):
    """All RuztIQ tables (emulated) plus the router, with metrics stubbed."""
    from tests.cfn_template import Resolver, load_template

    client = boto3.client("dynamodb", region_name="eu-west-1")
    for definition in Resolver(load_template()).table_definitions():
        if definition["TableName"] != "ApiClients":
            client.create_table(**definition)

    with patch("src.services.pipeline_service.MetricsService"), patch(
        "src.repositories.fraud_repository.MetricsService"
    ), patch("src.services.request_router.MetricsService"):
        from src.services.request_router import RequestRouter

        yield client, RequestRouter()


def score(router, client_id, reference="TXN-CLIENT-1", customer_id=1001):
    body = {
        "transaction_reference": reference,
        "customer_id": customer_id,
        "amount": 2500,
        "merchant_name": "Shop",
        "merchant_category": "Groceries",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Abuja",
        "ip_address": "102.89.1.10",
        "status": "APPROVED",
    }
    event = {"body": json.dumps(body)}
    if client_id:
        event["requestContext"] = {"authorizer": {"client_id": client_id}}
    return router.handle(event)


def test_records_are_attributed_to_the_authenticated_client(full_stack):
    client, router = full_stack

    assert score(router, "hostcap")["statusCode"] == 200

    result = client.get_item(
        TableName="FraudResults",
        Key={"transaction_reference": {"S": "TXN-CLIENT-1"}},
        ConsistentRead=True,
    )["Item"]
    assert result["client_id"] == {"S": "hostcap"}
    transactions = client.query(
        TableName="Transactions",
        KeyConditionExpression="customer_id = :c",
        ExpressionAttributeValues={":c": {"N": "1001"}},
    )["Items"]
    assert transactions[0]["client_id"] == {"S": "hostcap"}


def test_same_client_replay_returns_the_original_result(full_stack):
    _, router = full_stack

    first = score(router, "hostcap")
    second = score(router, "hostcap")

    assert second["statusCode"] == 200
    assert json.loads(second["body"]) == json.loads(first["body"])


def test_another_client_reusing_a_reference_gets_409_not_the_result(full_stack):
    client, router = full_stack
    score(router, "hostcap")

    response = score(router, "lasercards")

    assert response["statusCode"] == 409
    body = json.loads(response["body"])
    assert "risk_score" not in body and "decision" not in body
    # Nothing new was written for the second client.
    assert client.scan(TableName="Transactions", Select="COUNT")["Count"] == 1


def test_records_written_before_client_keys_belong_to_legacy(full_stack):
    """Existing production results have no client_id: only legacy callers may replay them."""
    _, router = full_stack
    assert score(router, None)["statusCode"] == 200  # written with no client

    assert score(router, "legacy")["statusCode"] == 200
    assert score(router, "hostcap")["statusCode"] == 409


def test_client_id_cannot_be_injected_through_the_request_body(full_stack):
    _, router = full_stack
    body = {
        "transaction_reference": "TXN-INJECT",
        "customer_id": 1001,
        "amount": 10,
        "merchant_name": "Shop",
        "merchant_category": "Groceries",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Abuja",
        "ip_address": "102.89.1.10",
        "status": "APPROVED",
        "client_id": "hostcap",
    }

    response = router.handle({"body": json.dumps(body)})

    assert response["statusCode"] == 400
