"""Accuracy report (P5): metric definitions and the DynamoDB scan."""

from datetime import datetime, timezone
from unittest.mock import patch

import boto3
import pytest

from scripts import accuracy_report as report_module
from scripts.accuracy_report import compute_report, render

FLAGGED = "flagged (REVIEW or DECLINE)"
BLOCKED = "blocked (DECLINE)"


def item(ref, decision, outcome=None, client="hostcap", evaluated="2026-12-05T10:00:00+00:00"):
    result = {"transaction_reference": ref, "decision": decision, "evaluated_at": evaluated}
    if client:
        result["client_id"] = client
    if outcome:
        result["feedback_outcome"] = outcome
    return result


SAMPLE = [
    item("1", "DECLINE", "CONFIRMED_FRAUD"),  # blocked fraud
    item("2", "REVIEW", "CHARGEBACK"),        # flagged fraud, not blocked
    item("3", "APPROVE", "CONFIRMED_FRAUD"),  # missed fraud
    item("4", "REVIEW", "LEGITIMATE"),        # flagged legit
    item("5", "APPROVE", "LEGITIMATE"),
    item("6", "APPROVE", "LEGITIMATE"),
    item("7", "DECLINE", "LEGITIMATE"),       # blocked legit
    item("8", "APPROVE"),                     # no feedback
]


def test_metrics_follow_their_definitions():
    report = compute_report(SAMPLE)

    assert report["evaluated"] == 7
    assert report["actual_fraud"] == 3 and report["actual_legitimate"] == 4
    assert report["unlabelled"] == 1

    flagged = report["policies"][FLAGGED]
    assert (flagged["true_positive"], flagged["false_positive"], flagged["false_negative"], flagged["true_negative"]) == (2, 2, 1, 2)
    assert flagged["catch_rate"] == pytest.approx(2 / 3)
    assert flagged["precision"] == pytest.approx(2 / 4)
    assert flagged["false_positive_rate"] == pytest.approx(2 / 4)

    blocked = report["policies"][BLOCKED]
    assert (blocked["true_positive"], blocked["false_positive"], blocked["false_negative"], blocked["true_negative"]) == (1, 1, 2, 3)
    assert blocked["catch_rate"] == pytest.approx(1 / 3)
    assert blocked["precision"] == pytest.approx(1 / 2)
    assert blocked["false_positive_rate"] == pytest.approx(1 / 4)


def test_unlabelled_can_be_counted_as_legitimate():
    report = compute_report(SAMPLE, unlabelled_as_legitimate=True)

    assert report["evaluated"] == 8 and report["actual_legitimate"] == 5
    assert report["policies"][FLAGGED]["true_negative"] == 3


def test_filters_by_client_and_date():
    items = SAMPLE + [
        item("9", "DECLINE", "CONFIRMED_FRAUD", client="other"),
        item("10", "DECLINE", "CONFIRMED_FRAUD", client=None),  # legacy
        item("11", "DECLINE", "CONFIRMED_FRAUD", evaluated="2026-11-01T00:00:00+00:00"),
    ]

    assert compute_report(items, client="other")["evaluated"] == 1
    assert compute_report(items, client="legacy")["evaluated"] == 1
    since = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert compute_report(items, client="hostcap", since=since)["evaluated"] == 7


def test_ratios_are_undefined_rather_than_zero_without_data():
    report = compute_report([item("1", "APPROVE", "LEGITIMATE")])

    flagged = report["policies"][FLAGGED]
    assert flagged["catch_rate"] is None
    assert flagged["precision"] is None
    assert flagged["false_positive_rate"] == 0


def test_render_handles_no_outcomes_and_small_samples():
    assert "No outcomes yet" in render(compute_report([item("1", "APPROVE")]), "t")
    text = render(compute_report(SAMPLE), "t")
    assert "catch rate" in text and "66.7%" in text
    assert "early indications" in text


def test_main_scans_the_table(monkeypatch, capsys):
    moto = pytest.importorskip("moto")
    for name, value in {
        "AWS_DEFAULT_REGION": "eu-west-1",
        "AWS_ACCESS_KEY_ID": "testing",
        "AWS_SECRET_ACCESS_KEY": "testing",
    }.items():
        monkeypatch.setenv(name, value)

    with moto.mock_aws():
        resource = boto3.resource("dynamodb", region_name="eu-west-1")
        table = resource.create_table(
            TableName="FraudResults-staging",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "transaction_reference", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "transaction_reference", "KeyType": "HASH"}],
        )
        for entry in SAMPLE:
            table.put_item(Item=entry)

        with patch.object(report_module.boto3, "resource", return_value=resource):
            assert report_module.main(["--env", "staging", "--client", "hostcap"]) == 0

    output = capsys.readouterr().out
    assert "Transactions with an outcome: 7" in output
    assert "66.7%" in output
