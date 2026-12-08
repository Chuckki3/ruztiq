"""Change-set guard for automated deploys, using change sets seen on staging."""

import json

import pytest

from scripts.check_changeset import main, review


def change(action, logical_id, kind, replacement=None):
    resource = {"Action": action, "LogicalResourceId": logical_id, "ResourceType": kind}
    if replacement is not None:
        resource["Replacement"] = replacement
    return {"Type": "Resource", "ResourceChange": resource}


# The real change sets reviewed by hand on 2026-12-07/08.
PER_CLIENT_KEYS = [
    change("Add", "ApiClientsTable", "AWS::DynamoDB::Table"),
    change("Modify", "FraudDetectionFunction", "AWS::Lambda::Function", "False"),
    change("Modify", "RuztIQApiAuthorizerFunctionRole", "AWS::IAM::Role", "False"),
    change("Modify", "RuztIQApiAuthorizerFunction", "AWS::Lambda::Function", "False"),
    change("Modify", "ServerlessRestApiRuztIQApiAuthorizerAuthorizerPermission", "AWS::Lambda::Permission", "Conditional"),
    change("Modify", "ServerlessRestApi", "AWS::ApiGateway::RestApi", "False"),
]
FEEDBACK_ROUTE = [
    change("Add", "FraudDetectionFunctionRecordFeedbackPermissionProd", "AWS::Lambda::Permission"),
    change("Add", "ServerlessRestApiDeploymentf0271ce2e8", "AWS::ApiGateway::Deployment"),
    change("Modify", "FraudDetectionFunctionRole", "AWS::IAM::Role", "False"),
    change("Modify", "ServerlessRestApiProdStage", "AWS::ApiGateway::Stage", "False"),
    change("Modify", "ServerlessRestApi", "AWS::ApiGateway::RestApi", "False"),
    change("Remove", "ServerlessRestApiDeployment72a5872ff1", "AWS::ApiGateway::Deployment"),
]


@pytest.mark.parametrize("changes", [PER_CLIENT_KEYS, FEEDBACK_ROUTE, []])
def test_change_sets_approved_by_hand_pass(changes):
    allowed, blocked = review({"Changes": changes})
    assert blocked == []
    assert len(allowed) == len(changes)


@pytest.mark.parametrize(
    "dangerous",
    [
        change("Modify", "FraudResultsTable", "AWS::DynamoDB::Table", "True"),
        change("Modify", "TransactionsTable", "AWS::DynamoDB::Table", "Conditional"),
        change("Remove", "CustomerProfilesTable", "AWS::DynamoDB::Table"),
        change("Remove", "AlarmEmailSubscription", "AWS::SNS::Subscription"),
        change("Modify", "AlarmEmailSubscription", "AWS::SNS::Subscription", "True"),
        change("Modify", "FraudDetectionFunction", "AWS::Lambda::Function", "True"),
        change("Modify", "FraudDetectionFunction", "AWS::Lambda::Function", "Conditional"),
        change("Remove", "ApiClientsTable", "AWS::DynamoDB::Table"),
        change("Remove", "AlarmTopic", "AWS::SNS::Topic"),
        change("Import", "Something", "AWS::DynamoDB::Table"),
        change("Modify", "ServerlessRestApi", "AWS::ApiGateway::RestApi"),  # missing Replacement
    ],
)
def test_any_dangerous_change_blocks_the_whole_deploy(dangerous):
    allowed, blocked = review({"Changes": PER_CLIENT_KEYS + [dangerous]})
    assert blocked == [
        {
            "action": dangerous["ResourceChange"]["Action"],
            "logical_id": dangerous["ResourceChange"]["LogicalResourceId"],
            "type": dangerous["ResourceChange"]["ResourceType"],
            "replacement": dangerous["ResourceChange"].get("Replacement") or "N/A",
        }
    ]


def test_cli_exit_codes_and_report(tmp_path, capsys):
    safe = tmp_path / "safe.json"
    safe.write_text(json.dumps({"Changes": FEEDBACK_ROUTE}))
    unsafe = tmp_path / "unsafe.json"
    unsafe.write_text(json.dumps({"Changes": FEEDBACK_ROUTE + [change("Remove", "FraudResultsTable", "AWS::DynamoDB::Table")]}))

    assert main([str(safe)]) == 0
    assert "Safe to execute: 6 change(s)" in capsys.readouterr().out
    assert main([str(unsafe)]) == 1
    out = capsys.readouterr().out
    assert "| BLOCKED | Remove | FraudResultsTable |" in out
    assert "nothing was deployed" in out
