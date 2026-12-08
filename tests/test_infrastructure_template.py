"""
Guards for infrastructure/template.yaml, samconfig.toml and deploy.sh.

The most important property: with default parameters (production) the
DynamoDB tables keep exactly their current physical names. Renaming a
table makes CloudFormation replace it, which would strand production data.
"""

import os
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

from tests.cfn_template import Intrinsic, Resolver, load_template

ROOT = Path(__file__).resolve().parents[1]
# Tables that hold production data today: their names must never change.
EXISTING_PRODUCTION_TABLES = {"Transactions", "CustomerProfiles", "FraudResults"}
# Added for per-client API keys (P3).
PRODUCTION_TABLES = EXISTING_PRODUCTION_TABLES | {"ApiClients"}

# Properties that set a fixed physical name. Each must be scoped to the
# environment, or two stacks in one account would collide.
PHYSICAL_NAME_PROPERTIES = {
    "TableName",
    "FunctionName",
    "AlarmName",
    "RoleName",
    "LogGroupName",
    "TopicName",
    "QueueName",
    "Name",
    "StateMachineName",
    "BucketName",
}


@pytest.fixture(scope="module")
def template():
    return load_template()


def tables(resolver):
    return {
        logical_id: properties
        for logical_id, properties in resolver.resources("AWS::DynamoDB::Table")
    }


# ----------------------------------------------------------------------
# Production stays exactly as it is
# ----------------------------------------------------------------------


def test_production_table_names_are_unchanged(template):
    production = Resolver(template)  # defaults only, as deploy.sh does

    names = {properties["TableName"] for properties in tables(production).values()}

    assert names == PRODUCTION_TABLES


def test_production_tables_keep_their_protections(template):
    production = Resolver(template)

    for logical_id, properties in tables(production).items():
        assert properties["DeletionProtectionEnabled"] is True, logical_id
        assert properties["PointInTimeRecoverySpecification"] == {
            "PointInTimeRecoveryEnabled": True
        }, logical_id
        assert properties["BillingMode"] == "PAY_PER_REQUEST", logical_id
        resource = template["Resources"][logical_id]
        assert resource["DeletionPolicy"] == "Retain", logical_id
        assert resource["UpdateReplacePolicy"] == "Retain", logical_id


def test_resource_name_suffix_defaults_to_empty(template):
    parameter = template["Parameters"]["ResourceNameSuffix"]
    assert parameter["Default"] == ""


# ----------------------------------------------------------------------
# Staging is fully separate
# ----------------------------------------------------------------------


def test_staging_tables_are_separate_and_removable(template):
    staging = Resolver(template, {"ResourceNameSuffix": "-staging"})

    staging_tables = tables(staging)
    names = {properties["TableName"] for properties in staging_tables.values()}

    assert names == {f"{name}-staging" for name in PRODUCTION_TABLES}
    assert names.isdisjoint(PRODUCTION_TABLES)
    for properties in staging_tables.values():
        assert properties["DeletionProtectionEnabled"] is False


def test_key_schemas_are_identical_across_environments(template):
    production = tables(Resolver(template))
    staging = tables(Resolver(template, {"ResourceNameSuffix": "-staging"}))

    for logical_id in production:
        for key in ("AttributeDefinitions", "KeySchema", "BillingMode"):
            assert production[logical_id][key] == staging[logical_id][key]


@pytest.mark.parametrize("suffix", ["-staging", "-demo", "-pilot-hostcap"])
def test_suffix_pattern_accepts_environment_names(template, suffix):
    import re

    pattern = template["Parameters"]["ResourceNameSuffix"]["AllowedPattern"]
    assert re.fullmatch(pattern, suffix)


@pytest.mark.parametrize("suffix", ["staging", "-Staging", "-", "-a b", "-" + "x" * 21])
def test_suffix_pattern_rejects_bad_names(template, suffix):
    import re

    pattern = template["Parameters"]["ResourceNameSuffix"]["AllowedPattern"]
    assert not re.fullmatch(pattern, suffix)


def test_every_fixed_physical_name_is_environment_scoped(template):
    """No resource may hardcode a name two stacks in one account would share."""
    for logical_id, resource in template["Resources"].items():
        for prop, value in (resource.get("Properties") or {}).items():
            if prop not in PHYSICAL_NAME_PROPERTIES:
                continue
            assert isinstance(value, Intrinsic) and value.tag == "Sub", (
                f"{logical_id}.{prop} is a fixed name: {value!r}"
            )
            assert (
                "${ResourceNameSuffix}" in value.value
                or "${AWS::StackName}" in value.value
            ), f"{logical_id}.{prop} is not environment-scoped: {value.value}"


# ----------------------------------------------------------------------
# Secrets and permissions follow the environment
# ----------------------------------------------------------------------


def test_authorizer_reads_the_secret_its_policy_allows(template):
    authorizer = template["Resources"]["RuztIQApiAuthorizerFunction"]["Properties"]

    secret_env = authorizer["Environment"]["Variables"]["API_AUTH_SECRET_NAME"]
    assert secret_env == Intrinsic("Ref", "ApiAuthSecretArn")

    allowed = [
        resource
        for policy in authorizer["Policies"]
        if isinstance(policy, dict)
        for statement in policy.get("Statement", [])
        if "secretsmanager:GetSecretValue" in statement.get("Action", [])
        for resource in statement["Resource"]
    ]
    assert allowed == [Intrinsic("Ref", "ApiAuthSecretArn")]


def test_lambda_table_permissions_and_env_point_at_this_stacks_tables(template):
    function = template["Resources"]["FraudDetectionFunction"]["Properties"]

    env = function["Environment"]["Variables"]
    assert env["TRANSACTIONS_TABLE"] == Intrinsic("Ref", "TransactionsTable")
    assert env["CUSTOMER_PROFILES_TABLE"] == Intrinsic("Ref", "CustomerProfilesTable")
    assert env["FRAUD_RESULTS_TABLE"] == Intrinsic("Ref", "FraudResultsTable")

    dynamodb_resources = [
        resource
        for policy in function["Policies"]
        if isinstance(policy, dict)
        for statement in policy.get("Statement", [])
        if any(action.startswith("dynamodb:") for action in statement.get("Action", []))
        for resource in statement["Resource"]
    ]
    assert set(dynamodb_resources) == {
        Intrinsic("GetAtt", "TransactionsTable.Arn"),
        Intrinsic("GetAtt", "CustomerProfilesTable.Arn"),
        Intrinsic("GetAtt", "FraudResultsTable.Arn"),
    }


# ----------------------------------------------------------------------
# samconfig.toml and deploy.sh
# ----------------------------------------------------------------------


def test_samconfig_environments_use_separate_stacks():
    config = tomllib.loads((ROOT / "infrastructure" / "samconfig.toml").read_text())

    production = config["default"]["deploy"]["parameters"]
    staging = config["staging"]["deploy"]["parameters"]

    assert production["stack_name"] == "sentineliq"
    assert staging["stack_name"] != production["stack_name"]
    assert staging["s3_prefix"] != production["s3_prefix"]
    assert staging["confirm_changeset"] is True
    for environment in (production, staging):
        assert "parameter_overrides" not in environment


@pytest.fixture
def fake_sam(tmp_path):
    """A stand-in `sam` that records its arguments instead of deploying."""
    log = tmp_path / "sam.log"
    sam = tmp_path / "sam"
    sam.write_text(f'#!/bin/bash\nprintf "%s\\n" "$*" >> "{log}"\n')
    sam.chmod(sam.stat().st_mode | stat.S_IEXEC)
    return tmp_path, log


def run_deploy(fake_sam, environment=None, secret_arn=None):
    bin_dir, log = fake_sam
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    if secret_arn is not None:
        env["API_AUTH_SECRET_ARN"] = secret_arn
    args = ["bash", str(ROOT / "infrastructure" / "deploy.sh")]
    if environment:
        args.append(environment)
    result = subprocess.run(args, env=env, capture_output=True, text=True, cwd=ROOT)
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


PROD_SECRET = "arn:aws:secretsmanager:eu-west-1:111111111111:secret:sentineliq/api/auth-AbCdEf"
STAGING_SECRET = "arn:aws:secretsmanager:eu-west-1:111111111111:secret:ruztiq/staging/api/auth-XyZ123"


def test_deploy_defaults_to_production_without_a_suffix(fake_sam):
    result, calls = run_deploy(fake_sam, secret_arn=PROD_SECRET)

    assert result.returncode == 0, result.stderr
    deploy = next(call for call in calls if call.startswith("deploy"))
    assert "--config-env default" in deploy
    assert f"ApiAuthSecretArn={PROD_SECRET}" in deploy
    assert "ResourceNameSuffix" not in deploy


def test_deploy_staging_uses_staging_config_and_suffix(fake_sam):
    result, calls = run_deploy(fake_sam, "staging", STAGING_SECRET)

    assert result.returncode == 0, result.stderr
    deploy = next(call for call in calls if call.startswith("deploy"))
    assert "--config-env staging" in deploy
    assert "ResourceNameSuffix=-staging" in deploy


def test_deploy_staging_refuses_a_non_staging_secret(fake_sam):
    result, calls = run_deploy(fake_sam, "staging", PROD_SECRET)

    assert result.returncode != 0
    assert "must name a staging secret" in result.stderr
    assert calls == []


@pytest.mark.parametrize("environment", [None, "staging"])
def test_deploy_refuses_without_a_secret(fake_sam, environment):
    result, calls = run_deploy(fake_sam, environment)

    assert result.returncode != 0
    assert calls == []


def test_deploy_refuses_unknown_environments(fake_sam):
    result, calls = run_deploy(fake_sam, "prod", PROD_SECRET)

    assert result.returncode != 0
    assert "Unknown environment" in result.stderr
    assert calls == []


def test_custom_metrics_namespace_is_per_environment(template):
    from src.services.metrics_service import MetricsService

    def namespace(resolver):
        function = dict(resolver.resources("AWS::Serverless::Function"))["FraudDetectionFunction"]
        return function["Environment"]["Variables"]["METRICS_NAMESPACE"]

    assert namespace(Resolver(template)) == "RuztIQ"
    assert namespace(Resolver(template, {"ResourceNameSuffix": "-staging"})) == "RuztIQ-staging"
    # Without the variable (local runs, tests) the production name is kept.
    assert MetricsService.NAMESPACE == "RuztIQ"


def test_deploy_script_is_executable():
    """The docs say ./infrastructure/deploy.sh; git must keep the +x bit."""
    script = ROOT / "infrastructure" / "deploy.sh"
    mode = subprocess.run(
        ["git", "ls-files", "-s", str(script)],
        capture_output=True, text=True, cwd=ROOT,
    ).stdout.split()
    if mode:
        assert mode[0] == "100755"
    assert os.access(script, os.X_OK)


def test_authorizer_can_only_read_its_own_api_clients_table(template):
    authorizer = template["Resources"]["RuztIQApiAuthorizerFunction"]["Properties"]

    dynamodb_statements = [
        statement
        for policy in authorizer["Policies"]
        if isinstance(policy, dict)
        for statement in policy.get("Statement", [])
        if any(action.startswith("dynamodb:") for action in statement.get("Action", []))
    ]
    assert dynamodb_statements == [
        {
            "Effect": "Allow",
            "Action": ["dynamodb:GetItem"],
            "Resource": [Intrinsic("GetAtt", "ApiClientsTable.Arn")],
        }
    ]

    env = authorizer["Environment"]["Variables"]
    assert env["API_CLIENTS_TABLE"] == Intrinsic("Ref", "ApiClientsTable")
    assert env["ALLOW_LEGACY_TOKEN"] == Intrinsic("Ref", "AllowLegacySharedToken")


def test_legacy_shared_token_stays_enabled_by_default(template):
    """Deploying P3 must not lock out callers still using the shared token."""
    parameter = template["Parameters"]["AllowLegacySharedToken"]
    assert parameter["Default"] == "true"
    assert parameter["AllowedValues"] == ["true", "false"]


# ----------------------------------------------------------------------
# Alarm notifications (P4)
# ----------------------------------------------------------------------


def alarms(template):
    return {
        logical_id: resource["Properties"]
        for logical_id, resource in template["Resources"].items()
        if resource["Type"] == "AWS::CloudWatch::Alarm"
    }


def test_every_alarm_notifies_on_alarm_and_recovery(template):
    found = alarms(template)

    assert len(found) == 7
    for logical_id, properties in found.items():
        assert properties["AlarmActions"] == [Intrinsic("Ref", "AlarmTopic")], logical_id
        assert properties["OKActions"] == [Intrinsic("Ref", "AlarmTopic")], logical_id


@pytest.mark.parametrize("metric", ["Errors", "Throttles"])
def test_both_lambdas_have_error_and_throttle_alarms(template, metric):
    watched = {
        properties["Dimensions"][0]["Value"]
        for properties in alarms(template).values()
        if properties["Namespace"] == "AWS/Lambda" and properties["MetricName"] == metric
    }
    assert watched == {
        Intrinsic("Ref", "FraudDetectionFunction"),
        Intrinsic("Ref", "RuztIQApiAuthorizerFunction"),
    }


def test_email_subscription_exists_only_when_an_address_is_given(template):
    subscription = template["Resources"]["AlarmEmailSubscription"]
    assert subscription["Condition"] == "HasAlarmEmail"
    assert subscription["Properties"]["Protocol"] == "email"

    assert Resolver(template).conditions["HasAlarmEmail"] is False
    with_email = Resolver(template, {"AlarmEmail": "ops@example.com"})
    assert with_email.conditions["HasAlarmEmail"] is True
    # Production keeps its existing condition regardless of the email.
    assert with_email.conditions["IsProduction"] is True


@pytest.mark.parametrize(
    "value,valid",
    [
        ("", True),
        ("ops@example.com", True),
        ("first.last+ruztiq@hostcap.io", True),
        ("not-an-email", False),
        ("two@addresses.com,three@x.com", False),
        ("has space@example.com", False),
    ],
)
def test_alarm_email_pattern(template, value, valid):
    import re

    pattern = template["Parameters"]["AlarmEmail"]["AllowedPattern"]
    assert bool(re.fullmatch(pattern, value)) is valid


def test_no_email_address_is_committed():
    import re

    tracked = subprocess.run(
        ["git", "ls-files", "infrastructure"], capture_output=True, text=True, cwd=ROOT
    ).stdout.split()
    for name in tracked or ["infrastructure/template.yaml", "infrastructure/samconfig.toml"]:
        text = (ROOT / name).read_text(errors="ignore")
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text.replace("ops@example.com", "")), name


def test_deploy_passes_alarm_email_when_set(fake_sam):
    bin_dir, log = fake_sam
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": os.environ.get("HOME", "/tmp"),
        "API_AUTH_SECRET_ARN": STAGING_SECRET,
        "ALARM_EMAIL": "ops@example.com",
    }
    result = subprocess.run(
        ["bash", str(ROOT / "infrastructure" / "deploy.sh"), "staging"],
        env=env, capture_output=True, text=True, cwd=ROOT,
    )

    assert result.returncode == 0, result.stderr
    deploy = next(call for call in log.read_text().splitlines() if call.startswith("deploy"))
    assert "AlarmEmail=ops@example.com" in deploy


def test_deploy_warns_when_alarm_email_missing(fake_sam):
    result, calls = run_deploy(fake_sam, "staging", STAGING_SECRET)

    assert result.returncode == 0
    assert "alarms will notify nobody" in result.stderr
    deploy = next(call for call in calls if call.startswith("deploy"))
    assert "AlarmEmail" not in deploy


# ----------------------------------------------------------------------
# Log retention
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "function,log_group",
    [
        ("RuztIQApiAuthorizerFunction", "AuthorizerLogGroup"),
        ("FraudDetectionFunction", "FraudDetectionLogGroup"),
    ],
)
def test_each_lambda_logs_to_a_stack_owned_group_with_retention(template, function, log_group):
    properties = template["Resources"][function]["Properties"]
    assert properties["LoggingConfig"] == {"LogGroup": Intrinsic("Ref", log_group)}

    group = template["Resources"][log_group]
    assert group["Type"] == "AWS::Logs::LogGroup"
    assert group["Properties"]["RetentionInDays"] == Intrinsic("Ref", "LogRetentionDays")
    assert group["DeletionPolicy"] == "Retain"

    # Never the implicit /aws/lambda/<name> group, which already exists.
    name = Resolver(template, stack_name="ruztiq-staging").resolve(
        group["Properties"]["LogGroupName"]
    )
    assert name.startswith("/ruztiq/ruztiq-staging/")


def test_log_retention_defaults_to_90_days(template):
    parameter = template["Parameters"]["LogRetentionDays"]
    assert parameter["Default"] == 90
    assert 90 in parameter["AllowedValues"]


# ----------------------------------------------------------------------
# Feedback endpoint (P5)
# ----------------------------------------------------------------------


def test_feedback_route_requires_the_authorizer(template):
    events = template["Resources"]["FraudDetectionFunction"]["Properties"]["Events"]
    routes = {
        (event["Properties"]["Path"], event["Properties"]["Method"]): event["Properties"]["Auth"]
        for event in events.values()
        if event["Type"] == "Api"
    }
    assert set(routes) == {("/score", "post"), ("/feedback", "post")}
    assert all(auth == {"Authorizer": "RuztIQApiAuthorizer"} for auth in routes.values())


def test_update_item_is_limited_to_fraud_results(template):
    function = template["Resources"]["FraudDetectionFunction"]["Properties"]
    updates = [
        statement
        for policy in function["Policies"]
        if isinstance(policy, dict)
        for statement in policy.get("Statement", [])
        if "dynamodb:UpdateItem" in statement.get("Action", [])
    ]
    assert updates == [
        {
            "Effect": "Allow",
            "Action": ["dynamodb:UpdateItem"],
            "Resource": [Intrinsic("GetAtt", "FraudResultsTable.Arn")],
        }
    ]
