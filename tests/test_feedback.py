"""
Outcome feedback (P5): POST /feedback, end to end through the router
against an emulated DynamoDB, plus validation rules.
"""

import json
from datetime import datetime, timezone
from unittest.mock import patch

import boto3
import pytest

from src.services.feedback_service import (
    FeedbackService,
    FeedbackValidationError,
)

moto = pytest.importorskip("moto")

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


# ----------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------


@pytest.fixture
def service():
    return FeedbackService(fraud_repository=object())


def valid(**overrides):
    body = {"transaction_reference": "TXN-1", "outcome": "CONFIRMED_FRAUD"}
    body.update(overrides)
    return body


@pytest.mark.parametrize("outcome", ["CONFIRMED_FRAUD", "chargeback", " Legitimate "])
def test_outcomes_are_accepted_case_insensitively(service, outcome):
    result = service.validate(valid(outcome=outcome), now=NOW)
    assert result["outcome"] == outcome.strip().upper()


def test_reported_at_defaults_to_now_and_is_normalised_to_utc(service):
    assert service.validate(valid(), now=NOW)["reported_at"] == NOW.isoformat()
    result = service.validate(valid(reported_at="2026-12-08T13:00:00+01:00"), now=NOW)
    assert result["reported_at"] == "2026-12-08T12:00:00+00:00"


@pytest.mark.parametrize(
    "body,message",
    [
        (["not", "an", "object"], "JSON object"),
        (valid(extra=1), "Unknown field: extra"),
        ({"outcome": "LEGITIMATE"}, "transaction_reference is required"),
        (valid(transaction_reference="has space"), "transaction_reference must be"),
        (valid(outcome="MAYBE"), "outcome must be one of"),
        (valid(outcome=None), "outcome must be one of"),
        (valid(reported_at="2099-01-01T00:00:00+00:00"), "in the future"),
        (valid(reported_at="yesterday"), "Invalid reported_at"),
        (valid(reported_at=123), "ISO 8601"),
        (valid(note="x" * 501), "at most 500"),
        (valid(note=5), "note must be a string"),
    ],
)
def test_invalid_feedback_is_rejected(service, body, message):
    with pytest.raises(FeedbackValidationError, match=message):
        service.validate(body, now=NOW)


# ----------------------------------------------------------------------
# End to end through the router
# ----------------------------------------------------------------------


@pytest.fixture
def stack(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_REGION_NAME": "eu-west-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("FRAUD_RESULTS_TABLE", "CUSTOMER_PROFILES_TABLE", "TRANSACTIONS_TABLE"):
        monkeypatch.delenv(name, raising=False)

    with moto.mock_aws():
        from tests.cfn_template import Resolver, load_template

        client = boto3.client("dynamodb", region_name="eu-west-1")
        for definition in Resolver(load_template()).table_definitions():
            client.create_table(**definition)

        with patch("src.services.pipeline_service.MetricsService"), patch(
            "src.repositories.fraud_repository.MetricsService"
        ), patch("src.services.request_router.MetricsService"):
            from src.services.request_router import RequestRouter

            yield client, RequestRouter()


def as_client(event, client_id):
    if client_id:
        event["requestContext"] = {"authorizer": {"client_id": client_id}}
    return event


def score(router, client_id, reference="TXN-FB-1"):
    body = {
        "transaction_reference": reference,
        "customer_id": 1001,
        "amount": 2500,
        "merchant_name": "Shop",
        "merchant_category": "Groceries",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Abuja",
        "ip_address": "102.89.1.10",
        "status": "APPROVED",
    }
    response = router.handle(
        as_client({"resource": "/score", "path": "/score", "body": json.dumps(body)}, client_id)
    )
    assert response["statusCode"] == 200
    return json.loads(response["body"])


def feedback(router, client_id, body):
    return router.handle(
        as_client({"resource": "/feedback", "path": "/feedback", "body": json.dumps(body)}, client_id)
    )


def stored(client, reference="TXN-FB-1"):
    return client.get_item(
        TableName="FraudResults",
        Key={"transaction_reference": {"S": reference}},
        ConsistentRead=True,
    )["Item"]


def test_client_records_feedback_on_its_own_transaction(stack):
    client, router = stack
    scored = score(router, "hostcap")

    response = feedback(
        router,
        "hostcap",
        {"transaction_reference": "TXN-FB-1", "outcome": "confirmed_fraud", "note": "Customer disputed"},
    )

    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {
        "transaction_reference": "TXN-FB-1",
        "outcome": "CONFIRMED_FRAUD",
        "recorded": True,
    }
    item = stored(client)
    assert item["feedback_outcome"] == {"S": "CONFIRMED_FRAUD"}
    assert item["feedback_note"] == {"S": "Customer disputed"}
    assert item["feedback_client_id"] == {"S": "hostcap"}
    assert item["feedback_updates"] == {"N": "1"}
    # The original decision is never changed by feedback.
    assert item["decision"] == {"S": scored["decision"]}
    assert item["risk_score"] == {"N": str(scored["risk_score"])}


def test_a_later_report_corrects_the_earlier_one(stack):
    client, router = stack
    score(router, "hostcap")
    feedback(router, "hostcap", {"transaction_reference": "TXN-FB-1", "outcome": "CHARGEBACK", "note": "first"})

    response = feedback(router, "hostcap", {"transaction_reference": "TXN-FB-1", "outcome": "LEGITIMATE"})

    assert response["statusCode"] == 200
    item = stored(client)
    assert item["feedback_outcome"] == {"S": "LEGITIMATE"}
    assert "feedback_note" not in item
    assert item["feedback_updates"] == {"N": "2"}


def test_another_clients_transaction_looks_like_not_found(stack):
    client, router = stack
    score(router, "hostcap")

    other = feedback(router, "lasercards", {"transaction_reference": "TXN-FB-1", "outcome": "LEGITIMATE"})
    unknown = feedback(router, "lasercards", {"transaction_reference": "TXN-NOPE", "outcome": "LEGITIMATE"})

    assert other["statusCode"] == unknown["statusCode"] == 404
    assert json.loads(other["body"]) == json.loads(unknown["body"])
    assert "feedback_outcome" not in stored(client)
    # No item is created for an unknown reference.
    assert client.scan(TableName="FraudResults", Select="COUNT")["Count"] == 1


def test_legacy_results_accept_feedback_from_legacy_callers_only(stack):
    client, router = stack
    score(router, None)  # stored without client_id, i.e. legacy

    assert feedback(router, "hostcap", {"transaction_reference": "TXN-FB-1", "outcome": "LEGITIMATE"})["statusCode"] == 404
    assert feedback(router, "legacy", {"transaction_reference": "TXN-FB-1", "outcome": "LEGITIMATE"})["statusCode"] == 200
    assert stored(client)["feedback_client_id"] == {"S": "legacy"}


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        json.dumps({"transaction_reference": "TXN-FB-1", "outcome": "UNSURE"}),
        json.dumps({"transaction_reference": "TXN-FB-1", "outcome": "LEGITIMATE", "client_id": "hostcap"}),
    ],
)
def test_bad_feedback_requests_get_400_and_change_nothing(stack, body):
    client, router = stack
    score(router, "hostcap")

    response = router.handle(
        as_client({"resource": "/feedback", "path": "/feedback", "body": body}, "hostcap")
    )

    assert response["statusCode"] == 400
    assert "feedback_outcome" not in stored(client)


def test_scoring_requests_are_unaffected_by_the_feedback_route(stack):
    _, router = stack
    # No resource or path (as in older events) still means scoring.
    body = {
        "transaction_reference": "TXN-PLAIN",
        "customer_id": 1001,
        "amount": 10,
        "merchant_name": "Shop",
        "merchant_category": "Groceries",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Abuja",
        "ip_address": "102.89.1.10",
        "status": "APPROVED",
    }
    response = router.handle({"body": json.dumps(body)})
    assert response["statusCode"] == 200
    assert "decision" in json.loads(response["body"])
