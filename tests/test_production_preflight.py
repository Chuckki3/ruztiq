"""The production preflight is read-only by construction and its summary leaks nothing."""

import json
import stat
from datetime import datetime, timezone

import pytest

from scripts import production_preflight as pf


class Recorder:
    """Fake AWS client: answers from a dict and records every call."""

    def __init__(self, answers, pages=None):
        self.answers = answers
        self.pages = pages or {}
        self.calls = []

    def __getattr__(self, name):
        def call(**kwargs):
            self.calls.append(name)
            answer = self.answers[name]
            return answer(**kwargs) if callable(answer) else answer

        return call

    def get_paginator(self, name):
        recorder = self

        class Paginator:
            def paginate(self, **kwargs):
                recorder.calls.append(name)
                return recorder.pages[name]

        return Paginator()


def test_wrapper_refuses_anything_but_reads():
    client = pf.ReadOnlyClient(Recorder({"describe_stacks": {}}))
    client.describe_stacks()
    for name in ("execute_change_set", "update_stack", "delete_table", "create_change_set", "put_item", "update_item"):
        with pytest.raises(pf.NotReadOnly):
            getattr(client, name)


def test_redact_removes_account_ids_and_arns():
    text = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:sentineliq/api/auth-AbC in 123456789012"
    assert pf.redact(text) == "<arn> in <account>"


def test_rollback_copy_is_private_and_complete(tmp_path):
    cfn = Recorder({"get_template": {"TemplateBody": "Resources: {}\n"}})
    summary = {"parameters": {"ApiAuthSecretArn": "arn:aws:secretsmanager:eu-west-1:1:secret:x"}}
    path = pf.save_rollback(cfn, summary, tmp_path, now=datetime(2026, 12, 11, tzinfo=timezone.utc))

    assert path.name == "sentineliq-20261211T000000Z"
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert (path / "template.original").read_text() == "Resources: {}\n"
    assert json.loads((path / "parameters.json").read_text()) == summary["parameters"]
    assert stat.S_IMODE((path / "parameters.json").stat().st_mode) == 0o600
    # Never overwrites an earlier copy.
    with pytest.raises(FileExistsError):
        pf.save_rollback(cfn, summary, tmp_path, now=datetime(2026, 12, 11, tzinfo=timezone.utc))


def test_compare_ignores_sam_generated_resources():
    deployed = {
        "TransactionsTable": {"type": "AWS::DynamoDB::Table"},
        "FraudDetectionFunction": {"type": "AWS::Lambda::Function"},
        "FraudDetectionFunctionRole": {"type": "AWS::IAM::Role"},
        "ServerlessRestApi": {"type": "AWS::ApiGateway::RestApi"},
        "OldAlarm": {"type": "AWS::CloudWatch::Alarm"},
    }
    repo = {
        "TransactionsTable": "AWS::DynamoDB::Table",
        "FraudDetectionFunction": "AWS::Serverless::Function",
        "ApiClientsTable": "AWS::DynamoDB::Table",
    }
    assert pf.compare(deployed, repo) == {"would_add": ["ApiClientsTable"], "would_remove": ["OldAlarm"]}


def test_repo_template_against_september_stack_adds_only():
    # Logical IDs from the September template (main @ 771184f), as deployed.
    september = {
        name: {"type": kind}
        for name, kind in {
            "TransactionsTable": "AWS::DynamoDB::Table",
            "CustomerProfilesTable": "AWS::DynamoDB::Table",
            "FraudResultsTable": "AWS::DynamoDB::Table",
            "RuztIQApiAuthorizerFunction": "AWS::Lambda::Function",
            "FraudDetectionFunction": "AWS::Lambda::Function",
            "FraudDetectionFunctionErrorsAlarm": "AWS::CloudWatch::Alarm",
            "FraudDetectionFunctionThrottlesAlarm": "AWS::CloudWatch::Alarm",
            "ApiGateway5XXAlarm": "AWS::CloudWatch::Alarm",
            "ApiGateway4XXAlarm": "AWS::CloudWatch::Alarm",
            "ApiGatewayLatencyAlarm": "AWS::CloudWatch::Alarm",
            "RuztIQApiAuthorizerFunctionRole": "AWS::IAM::Role",
            "ServerlessRestApi": "AWS::ApiGateway::RestApi",
        }.items()
    }
    plan = pf.compare(september, pf.repo_resources("infrastructure/template.yaml"))
    assert plan["would_remove"] == []
    assert "ApiClientsTable" in plan["would_add"]


def test_end_to_end_with_fakes_uses_only_reads(tmp_path, capsys):
    clients = {
        "cloudformation": Recorder(
            {
                "describe_stacks": {
                    "Stacks": [
                        {
                            "StackStatus": "UPDATE_COMPLETE",
                            "LastUpdatedTime": "2026-09-24",
                            "Parameters": [{"ParameterKey": "ApiAuthSecretArn", "ParameterValue": "arn:aws:secretsmanager:eu-west-1:123456789012:secret:s"}],
                        }
                    ]
                },
                "get_template": {"TemplateBody": "{}"},
            },
            pages={"list_stack_resources": [{"StackResourceSummaries": [
                {"LogicalResourceId": "TransactionsTable", "ResourceType": "AWS::DynamoDB::Table", "ResourceStatus": "UPDATE_COMPLETE"}
            ]}]},
        ),
        "dynamodb": Recorder(
            {
                "describe_table": {"Table": {"TableStatus": "ACTIVE", "ItemCount": 7}},
                "describe_continuous_backups": {"ContinuousBackupsDescription": {"PointInTimeRecoveryDescription": {"PointInTimeRecoveryStatus": "ENABLED"}}},
            }
        ),
        "lambda": Recorder({"get_account_settings": {"AccountLimit": {"ConcurrentExecutions": 10, "UnreservedConcurrentExecutions": 10}}}),
        "service-quotas": Recorder({"list_requested_service_quota_change_history_by_quota": {"RequestedQuotas": [{"Status": "PENDING", "DesiredValue": 1000.0}]}}),
        "cloudwatch": Recorder({}, pages={"describe_alarms": [{"MetricAlarms": [{"AlarmName": "sentineliq-ApiGateway-5XX"}]}]}),
    }

    class Session:
        def client(self, name, region_name):
            assert region_name == "eu-west-1"
            return clients[name]

    code = pf.run(Session(), tmp_path, "infrastructure/template.yaml")
    out = capsys.readouterr().out

    assert code == 2  # concurrency gate not yet met
    assert "| Lambda concurrency limit >= 100 | NOT YET |" in out
    assert "| Transactions | ACTIVE | 7 | ENABLED |" in out
    assert "Quota request: PENDING -> 1000.0" in out
    assert "123456789012" not in out and "arn:aws" not in out
    for recorder in clients.values():
        assert all(call.startswith(pf.READ_ONLY_PREFIXES) for call in recorder.calls), recorder.calls
