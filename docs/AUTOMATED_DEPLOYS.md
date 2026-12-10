# Automated staging deploys (GitHub Actions + OIDC)

Every merge to `main` can deploy to **staging only** (`ruztiq-staging`), with no
AWS keys stored in GitHub. Production (`sentineliq`) is never touched by this
pipeline: the roles cannot reach it, and the roles template refuses to be
pointed at it.

## How a deploy runs

`.github/workflows/deploy-staging.yml`, on push to `main` or a manual run:

1. **Tests**: the full `pytest` suite. A failure stops the deploy.
2. **Build**: `sam build`.
3. **Change set, not executed**: `sam deploy --config-env staging --no-execute-changeset`,
   using the CloudFormation execution role.
4. **Safety check**: `scripts/check_changeset.py` reads the change set and
   blocks the deploy (exit 1) on anything other than:
   - `Add` of any resource
   - `Modify` with `Replacement: False`
   - `Modify` with `Replacement: Conditional` for `AWS::Lambda::Permission` only
   - `Remove` of an `AWS::ApiGateway::Deployment` (SAM replaces these on every route change)

   Any `Remove` or replacement of a table, function, role, topic, alarm or log
   group is blocked. A blocked change set is left unexecuted for a human to
   review and apply by hand with `deploy.sh staging`. The table of changes is
   written to the run's summary page.
5. **Execute** the change set and wait for the stack update.
6. **Health check**: an unauthenticated `POST /score` must return 401 (API up,
   authorizer enforcing). The endpoint is masked in the logs.

Only one deploy runs at a time (`concurrency: deploy-staging`).

## Security properties

| Property | How |
|---|---|
| No long-lived AWS keys | GitHub's OIDC token is exchanged for 1-hour credentials |
| Only this repo's `staging` environment can assume the deploy role | Trust condition `sub = repo:Chuckki3@143392252/ruztiq@1316677999:environment:staging` (exact match; GitHub's subject includes the permanent owner and repo IDs, so a renamed or recreated repo cannot match), `aud = sts.amazonaws.com` |
| Only `main` can deploy | GitHub environment `staging` has a deployment-branch rule: `main` only |
| Deploy role cannot change resources directly | It can only drive change sets on `ruztiq-staging` and pass the execution role to CloudFormation |
| Execution role is staging-scoped | DynamoDB `table/*-staging`, Lambda `function:ruztiq-staging-*`, IAM `role/ruztiq-staging-*`, logs `/ruztiq/ruztiq-staging/*`, SNS and alarms `ruztiq-staging-*`; may attach only `AWSLambdaBasicExecutionRole` |
| Never production | `Rules.NeverProduction` in the template; workflow pins `ruztiq-staging` and `--config-env staging`; tests assert both |
| Secrets stay secret | ARNs and the alarm email are GitHub environment secrets; account ID and endpoint are masked |

`tests/test_github_deploy.py` and `tests/test_check_changeset.py` keep these
properties from regressing.

## One-time setup (owner)

Nothing deploys until the last step: the job is skipped while the repository
variable `STAGING_DEPLOY_ENABLED` is not `true`.

### 1. AWS: create the roles (one stack, staging-only)

From the repository root, with the owner's AWS profile:

```bash
# Is GitHub's OIDC provider already registered in this account?
aws iam list-open-id-connect-providers
# If the output lists token.actions.githubusercontent.com, use CreateOidcProvider=false.

aws cloudformation deploy \
  --stack-name ruztiq-github-deploy-staging \
  --template-file infrastructure/github-deploy-roles.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides CreateOidcProvider=true \
  --region eu-west-1

aws cloudformation describe-stacks \
  --stack-name ruztiq-github-deploy-staging \
  --query "Stacks[0].Outputs" --output table --region eu-west-1
```

Keep the two role ARNs from the output in the private note; do not commit them.

### 2. GitHub: environment and secrets

Repository → **Settings → Environments → New environment** → `staging`:

- **Deployment branches and tags**: *Selected branches* → add `main`.
- **Environment secrets**:

| Secret | Value |
|---|---|
| `AWS_DEPLOY_ROLE_ARN` | `DeployRoleArn` output |
| `AWS_CFN_EXECUTION_ROLE_ARN` | `CloudFormationExecutionRoleArn` output |
| `API_AUTH_SECRET_ARN` | the staging secret ARN (the one `deploy.sh staging` uses) |
| `ALARM_EMAIL` | the alarm address |

### 3. Switch it on and do a first manual run

Repository → **Settings → Secrets and variables → Actions → Variables** →
`STAGING_DEPLOY_ENABLED` = `true`.

Then **Actions → Deploy to staging → Run workflow** on `main`. Check the run's
summary: the change-set table, then a passing health check. From then on every
merge to `main` deploys to staging.

### Switching it off

Set `STAGING_DEPLOY_ENABLED` to `false` (stops new runs), or delete the
`ruztiq-github-deploy-staging` stack (removes the roles entirely; the staging
application stack is unaffected).

## Production

Production deploys stay manual (`deploy.sh production`, change set reviewed and
approved by the owner) until a separate production plan is agreed. This
pipeline cannot be widened to production by changing a parameter: the
`NeverProduction` rule rejects it and the tests fail.
