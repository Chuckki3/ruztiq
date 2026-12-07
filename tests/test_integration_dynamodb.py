"""
End-to-end persistence tests against an emulated DynamoDB (moto).

Unlike the unit tests, nothing here mocks boto3. Requests travel through
the real boto3 serialisation layer, the real TransactWriteItems call and
real condition expressions, against tables built from the key schemas in
infrastructure/template.yaml. This is the layer where the original
double-serialisation bug lived, so these tests exist to keep it covered.
"""

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import boto3
import pytest
import yaml

moto = pytest.importorskip("moto")

TEMPLATE = Path(__file__).resolve().parents[1] / "infrastructure" / "template.yaml"


class _CloudFormationLoader(yaml.SafeLoader):
    """SafeLoader that tolerates CloudFormation short-form tags (!Ref, ...)."""


_CloudFormationLoader.add_multi_constructor(
    "!", lambda loader, suffix, node: None
)


def _table_definitions():
    template = yaml.load(TEMPLATE.read_text(), Loader=_CloudFormationLoader)
    for resource in template["Resources"].values():
        if resource.get("Type") == "AWS::DynamoDB::Table":
            props = resource["Properties"]
            yield {
                "TableName": props["TableName"],
                "AttributeDefinitions": props["AttributeDefinitions"],
                "KeySchema": props["KeySchema"],
                "BillingMode": "PAY_PER_REQUEST",
            }


@pytest.fixture
def dynamodb(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_REGION_NAME": "eu-west-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
        "AWS_SESSION_TOKEN": "testing",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("FRAUD_RESULTS_TABLE", "CUSTOMER_PROFILES_TABLE", "TRANSACTIONS_TABLE"):
        monkeypatch.delenv(name, raising=False)

    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="eu-west-1")
        definitions = list(_table_definitions())
        assert {d["TableName"] for d in definitions} == {
            "Transactions",
            "CustomerProfiles",
            "FraudResults",
        }
        for definition in definitions:
            client.create_table(**definition)

        with patch("src.services.pipeline_service.MetricsService"), patch(
            "src.repositories.fraud_repository.MetricsService"
        ):
            yield client


def make_transaction(reference="TXN-INT-001", customer_id=1001, **overrides):
    from src.models.transaction import Transaction

    fields = dict(
        customer_id=customer_id,
        transaction_reference=reference,
        amount=2500.75,
        merchant_name="Shoprite",
        merchant_category="Groceries",
        payment_method="CARD",
        device_type="MOBILE",
        transaction_time=datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc),
        location="Abuja",
        ip_address="102.89.1.10",
        status="APPROVED",
    )
    fields.update(overrides)
    return Transaction(**fields)


def count(client, table):
    return client.scan(TableName=table, Select="COUNT")["Count"]


def raw_item(client, table, key):
    return client.get_item(TableName=table, Key=key, ConsistentRead=True)["Item"]


# ----------------------------------------------------------------------
# Wire format
# ----------------------------------------------------------------------


def test_new_transaction_commits_all_three_records(dynamodb):
    from src.services.pipeline_service import PipelineService

    result = PipelineService().process_existing_transaction(make_transaction())

    assert result["decision"]["decision"] in {"APPROVE", "REVIEW", "DECLINE"}
    assert count(dynamodb, "FraudResults") == 1
    assert count(dynamodb, "Transactions") == 1
    assert count(dynamodb, "CustomerProfiles") == 1


def test_attributes_are_stored_with_native_dynamodb_types(dynamodb):
    """Regression: items were double-encoded, e.g. {"M": {"S": {"S": ...}}}."""
    from src.services.pipeline_service import PipelineService

    PipelineService().process_existing_transaction(make_transaction())

    fraud = raw_item(
        dynamodb, "FraudResults", {"transaction_reference": {"S": "TXN-INT-001"}}
    )
    assert fraud["transaction_reference"] == {"S": "TXN-INT-001"}
    assert "N" in fraud["risk_score"]

    profile = raw_item(dynamodb, "CustomerProfiles", {"customer_id": {"N": "1001"}})
    assert profile["customer_id"] == {"N": "1001"}
    assert profile["version"] == {"N": "1"}

    transactions = dynamodb.query(
        TableName="Transactions",
        KeyConditionExpression="customer_id = :c",
        ExpressionAttributeValues={":c": {"N": "1001"}},
    )["Items"]
    assert len(transactions) == 1
    assert transactions[0]["amount"] == {"N": "2500.75"}
    assert "S" in transactions[0]["transaction_key"]

    # No attribute anywhere should be a map that wraps a type descriptor.
    for item in (fraud, profile, transactions[0]):
        for name, value in item.items():
            if "M" in value:
                assert not set(value["M"]) & {"S", "N", "BOOL", "L", "M"}, name


def test_stored_records_read_back_through_repositories(dynamodb):
    from src.repositories.customer_profile_repository import (
        CustomerProfileRepository,
    )
    from src.repositories.fraud_repository import FraudRepository
    from src.services.pipeline_service import PipelineService

    result = PipelineService().process_existing_transaction(make_transaction())

    stored = FraudRepository().get_result("TXN-INT-001", consistent_read=True)
    assert stored is not None
    assert stored["fraud_result"].risk_score == result["fraud_result"].risk_score
    assert stored["decision"]["decision"] == result["decision"]["decision"]

    profile = CustomerProfileRepository().get_profile(1001, consistent_read=True)
    assert profile.version == 1
    assert profile.total_transactions == 1
    assert "MOBILE" in profile.known_devices


# ----------------------------------------------------------------------
# Idempotency and versioning
# ----------------------------------------------------------------------


def test_repeated_reference_returns_original_result_without_new_writes(dynamodb):
    from src.services.pipeline_service import PipelineService

    pipeline = PipelineService()
    first = pipeline.process_existing_transaction(make_transaction())
    second = pipeline.process_existing_transaction(make_transaction())

    assert second["decision"]["decision"] == first["decision"]["decision"]
    assert count(dynamodb, "FraudResults") == 1
    assert count(dynamodb, "Transactions") == 1
    profile = raw_item(dynamodb, "CustomerProfiles", {"customer_id": {"N": "1001"}})
    assert profile["version"] == {"N": "1"}
    assert profile["total_transactions"] == {"N": "1"}


def test_successive_transactions_advance_profile_version(dynamodb):
    from src.services.pipeline_service import PipelineService

    pipeline = PipelineService()
    for index in range(3):
        pipeline.process_existing_transaction(
            make_transaction(
                reference=f"TXN-SEQ-{index}",
                transaction_time=datetime(2026, 12, 7, 12, index * 10, tzinfo=timezone.utc),
            )
        )

    profile = raw_item(dynamodb, "CustomerProfiles", {"customer_id": {"N": "1001"}})
    assert profile["version"] == {"N": "3"}
    assert profile["total_transactions"] == {"N": "3"}
    assert count(dynamodb, "Transactions") == 3


def test_legacy_profile_without_version_is_migrated(dynamodb):
    from src.services.pipeline_service import PipelineService

    dynamodb.put_item(
        TableName="CustomerProfiles",
        Item={
            "customer_id": {"N": "1001"},
            "total_transactions": {"N": "2"},
            "total_amount": {"N": "5000"},
            "known_devices": {"L": [{"S": "MOBILE"}]},
        },
    )

    PipelineService().process_existing_transaction(make_transaction())

    profile = raw_item(dynamodb, "CustomerProfiles", {"customer_id": {"N": "1001"}})
    assert profile["version"] == {"N": "1"}
    assert profile["total_transactions"] == {"N": "3"}


def test_stale_profile_version_is_rejected_by_dynamodb(dynamodb):
    """The version condition is enforced by DynamoDB, not only in Python."""
    from botocore.exceptions import ClientError

    from src.models.customer_profile import CustomerProfile
    from src.repositories.fraud_repository import FraudRepository
    from src.services.pipeline_service import PipelineService

    PipelineService().process_existing_transaction(make_transaction())

    stale = CustomerProfile(customer_id=1001, version=0)
    pipeline = PipelineService()
    transaction = make_transaction(reference="TXN-STALE")

    with pytest.raises(ClientError) as raised:
        FraudRepository().persist_transaction_atomically(
            result=pipeline.fraud_engine.evaluate(transaction, stale, velocity_result={}),
            decision={
                "decision": "APPROVE",
                "decision_reason": "test",
                "risk_score": 0,
                "risk_level": "LOW",
                "is_fraud": False,
                "velocity_violation": False,
            },
            profile=stale,
            transaction=transaction,
        )

    assert PipelineService._is_profile_version_conflict(raised.value)
    assert count(dynamodb, "FraudResults") == 1
    assert count(dynamodb, "Transactions") == 1


# ----------------------------------------------------------------------
# Concurrency
# ----------------------------------------------------------------------


def _run_interleaved_burst(burst_size, timestamp_for):
    """
    Forced worst-case interleaving: each request loads and scores state,
    then a competing request for the same customer runs to completion
    before the first can commit. Returns (results, commit_order).

    moto is not thread-safe, so the interleaving is driven by recursion
    rather than threads. DynamoDB provides the isolation in production.
    """
    from src.repositories.fraud_repository import FraudRepository
    from src.services.pipeline_service import PipelineService

    commit_order = []
    results = {}
    interrupted = set()
    original_persist = FraudRepository.persist_transaction_atomically

    def persist_with_competitor(self, **kwargs):
        index = int(kwargs["transaction"].transaction_reference.rsplit("-", 1)[1])
        if index not in interrupted and index + 1 < burst_size:
            interrupted.add(index)
            score(index + 1)
        stored = original_persist(self, **kwargs)
        if stored:
            commit_order.append(index)
        return stored

    def score(index):
        results[index] = PipelineService().process_existing_transaction(
            make_transaction(
                reference=f"BURST-{index}",
                transaction_time=timestamp_for(index),
            )
        )

    with patch.object(
        FraudRepository, "persist_transaction_atomically", persist_with_competitor
    ):
        score(0)

    return results, commit_order


def test_concurrent_burst_is_rescored_and_trips_velocity(dynamodb):
    """
    Worst-case interleaving, forced deterministically: each request loads
    and scores customer state, then, before it can commit, a competing
    request for the same customer runs to completion.

    Without rescoring, every request in the burst was scored against the
    same empty history and approved. With rescoring, a request that loses
    the profile-version race reloads state that includes the winner's
    transaction and is scored again, so the velocity rule sees the burst.

    All requests carry the same timestamp, as happens when a burst arrives
    within one second and timestamps have second precision.
    """
    from src.services.pipeline_service import PipelineService

    burst_size = 8
    burst_time = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    results, commit_order = _run_interleaved_burst(
        burst_size, lambda index: burst_time
    )

    assert len(results) == burst_size
    assert count(dynamodb, "FraudResults") == burst_size
    assert count(dynamodb, "Transactions") == burst_size
    profile = raw_item(dynamodb, "CustomerProfiles", {"customer_id": {"N": "1001"}})
    assert profile["version"] == {"N": str(burst_size)}
    assert profile["total_transactions"] == {"N": str(burst_size)}

    # The innermost request committed first; every other request lost
    # the race once and was rescored after its competitors committed.
    assert commit_order == list(reversed(range(burst_size)))

    # Each committed decision reflects every transaction committed
    # before it: the velocity window grows 0, 1, 2, ...
    seen = [results[i]["velocity"]["recent_transactions"] for i in commit_order]
    assert seen == list(range(burst_size))

    # Requests that saw at least the threshold of prior transactions are
    # flagged and not approved.
    threshold = PipelineService().velocity_engine.transaction_threshold
    for i in commit_order:
        decision = results[i]["decision"]
        expected_violation = results[i]["velocity"]["recent_transactions"] >= threshold
        assert decision["velocity_violation"] is expected_violation, i
        if expected_violation:
            assert decision["decision"] != "APPROVE", i
    assert any(results[i]["decision"]["velocity_violation"] for i in commit_order)

    # The stored decision matches the one returned to the caller.
    for i in commit_order:
        stored = raw_item(
            dynamodb, "FraudResults", {"transaction_reference": {"S": f"BURST-{i}"}}
        )
        assert stored["decision"] == {"S": results[i]["decision"]["decision"]}


def test_concurrent_burst_with_out_of_order_timestamps_trips_velocity(dynamodb):
    """
    B8: competitors carry later timestamps and commit first. Previously
    neither request counted the other, so all 8 were approved. Velocity
    now counts any 5-minute window containing the transaction, so the
    burst is seen whichever request commits first.
    """
    from src.services.pipeline_service import PipelineService

    burst_size = 8
    results, commit_order = _run_interleaved_burst(
        burst_size,
        lambda index: datetime(2026, 12, 7, 12, 0, index, tzinfo=timezone.utc),
    )

    assert len(commit_order) == burst_size
    assert commit_order == list(reversed(range(burst_size)))

    # The same growth as the equal-timestamp burst: each committed
    # request counts every competitor committed before it.
    seen = [results[i]["velocity"]["recent_transactions"] for i in commit_order]
    assert seen == list(range(burst_size))

    threshold = PipelineService().velocity_engine.transaction_threshold
    flagged = [i for i in commit_order if results[i]["decision"]["velocity_violation"]]
    assert len(flagged) == burst_size - threshold
    for i in flagged:
        assert results[i]["decision"]["decision"] != "APPROVE", i


# ----------------------------------------------------------------------
# B3: declined transactions are recorded but not learned
# ----------------------------------------------------------------------


def _establish_customer(pipeline, count=3):
    for index in range(count):
        pipeline.process_existing_transaction(
            make_transaction(
                reference=f"NORMAL-{index}",
                transaction_time=datetime(2026, 12, 7, 10, index * 10, tzinfo=timezone.utc),
            )
        )


def _fraudulent_transaction(reference="FRAUD-1", hour=2):
    return make_transaction(
        reference=reference,
        amount=900000,
        payment_method="USSD",
        device_type="ROOTED-ANDROID",
        location="Unknown",
        ip_address="45.1.2.3",
        merchant_name="CryptoXchange",
        merchant_category="Entertainment",
        status="FAILED",
        transaction_time=datetime(2026, 12, 7, hour, 30, tzinfo=timezone.utc),
    )


def test_declined_transaction_is_recorded_but_not_learned(dynamodb):
    from src.repositories.customer_profile_repository import (
        CustomerProfileRepository,
    )
    from src.services.pipeline_service import PipelineService

    pipeline = PipelineService()
    _establish_customer(pipeline)
    before = CustomerProfileRepository().get_profile(1001, consistent_read=True)

    result = pipeline.process_existing_transaction(_fraudulent_transaction())

    assert result["decision"]["decision"] == "DECLINE"

    # The transaction and its decision are on record.
    assert count(dynamodb, "Transactions") == 4
    stored = raw_item(
        dynamodb, "FraudResults", {"transaction_reference": {"S": "FRAUD-1"}}
    )
    assert stored["decision"] == {"S": "DECLINE"}

    # The profile's learned behaviour is untouched; only the version moves.
    after = CustomerProfileRepository().get_profile(1001, consistent_read=True)
    assert after.version == before.version + 1
    for field in (
        "total_transactions",
        "total_amount",
        "highest_amount",
        "failed_transactions",
        "known_devices",
        "known_locations",
        "known_ips",
        "known_merchants",
        "known_payment_methods",
        "recent_transactions",
    ):
        assert getattr(after, field) == getattr(before, field), field
    assert "ROOTED-ANDROID" not in after.known_devices
    assert "45.1.2.3" not in after.known_ips


def test_repeat_fraud_attempt_is_still_treated_as_unfamiliar(dynamodb):
    """Before B3, the first attempt taught the profile its device and IP."""
    from src.services.pipeline_service import PipelineService

    pipeline = PipelineService()
    _establish_customer(pipeline)

    first = pipeline.process_existing_transaction(_fraudulent_transaction("FRAUD-1", hour=2))
    second = pipeline.process_existing_transaction(_fraudulent_transaction("FRAUD-2", hour=3))

    for result in (first, second):
        reasons = result["fraud_result"].reasons
        assert result["decision"]["decision"] == "DECLINE"
        assert "New Device" in reasons
        assert "New IP Address" in reasons
    assert second["fraud_result"].risk_score == first["fraud_result"].risk_score


def test_first_ever_transaction_declined_creates_an_empty_profile(dynamodb):
    """A brand-new customer whose first transaction is declined learns nothing."""
    from src.repositories.customer_profile_repository import (
        CustomerProfileRepository,
    )
    from src.services.pipeline_service import PipelineService

    result = PipelineService().process_existing_transaction(_fraudulent_transaction())

    assert result["decision"]["decision"] == "DECLINE"
    profile = CustomerProfileRepository().get_profile(1001, consistent_read=True)
    assert profile.version == 1
    assert profile.total_transactions == 0
    assert profile.known_devices == []
    assert profile.known_ips == []
    assert count(dynamodb, "Transactions") == 1
