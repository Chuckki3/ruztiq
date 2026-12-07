from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from boto3.dynamodb.types import TypeSerializer

from src.models.customer_profile import CustomerProfile
from src.models.fraud_result import FraudResult
from src.models.transaction import Transaction
from src.profiles.customer_profile_service import CustomerProfileService
from src.repositories.customer_profile_repository import (
    CustomerProfileRepository,
)
from src.repositories.fraud_repository import FraudRepository
from src.repositories.transaction_repository import TransactionRepository
from src.services.metrics_service import MetricsService


@pytest.fixture(autouse=True)
def isolate_cloudwatch_metrics(monkeypatch):
    monkeypatch.setattr(
        "src.services.metrics_service.cloudwatch.put_metric_data",
        MagicMock(),
    )


def make_fraud_result():
    return FraudResult(
        transaction_reference="TX-REPO-001",
        risk_score=82,
        risk_level="HIGH",
        is_fraud=True,
        reasons="New device detected",
        evaluated_at=datetime(
            2026,
            8,
            27,
            12,
            0,
            0,
            tzinfo=UTC,
        ),
    )


def make_decision():
    return {
        "decision": "DECLINE",
        "decision_reason": "High fraud risk",
        "risk_score": 82,
        "risk_level": "HIGH",
        "is_fraud": True,
        "velocity_violation": False,
    }


def make_repository():
    repository = FraudRepository.__new__(
        FraudRepository
    )

    repository.region_name = "eu-west-1"
    repository.table_name = "FraudResults"
    repository.dynamodb = MagicMock()
    repository.table = MagicMock()

    return repository


def serialize_item(item):
    serializer = TypeSerializer()
    return {
        name: serializer.serialize(value)
        for name, value in item.items()
    }


def make_atomic_profile(version=3):
    profile = CustomerProfile(customer_id=1001, version=version)
    profile_service = CustomerProfileService(repository=MagicMock())
    return profile_service.learn_from_profile(
        profile,
        Transaction(
            customer_id=1001,
            transaction_reference="TX-REPO-001",
            amount=125.5,
            merchant_name="Merchant A",
            merchant_category="Retail",
            payment_method="CARD",
            device_type="Mobile",
            transaction_time=datetime(2026, 8, 27, 12, tzinfo=UTC),
            location="Lagos",
            ip_address="192.0.2.10",
            status="APPROVED",
        ),
    )


def make_atomic_transaction():
    return Transaction(
        customer_id=1001,
        transaction_reference="TX-REPO-001",
        amount=125.5,
        merchant_name="Merchant A",
        merchant_category="Retail",
        payment_method="CARD",
        device_type="Mobile",
        transaction_time=datetime(2026, 8, 27, 12, tzinfo=UTC),
        location="Lagos",
        ip_address="192.0.2.10",
        status="APPROVED",
    )


def transaction_cancellation_error(reasons):
    return ClientError(
        {
            "Error": {
                "Code": "TransactionCanceledException",
                "Message": "Transaction canceled",
            },
            "CancellationReasons": reasons,
        },
        "TransactWriteItems",
    )


def conditional_failure():
    return ClientError(
        {
            "Error": {
                "Code": (
                    "ConditionalCheckFailedException"
                ),
                "Message": "The conditional request failed",
            }
        },
        "PutItem",
    )


def unexpected_dynamodb_error():
    return ClientError(
        {
            "Error": {
                "Code": "ProvisionedThroughputExceededException",
                "Message": "Capacity exceeded",
            }
        },
        "PutItem",
    )


def test_repository_initializes_default_configuration(
    monkeypatch,
):
    monkeypatch.delenv(
        "AWS_REGION_NAME",
        raising=False,
    )
    monkeypatch.delenv(
        "FRAUD_RESULTS_TABLE",
        raising=False,
    )

    repository = FraudRepository()

    assert repository.region_name == "eu-west-1"
    assert repository.table_name == "FraudResults"
    assert repository.table is not None


def test_repository_uses_custom_environment_configuration(
    monkeypatch,
):
    monkeypatch.setenv(
        "AWS_REGION_NAME",
        "us-east-1",
    )
    monkeypatch.setenv(
        "FRAUD_RESULTS_TABLE",
        "CustomFraudResults",
    )

    repository = FraudRepository()

    assert repository.region_name == "us-east-1"
    assert repository.table_name == (
        "CustomFraudResults"
    )


def test_result_item_serializes_domain_model():
    result = make_fraud_result()

    item = FraudRepository._result_item(
        result
    )

    assert item == {
        "transaction_reference": (
            "TX-REPO-001"
        ),
        "risk_score": 82,
        "risk_level": "HIGH",
        "is_fraud": True,
        "reasons": "New device detected",
        "evaluated_at": (
            "2026-08-27T12:00:00+00:00"
        ),
    }


def test_result_item_normalizes_naive_datetime():
    result = make_fraud_result()
    result.evaluated_at = datetime(
        2026,
        8,
        27,
        12,
        0,
        0,
    )

    item = FraudRepository._result_item(
        result
    )

    assert item["evaluated_at"] == (
        "2026-08-27T12:00:00+00:00"
    )


def test_result_with_decision_item_serializes_complete_snapshot():
    item = FraudRepository._result_with_decision_item(
        make_fraud_result(),
        make_decision(),
    )

    assert item == {
        "transaction_reference": (
            "TX-REPO-001"
        ),
        "risk_score": 82,
        "risk_level": "HIGH",
        "is_fraud": True,
        "reasons": "New device detected",
        "evaluated_at": (
            "2026-08-27T12:00:00+00:00"
        ),
        "decision": "DECLINE",
        "decision_reason": "High fraud risk",
        "decision_risk_score": 82,
        "decision_risk_level": "HIGH",
        "decision_is_fraud": True,
        "velocity_violation": False,
    }


def test_item_to_fraud_result_reconstructs_model():
    item = {
        "transaction_reference": (
            "TX-REPO-001"
        ),
        "risk_score": Decimal("82"),
        "risk_level": "HIGH",
        "is_fraud": True,
        "reasons": "New device detected",
        "evaluated_at": (
            "2026-08-27T12:00:00+00:00"
        ),
    }

    result = FraudRepository._item_to_fraud_result(
        item
    )

    assert result.transaction_reference == (
        "TX-REPO-001"
    )
    assert result.risk_score == 82
    assert result.risk_level == "HIGH"
    assert result.is_fraud is True
    assert result.reasons == (
        "New device detected"
    )
    assert result.evaluated_at == datetime(
        2026,
        8,
        27,
        12,
        0,
        0,
        tzinfo=UTC,
    )


def test_item_to_fraud_result_normalizes_naive_datetime():
    item = {
        "transaction_reference": "TX-NAIVE",
        "risk_score": Decimal("10"),
        "risk_level": "LOW",
        "is_fraud": False,
        "reasons": "Normal",
        "evaluated_at": (
            "2026-08-27T12:00:00"
        ),
    }

    result = FraudRepository._item_to_fraud_result(
        item
    )

    assert result.evaluated_at == datetime(
        2026,
        8,
        27,
        12,
        0,
        0,
        tzinfo=UTC,
    )


def test_get_result_returns_none_when_missing():
    repository = make_repository()

    repository.table.get_item.return_value = {}

    result = repository.get_result(
        "TX-MISSING"
    )

    assert result is None

    repository.table.get_item.assert_called_once_with(
        Key={
            "transaction_reference": "TX-MISSING"
        }
    )


def test_get_result_can_request_strongly_consistent_read():
    repository = make_repository()
    repository.table.get_item.return_value = {}

    assert repository.get_result(
        "TX-STRONG",
        consistent_read=True,
    ) is None

    repository.table.get_item.assert_called_once_with(
        Key={"transaction_reference": "TX-STRONG"},
        ConsistentRead=True,
    )


def test_get_result_reconstructs_result_and_decision():
    repository = make_repository()

    repository.table.get_item.return_value = {
        "Item": {
            "transaction_reference": (
                "TX-REPO-001"
            ),
            "risk_score": Decimal("82"),
            "risk_level": "HIGH",
            "is_fraud": True,
            "reasons": "New device detected",
            "evaluated_at": (
                "2026-08-27T12:00:00+00:00"
            ),
            "decision": "DECLINE",
            "decision_reason": "High fraud risk",
            "decision_risk_score": Decimal("82"),
            "decision_risk_level": "HIGH",
            "decision_is_fraud": True,
            "velocity_violation": False,
        }
    }

    result = repository.get_result(
        "TX-REPO-001"
    )

    assert result is not None

    fraud_result = result["fraud_result"]

    assert fraud_result.transaction_reference == (
        "TX-REPO-001"
    )
    assert fraud_result.risk_score == 82
    assert fraud_result.risk_level == "HIGH"
    assert fraud_result.is_fraud is True
    assert fraud_result.reasons == (
        "New device detected"
    )
    assert fraud_result.evaluated_at == datetime(
        2026,
        8,
        27,
        12,
        0,
        0,
        tzinfo=UTC,
    )

    assert result["decision"] == {
        "decision": "DECLINE",
        "decision_reason": "High fraud risk",
        "risk_score": 82,
        "risk_level": "HIGH",
        "is_fraud": True,
        "velocity_violation": False,
    }


def test_get_result_supports_legacy_fraud_result():
    repository = make_repository()

    repository.table.get_item.return_value = {
        "Item": {
            "transaction_reference": (
                "TX-LEGACY-001"
            ),
            "risk_score": Decimal("82"),
            "risk_level": "HIGH",
            "is_fraud": True,
            "reasons": "Suspicious activity",
            "evaluated_at": (
                "2026-08-27T12:00:00+00:00"
            ),
        }
    }

    result = repository.get_result(
        "TX-LEGACY-001"
    )

    assert result is not None
    assert result["fraud_result"].risk_score == 82
    assert result["decision"]["decision"] == (
        "DECLINE"
    )
    assert result["decision"]["decision_reason"] == (
        "Existing fraud result"
    )
    assert result["decision"]["risk_score"] == 82
    assert result["decision"]["risk_level"] == (
        "HIGH"
    )
    assert result["decision"]["is_fraud"] is True
    assert result["decision"]["velocity_violation"] is False


@pytest.mark.parametrize(
    ("risk_score", "is_fraud", "expected"),
    [
        (80, False, "DECLINE"),
        (40, True, "DECLINE"),
        (79, True, "DECLINE"),
        (40, False, "REVIEW"),
        (39, True, "APPROVE"),
        (39, False, "APPROVE"),
    ],
)
def test_legacy_decision_mapping(
    risk_score,
    is_fraud,
    expected,
):
    result = FraudResult(
        transaction_reference="TX-LEGACY",
        risk_score=risk_score,
        risk_level="HIGH",
        is_fraud=is_fraud,
        reasons="Legacy",
        evaluated_at=datetime.now(UTC),
    )

    assert (
        FraudRepository._legacy_decision(result)
        == expected
    )


def test_insert_result_writes_dynamodb_item():
    repository = make_repository()

    result = make_fraud_result()

    repository.insert_result(result)

    repository.table.put_item.assert_called_once_with(
        Item={
            "transaction_reference": (
                "TX-REPO-001"
            ),
            "risk_score": 82,
            "risk_level": "HIGH",
            "is_fraud": True,
            "reasons": "New device detected",
            "evaluated_at": (
                "2026-08-27T12:00:00+00:00"
            ),
        }
    )


def test_insert_result_propagates_dynamodb_error():
    repository = make_repository()

    repository.table.put_item.side_effect = (
        RuntimeError("DynamoDB unavailable")
    )

    with pytest.raises(RuntimeError):
        repository.insert_result(
            make_fraud_result()
        )


def test_insert_result_if_absent_writes_conditionally():
    repository = make_repository()

    stored = repository.insert_result_if_absent(
        make_fraud_result(),
        make_decision(),
    )

    assert stored is True

    repository.table.put_item.assert_called_once_with(
        Item={
            "transaction_reference": (
                "TX-REPO-001"
            ),
            "risk_score": 82,
            "risk_level": "HIGH",
            "is_fraud": True,
            "reasons": "New device detected",
            "evaluated_at": (
                "2026-08-27T12:00:00+00:00"
            ),
            "decision": "DECLINE",
            "decision_reason": "High fraud risk",
            "decision_risk_score": 82,
            "decision_risk_level": "HIGH",
            "decision_is_fraud": True,
            "velocity_violation": False,
        },
        ConditionExpression=(
            "attribute_not_exists("
            "transaction_reference)"
        ),
    )


def test_insert_result_if_absent_returns_false_for_duplicate():
    repository = make_repository()

    repository.table.put_item.side_effect = (
        conditional_failure()
    )

    stored = repository.insert_result_if_absent(
        make_fraud_result(),
        make_decision(),
    )

    assert stored is False

    repository.table.put_item.assert_called_once()


def test_insert_result_if_absent_reraises_unexpected_client_error():
    repository = make_repository()

    repository.table.put_item.side_effect = (
        unexpected_dynamodb_error()
    )

    with pytest.raises(ClientError):
        repository.insert_result_if_absent(
            make_fraud_result(),
            make_decision(),
        )


def test_insert_result_if_absent_propagates_unexpected_error():
    repository = make_repository()

    repository.table.put_item.side_effect = (
        RuntimeError("DynamoDB unavailable")
    )

    with pytest.raises(RuntimeError):
        repository.insert_result_if_absent(
            make_fraud_result(),
            make_decision(),
        )


def test_persist_transaction_atomically_writes_three_versioned_records(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")

    profile = make_atomic_profile(version=3)
    transaction = make_atomic_transaction()
    expected_profile = CustomerProfileRepository._profile_item(profile)
    expected_profile["version"] = 4
    expected_transaction = TransactionRepository._transaction_item(
        transaction
    )
    expected_fraud_result = FraudRepository._result_with_decision_item(
        make_fraud_result(),
        make_decision(),
    )

    stored = repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=profile,
        transaction=transaction,
    )

    assert stored is True
    call = repository.dynamodb.meta.client.transact_write_items
    call.assert_called_once()
    actions = call.call_args.kwargs["TransactItems"]
    assert len(actions) == 3

    fraud_action = actions[0]["Put"]
    assert fraud_action["TableName"] == "FraudResults"
    assert fraud_action["Item"] == serialize_item(expected_fraud_result)
    assert fraud_action["ConditionExpression"] == (
        "attribute_not_exists(transaction_reference)"
    )

    profile_action = actions[1]["Put"]
    assert profile_action["TableName"] == "CustomerProfiles"
    assert profile_action["Item"] == serialize_item(expected_profile)
    assert profile_action["ConditionExpression"] == "#version = :expected_version"
    assert profile_action["ExpressionAttributeNames"] == {
        "#version": "version"
    }
    assert profile_action["ExpressionAttributeValues"] == {
        ":expected_version": {"N": "3"}
    }

    transaction_action = actions[2]["Put"]
    assert transaction_action["TableName"] == "Transactions"
    assert transaction_action["Item"] == serialize_item(expected_transaction)
    assert profile.version == 4


def test_atomic_write_initializes_new_profile_only_when_key_is_absent(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")

    profile = make_atomic_profile(version=0)
    repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=profile,
        transaction=make_atomic_transaction(),
    )

    profile_action = (
        repository.dynamodb.meta.client.transact_write_items
        .call_args.kwargs["TransactItems"][1]["Put"]
    )
    assert profile_action["Item"]["version"] == {"N": "1"}
    assert profile_action["ConditionExpression"] == (
        "attribute_not_exists(customer_id)"
    )
    assert "ExpressionAttributeNames" not in profile_action
    assert "ExpressionAttributeValues" not in profile_action
    assert profile.version == 1


def test_atomic_write_initializes_version_for_legacy_profile(monkeypatch):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    profile = make_atomic_profile(version=None)

    repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=profile,
        transaction=make_atomic_transaction(),
    )

    profile_action = repository.dynamodb.meta.client.transact_write_items.call_args.kwargs[
        "TransactItems"
    ][1]["Put"]
    assert profile_action["Item"]["version"] == {"N": "1"}
    assert profile_action["ConditionExpression"] == (
        "attribute_exists(customer_id) "
        "AND attribute_not_exists(#version)"
    )
    assert profile_action["ExpressionAttributeNames"] == {
        "#version": "version"
    }
    assert "ExpressionAttributeValues" not in profile_action


def test_atomic_write_classifies_fraud_result_conflict_as_duplicate(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    repository.dynamodb.meta.client.transact_write_items.side_effect = (
        transaction_cancellation_error(
            [
                {"Code": "ConditionalCheckFailed"},
                {"Code": "None"},
                {"Code": "None"},
            ]
        )
    )
    profile = make_atomic_profile(version=3)

    stored = repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=profile,
        transaction=make_atomic_transaction(),
    )

    assert stored is False
    assert profile.version == 3
    repository.dynamodb.meta.client.transact_write_items.assert_called_once()


def test_atomic_write_does_not_misclassify_profile_version_conflict_as_duplicate(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    repository.dynamodb.meta.client.transact_write_items.side_effect = (
        transaction_cancellation_error(
            [
                {"Code": "None"},
                {"Code": "ConditionalCheckFailed"},
                {"Code": "None"},
            ]
        )
    )
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError):
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert profile.version == 3


@pytest.mark.parametrize(
    "reasons",
    [
        None,
        "not-a-reason-list",
        {"0": {"Code": "ConditionalCheckFailed"}},
        [],
        [{"Code": "None"}],
        [None],
        ["not-a-reason-mapping"],
        [{"Code": None}],
        [{"Code": 7}],
    ],
)
def test_cancellation_code_returns_none_for_missing_or_malformed_reasons(
    reasons,
):
    exc = transaction_cancellation_error(reasons)

    assert FraudRepository._cancellation_code(exc, 0) is None


def test_atomic_duplicate_with_unavailable_reasons_reraises_original_client_error(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    original_error = transaction_cancellation_error(None)
    repository.dynamodb.meta.client.transact_write_items.side_effect = original_error
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError) as raised:
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert raised.value is original_error
    assert profile.version == 3


def test_atomic_duplicate_with_malformed_reasons_reraises_original_client_error(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    original_error = transaction_cancellation_error([None, None, None])
    repository.dynamodb.meta.client.transact_write_items.side_effect = original_error
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError) as raised:
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert raised.value is original_error
    assert profile.version == 3


@pytest.mark.parametrize(
    "response",
    [None, "malformed-response", []],
)
def test_atomic_write_reraises_original_client_error_with_malformed_response(
    monkeypatch,
    response,
):
    repository = make_repository()
    original_error = transaction_cancellation_error(
        [{"Code": "ConditionalCheckFailed"}, {"Code": "None"}]
    )
    original_error.response = response
    repository.dynamodb.meta.client.transact_write_items.side_effect = original_error
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError) as raised:
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert raised.value is original_error
    assert profile.version == 3


@pytest.mark.parametrize(
    "error_value",
    [None, "malformed-error", []],
)
def test_atomic_write_reraises_original_client_error_with_malformed_error_field(
    monkeypatch,
    error_value,
):
    repository = make_repository()
    original_error = transaction_cancellation_error(
        [{"Code": "ConditionalCheckFailed"}, {"Code": "None"}]
    )
    original_error.response["Error"] = error_value
    repository.dynamodb.meta.client.transact_write_items.side_effect = original_error
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError) as raised:
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert raised.value is original_error
    assert profile.version == 3


def test_atomic_write_propagates_unrelated_client_error_without_version_change(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    original_error = ClientError(
        {
            "Error": {
                "Code": "ProvisionedThroughputExceededException",
                "Message": "Capacity exceeded",
            }
        },
        "TransactWriteItems",
    )
    repository.dynamodb.meta.client.transact_write_items.side_effect = original_error
    profile = make_atomic_profile(version=3)

    with pytest.raises(ClientError) as raised:
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert raised.value is original_error
    assert profile.version == 3


def test_repeated_successful_atomic_writes_increment_refreshed_versions_once(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    first_profile = make_atomic_profile(version=3)
    second_profile = make_atomic_profile(version=4)
    second_result = make_fraud_result()
    second_result.transaction_reference = "TX-REPO-002"
    second_transaction = make_atomic_transaction()
    second_transaction.transaction_reference = "TX-REPO-002"

    assert repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=first_profile,
        transaction=make_atomic_transaction(),
    ) is True
    assert first_profile.version == 4

    assert repository.persist_transaction_atomically(
        result=second_result,
        decision=make_decision(),
        profile=second_profile,
        transaction=second_transaction,
    ) is True

    assert second_profile.version == 5
    calls = repository.dynamodb.meta.client.transact_write_items.call_args_list
    assert len(calls) == 2
    first_profile_action = calls[0].kwargs["TransactItems"][1]["Put"]
    second_profile_action = calls[1].kwargs["TransactItems"][1]["Put"]
    assert first_profile_action["Item"]["version"] == {"N": "4"}
    assert second_profile_action["Item"]["version"] == {"N": "5"}
    assert first_profile_action["ExpressionAttributeValues"] == {
        ":expected_version": {"N": "3"}
    }
    assert second_profile_action["ExpressionAttributeValues"] == {
        ":expected_version": {"N": "4"}
    }


def test_atomic_write_propagates_transaction_failure_without_fallback_writes(
    monkeypatch,
):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    profile = make_atomic_profile(version=3)
    repository.dynamodb.meta.client.transact_write_items.side_effect = RuntimeError(
        "DynamoDB unavailable"
    )

    with pytest.raises(RuntimeError, match="DynamoDB unavailable"):
        repository.persist_transaction_atomically(
            result=make_fraud_result(),
            decision=make_decision(),
            profile=profile,
            transaction=make_atomic_transaction(),
        )

    assert profile.version == 3
    repository.dynamodb.meta.client.transact_write_items.assert_called_once()
    repository.table.put_item.assert_not_called()


def test_count_results_returns_single_page_count():
    repository = make_repository()

    repository.table.scan.return_value = {
        "Count": 13
    }

    assert repository.count_results() == 13

    repository.table.scan.assert_called_once_with()


def prepare_atomic_write(monkeypatch, failure=None, response=None):
    repository = make_repository()
    monkeypatch.setenv("FRAUD_RESULTS_TABLE", "FraudResults")
    monkeypatch.setenv("CUSTOMER_PROFILES_TABLE", "CustomerProfiles")
    monkeypatch.setenv("TRANSACTIONS_TABLE", "Transactions")
    if failure is not None:
        repository.dynamodb.meta.client.transact_write_items.side_effect = failure
    elif response is not None:
        repository.dynamodb.meta.client.transact_write_items.return_value = response
    return repository


def test_atomic_attempt_records_elapsed_time_and_reported_sdk_retries(
    monkeypatch,
):
    repository = prepare_atomic_write(
        monkeypatch,
        response={"ResponseMetadata": {"RetryAttempts": 2}},
    )
    record_attempt = MagicMock()
    monkeypatch.setattr(
        MetricsService,
        "atomic_persistence_attempt",
        record_attempt,
    )
    clock_values = iter([10.0, 10.025])
    monkeypatch.setattr(
        "src.repositories.fraud_repository.perf_counter",
        lambda: next(clock_values),
    )

    assert repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=make_atomic_profile(),
        transaction=make_atomic_transaction(),
    ) is True

    kwargs = record_attempt.call_args.kwargs
    assert kwargs["duration_ms"] == pytest.approx(25)
    assert kwargs["outcome"] == "Success"
    assert kwargs["retry_attempts"] == 2


def test_atomic_attempt_does_not_treat_missing_retry_metadata_as_zero(
    monkeypatch,
):
    repository = prepare_atomic_write(monkeypatch, response={})
    record_attempt = MagicMock()
    monkeypatch.setattr(
        MetricsService,
        "atomic_persistence_attempt",
        record_attempt,
    )

    repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=make_atomic_profile(),
        transaction=make_atomic_transaction(),
    )

    assert record_attempt.call_args.kwargs["retry_attempts"] is None


@pytest.mark.parametrize(
    ("failure", "expected_outcome", "returns_duplicate"),
    [
        (
            transaction_cancellation_error(
                [
                    {"Code": "ConditionalCheckFailed"},
                    {"Code": "None"},
                    {"Code": "None"},
                ]
            ),
            "Duplicate",
            True,
        ),
        (
            transaction_cancellation_error(
                [
                    {"Code": "None"},
                    {"Code": "ConditionalCheckFailed"},
                    {"Code": "None"},
                ]
            ),
            "ProfileConflict",
            False,
        ),
        (
            ReadTimeoutError(endpoint_url="https://dynamodb.invalid"),
            "AmbiguousTransportFailure",
            False,
        ),
        (RuntimeError("unrelated failure"), "OtherFailure", False),
    ],
)
def test_atomic_attempt_classifies_each_outcome_without_masking_failure(
    monkeypatch,
    failure,
    expected_outcome,
    returns_duplicate,
):
    repository = prepare_atomic_write(monkeypatch, failure=failure)
    record_attempt = MagicMock()
    monkeypatch.setattr(
        MetricsService,
        "atomic_persistence_attempt",
        record_attempt,
    )
    operation = lambda: repository.persist_transaction_atomically(
        result=make_fraud_result(),
        decision=make_decision(),
        profile=make_atomic_profile(),
        transaction=make_atomic_transaction(),
    )

    if returns_duplicate:
        assert operation() is False
    else:
        with pytest.raises(type(failure)) as raised:
            operation()
        assert raised.value is failure

    assert record_attempt.call_args.kwargs["outcome"] == expected_outcome


def test_count_results_paginates_all_pages():
    repository = make_repository()

    repository.table.scan.side_effect = [
        {
            "Count": 10,
            "LastEvaluatedKey": {
                "transaction_reference": "TX-010"
            },
        },
        {
            "Count": 3
        },
    ]

    assert repository.count_results() == 13

    assert repository.table.scan.call_count == 2

    repository.table.scan.assert_any_call()

    repository.table.scan.assert_any_call(
        ExclusiveStartKey={
            "transaction_reference": "TX-010"
        }
    )


def test_get_result_propagates_dynamodb_error():
    repository = make_repository()

    repository.table.get_item.side_effect = (
        RuntimeError("DynamoDB unavailable")
    )

    with pytest.raises(RuntimeError):
        repository.get_result("TX-ERROR")
