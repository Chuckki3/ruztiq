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
