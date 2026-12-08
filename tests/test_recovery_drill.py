"""Recovery drill (P7): guards and the full restore-verify-clean-up flow."""

from datetime import datetime, timezone

import boto3
import pytest

from scripts import recovery_drill as drill

moto = pytest.importorskip("moto")

NOW = datetime(2026, 12, 8, 17, 0, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "name", ["FraudResults", "Transactions", "CustomerProfiles-prod", "Other-staging", "FraudResults-staging-drill-x"]
)
def test_only_known_staging_tables_are_accepted(name):
    with pytest.raises(drill.DrillError):
        drill.check_source(name)


def test_staging_tables_map_to_their_keys():
    assert drill.check_source("Transactions-staging") == ["customer_id", "transaction_key"]
    assert drill.check_source("FraudResults-staging") == ["transaction_reference"]


def test_scratch_names_are_marked_and_timestamped():
    assert drill.drill_table_name("FraudResults-staging", NOW) == "FraudResults-staging-drill-20261208T170000"


@pytest.fixture
def client(monkeypatch):
    for name, value in {
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)
    with moto.mock_aws():
        client = boto3.client("dynamodb", region_name="eu-west-1")
        client.create_table(
            TableName="FraudResults-staging",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "transaction_reference", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "transaction_reference", "KeyType": "HASH"}],
        )
        for index in range(25):
            client.put_item(
                TableName="FraudResults-staging",
                Item={"transaction_reference": {"S": f"REF-{index}"}, "decision": {"S": "APPROVE"}},
            )
        yield client


def enable_pitr(client):
    client.update_continuous_backups(
        TableName="FraudResults-staging",
        PointInTimeRecoverySpecification={"PointInTimeRecoveryEnabled": True},
    )


def tables(client):
    return set(client.list_tables()["TableNames"])


def run(client, **kwargs):
    return drill.run_drill(
        client, "FraudResults-staging", now=NOW, poll_seconds=0, sleep=lambda s: None, log=lambda m: None, **kwargs
    )


def test_drill_restores_verifies_and_cleans_up(client):
    enable_pitr(client)

    result = run(client)

    assert result["passed"] is True
    assert result["source_items"] == result["restored_items"] == 25
    assert result["missing_in_copy"] == result["only_in_copy"] == 0
    assert result["target"] == "FraudResults-staging-drill-20261208T170000"
    # The scratch copy is gone; the source is untouched.
    assert tables(client) == {"FraudResults-staging"}
    assert client.scan(TableName="FraudResults-staging", Select="COUNT")["Count"] == 25


def test_keep_leaves_the_scratch_copy_for_inspection(client):
    enable_pitr(client)

    result = run(client, keep=True)

    assert result["target"] in tables(client)


def test_drill_refuses_when_pitr_is_off(client):
    with pytest.raises(drill.DrillError, match="not enabled"):
        run(client)
    assert tables(client) == {"FraudResults-staging"}


def test_a_failed_restore_reports_the_real_error_and_deletes_nothing(client, monkeypatch):
    enable_pitr(client)
    deleted = []
    monkeypatch.setattr(client, "restore_table_to_point_in_time", lambda **kw: (_ for _ in ()).throw(RuntimeError("restore refused")))
    monkeypatch.setattr(client, "delete_table", lambda **kw: deleted.append(kw))

    with pytest.raises(RuntimeError, match="restore refused"):
        run(client)
    assert deleted == []


def test_mismatched_copy_fails_the_drill(client, monkeypatch):
    enable_pitr(client)
    real_all_keys = drill.all_keys
    calls = []

    def fewer_in_copy(c, table, key_names):
        keys = real_all_keys(c, table, key_names)
        calls.append(table)
        return set(list(keys)[:-1]) if "-drill-" in table else keys

    monkeypatch.setattr(drill, "all_keys", fewer_in_copy)

    result = run(client)

    assert result["passed"] is False
    assert result["missing_in_copy"] == 1


def test_wait_active_times_out():
    class Stuck:
        def describe_table(self, TableName):
            return {"Table": {"TableStatus": "CREATING"}}

    ticks = iter(range(0, 1000, 10))
    with pytest.raises(drill.DrillError, match="not ACTIVE"):
        drill.wait_active(Stuck(), "t", timeout_seconds=30, poll_seconds=0, clock=lambda: next(ticks), sleep=lambda s: None)
