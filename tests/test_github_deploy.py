"""
Automated staging deploys: the OIDC roles template and the workflow keep
their security properties (no stored keys, staging-only scope, safety check
before execute).
"""

from pathlib import Path

import pytest
import yaml

from tests.cfn_template import Intrinsic, Resolver, load_template

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "infrastructure" / "github-deploy-roles.yaml"
WORKFLOW = ROOT / ".github" / "workflows" / "deploy-staging.yml"


@pytest.fixture(scope="module")
def roles():
    return load_template(ROLES.read_text())


@pytest.fixture(scope="module")
def resolved(roles):
    resolver = Resolver(roles, stack_name="ruztiq-github-deploy-staging")
    resolver.values.update({"AWS::AccountId": "123456789012", "AWS::Partition": "aws"})
    return resolver


def statements(resolved, role):
    properties = resolved.resolve(resolved.template["Resources"][role]["Properties"])
    return [s for policy in properties["Policies"] for s in policy["PolicyDocument"]["Statement"]]


def as_list(value):
    return value if isinstance(value, list) else [value]


# ----------------------------------------------------------------------
# Trust: only this repository's staging environment, via OIDC
# ----------------------------------------------------------------------


def test_deploy_role_trusts_only_the_staging_environment_of_this_repo(resolved):
    trust = resolved.resolve(resolved.template["Resources"]["DeployRole"]["Properties"]["AssumeRolePolicyDocument"])
    (statement,) = trust["Statement"]

    assert statement["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert statement["Principal"]["Federated"].endswith(":oidc-provider/token.actions.githubusercontent.com")
    conditions = statement["Condition"]["StringEquals"]
    assert conditions["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    # Exact match: no wildcard that would admit branches, forks or PRs.
    # GitHub's subject carries the permanent owner and repository IDs, so a
    # renamed or recreated repository with the same name cannot match.
    assert (
        conditions["token.actions.githubusercontent.com:sub"]
        == "repo:Chuckki3@143392252/ruztiq@1316677999:environment:staging"
    )


def test_execution_role_is_only_for_cloudformation_in_this_account(resolved):
    trust = resolved.resolve(
        resolved.template["Resources"]["CloudFormationExecutionRole"]["Properties"]["AssumeRolePolicyDocument"]
    )
    (statement,) = trust["Statement"]
    assert statement["Principal"] == {"Service": "cloudformation.amazonaws.com"}
    assert statement["Condition"]["StringEquals"]["aws:SourceAccount"] == "123456789012"


def test_template_refuses_to_target_production(roles):
    rule = roles["Rules"]["NeverProduction"]["Assertions"][0]["Assert"]
    assert rule == Intrinsic("Not", [Intrinsic("Equals", [Intrinsic("Ref", "TargetStackName"), "sentineliq"])])
    assert roles["Parameters"]["ResourceNameSuffix"]["AllowedPattern"] == "^-[a-z0-9-]{1,20}$"


# ----------------------------------------------------------------------
# Permissions: scoped to the staging stack and its resources
# ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["DeployRole", "CloudFormationExecutionRole"])
def test_no_statement_grants_wildcard_actions_on_every_resource(resolved, role):
    for statement in statements(resolved, role):
        actions = as_list(statement["Action"])
        resources = as_list(statement["Resource"])
        if "*" in resources:
            assert all(not action.endswith("*") for action in actions), statement
            assert set(actions) <= {
                "cloudformation:ValidateTemplate",
                "cloudformation:GetTemplateSummary",
                "logs:DescribeLogGroups",
                "cloudwatch:DescribeAlarms",
            }, statement


def test_execution_role_resources_are_named_for_staging(resolved):
    for statement in statements(resolved, "CloudFormationExecutionRole"):
        for resource in as_list(statement["Resource"]):
            if resource == "*" or resource.endswith(":aws:transform/Serverless-2016-10-31"):
                continue
            assert (
                "ruztiq-staging" in resource
                or resource.endswith("-staging")
                or resource.endswith("-staging/*")
                or ":apigateway:" in resource
            ), resource


def test_execution_role_can_only_attach_the_basic_lambda_policy(resolved):
    attach = [s for s in statements(resolved, "CloudFormationExecutionRole") if "iam:AttachRolePolicy" in as_list(s["Action"])]
    assert len(attach) == 1
    assert attach[0]["Condition"]["ArnEquals"]["iam:PolicyARN"].endswith(
        ":policy/service-role/AWSLambdaBasicExecutionRole"
    )


def test_deploy_role_can_read_the_sam_managed_bucket_stack(resolved):
    # sam deploy refuses to upload without these (found on the first staging run).
    (lookup,) = [s for s in statements(resolved, "DeployRole") if s.get("Sid") == "SamManagedBucketLookup"]
    assert set(lookup["Action"]) == {
        "cloudformation:DescribeStacks",
        "cloudformation:GetTemplate",
        "cloudformation:DescribeStackResource",
    }
    assert lookup["Resource"].endswith(":stack/aws-sam-cli-managed-default/*")


def test_execution_role_can_expand_the_sam_transform(resolved):
    # CloudFormation runs the SAM transform as the execution role (found on
    # the third staging run).
    (transform,) = [s for s in statements(resolved, "CloudFormationExecutionRole") if s.get("Sid") == "SamTransform"]
    assert transform["Action"] == "cloudformation:CreateChangeSet"
    assert transform["Resource"] == "arn:aws:cloudformation:eu-west-1:aws:transform/Serverless-2016-10-31"


def test_deploy_role_can_only_drive_the_staging_stack_and_pass_its_execution_role(resolved):
    stacks = [
        resource
        for statement in statements(resolved, "DeployRole")
        if any(a.startswith("cloudformation:") and a != "cloudformation:CreateChangeSet" for a in as_list(statement["Action"]))
        for resource in as_list(statement["Resource"])
        if ":stack/" in resource
    ]
    assert all("stack/ruztiq-staging/" in r or "stack/aws-sam-cli-managed-default/" in r for r in stacks), stacks
    assert not any("sentineliq" in r for r in stacks)

    (pass_role,) = [s for s in statements(resolved, "DeployRole") if "iam:PassRole" in as_list(s["Action"])]
    assert pass_role["Resource"] == Intrinsic("GetAtt", "CloudFormationExecutionRole.Arn")
    assert pass_role["Condition"]["StringEquals"]["iam:PassedToService"] == "cloudformation.amazonaws.com"


# ----------------------------------------------------------------------
# Workflow
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


def test_workflow_uses_oidc_and_no_stored_keys(workflow):
    text = WORKFLOW.read_text()
    assert workflow["permissions"] == {"id-token": "write", "contents": "read"}
    assert "aws-access-key-id" not in text and "AWS_SECRET_ACCESS_KEY: ${{" not in text
    job = workflow["jobs"]["deploy"]
    assert job["environment"] == "staging"
    assert job["if"] == "vars.STAGING_DEPLOY_ENABLED == 'true'"


def test_workflow_order_tests_build_changeset_check_execute(workflow):
    names = [step.get("name", step.get("uses", "")) for step in workflow["jobs"]["deploy"]["steps"]]
    order = ["Run tests", "Build", "Create change set (not executed)", "Safety check", "Execute change set", "Health check"]
    positions = [names.index(name) for name in order]
    assert positions == sorted(positions)

    steps = {step.get("name"): step for step in workflow["jobs"]["deploy"]["steps"]}
    assert "--no-execute-changeset" in steps["Create change set (not executed)"]["run"]
    assert "check_changeset.py" in steps["Safety check"]["run"]
    assert "--role-arn" in steps["Create change set (not executed)"]["run"]
    # Only the execute step changes AWS, and only after the check passed
    # (a failing step stops the job).
    assert "execute-change-set" in steps["Execute change set"]["run"]
    assert "execute-change-set" not in steps["Safety check"]["run"]


def test_workflow_never_targets_production(workflow):
    text = WORKFLOW.read_text()
    assert "sentineliq" not in text
    assert workflow["env"]["STACK_NAME"] == "ruztiq-staging"
    assert "--config-env staging" in text
