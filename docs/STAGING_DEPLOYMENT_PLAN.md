# Staging Deployment Plan (pilot step P1)

**Status:** ✅ executed 2026-12-07 with the owner's approval. See
"Execution record" at the end.

This is the exact plan required by `AGENTS.md` ("AWS restrictions") and
`docs/SECURITY_AND_DEPLOYMENT.md` before any AWS write. If anything
observed while running it differs from what is written here (account,
region, resource list, change set), **stop** and review.

## Purpose

An isolated copy of RuztIQ, built from `main`, where an authenticated
end-to-end smoke test (P2) can run with synthetic data, without touching
production.

## Target

| Item | Value |
|---|---|
| AWS account | The production account, `<AWS_ACCOUNT_ID>` (owner's private note). Same account, fully separate resources |
| Region | `eu-west-1` |
| CloudFormation stack | `ruztiq-staging` (new) |
| Code | `main` at the commit that merges B6 |
| Deploy command | `./infrastructure/deploy.sh staging` |

## What will be created

### Outside the stack (one manual step)

| Resource | Name | Notes |
|---|---|---|
| Secrets Manager secret | `ruztiq/staging/api/auth` | JSON `{"token": "<random>"}`. A new token, never the production one. `deploy.sh staging` refuses any secret whose name lacks `staging` |

### Inside stack `ruztiq-staging`

| Type | Resource | Physical name |
|---|---|---|
| DynamoDB table | Transactions | `Transactions-staging` |
| DynamoDB table | CustomerProfiles | `CustomerProfiles-staging` |
| DynamoDB table | FraudResults | `FraudResults-staging` |
| Lambda + IAM role | FraudDetectionFunction | auto-generated, prefixed `ruztiq-staging-` |
| Lambda + IAM role | RuztIQApiAuthorizerFunction | auto-generated, prefixed `ruztiq-staging-` |
| API Gateway REST API | ServerlessRestApi | API named `ruztiq-staging`, stage `Prod`, route `POST /score` |
| Lambda permissions | API Gateway → Lambda invoke | auto-generated |
| CloudWatch alarms (5) | errors, throttles, 4XX, 5XX, latency | `ruztiq-staging-…` |
| CloudWatch log groups | one per Lambda | created on first invocation |
| Custom metrics | namespace `RuztIQ-staging` | separate from production's `RuztIQ` |

SAM reuses its existing managed artifact bucket (`resolve_s3`), under the
`ruztiq-staging` prefix.

**Staging tables:** point-in-time recovery stays on, deletion protection
is off (so teardown is possible), and `DeletionPolicy: Retain` still
applies (deleting the stack leaves the tables until deleted explicitly).

## What will NOT change

- Stack `sentineliq` and every production resource: tables, Lambdas,
  roles, API, alarms, the production secret. The staging deploy targets
  a different stack name, and `tests/test_infrastructure_template.py`
  proves every fixed name is environment-scoped.
- Production data. Staging holds synthetic data only.

## IAM impact

Two new roles, created by the stack:

- **Fraud detection role:** DynamoDB `GetItem`, `PutItem`,
  `TransactWriteItems`, `Query`, `Scan` on the three `-staging` tables
  only; `cloudwatch:PutMetricData`; basic Lambda logging.
- **Authorizer role:** `secretsmanager:GetSecretValue` on the staging
  secret ARN only; basic Lambda logging.

No existing role or policy is modified.

## Cost estimate

At idle or light test traffic, staging costs roughly **US$1–2 a month**,
almost all of it fixed:

| Item | Basis | Approx. monthly |
|---|---|---|
| Staging secret | $0.40 per secret per month | $0.40 |
| 5 alarms | $0.10 per standard alarm metric per month (may fall within the free tier) | ≤ $0.50 |
| Custom metrics | about $0.30 per metric per month, prorated by the hours a metric receives data | cents for occasional tests; ~$5–8 only if driven continuously |
| DynamoDB on-demand, PITR, Lambda, API Gateway | per request / per GB, tiny at test volumes | cents |

Check the AWS pricing pages for `eu-west-1` before relying on these
figures.

## Steps

Run these on your Mac from the repo root, with `main` checked out at the
commit that merges B6. Steps 1–3 are read-only or local.

1. **Confirm identity and region** (read-only):

   ```bash
   aws sts get-caller-identity --query Account --output text   # must equal <AWS_ACCOUNT_ID>
   aws configure get region                                    # must be eu-west-1
   ```

2. **Run the checks locally:**

   ```bash
   pip install -r requirements-dev.txt
   pytest
   cfn-lint infrastructure/template.yaml
   ```

3. **Confirm the stack name is free** (read-only; expect `ValidationError ... does not exist`):

   ```bash
   aws cloudformation describe-stacks --stack-name ruztiq-staging
   ```

4. **Create the staging secret** (first AWS write). The token is generated
   locally and never printed:

   ```bash
   STAGING_TOKEN="$(openssl rand -hex 32)"
   aws secretsmanager create-secret \
     --name ruztiq/staging/api/auth \
     --description "RuztIQ staging API bearer token" \
     --secret-string "{\"token\":\"$STAGING_TOKEN\"}" \
     --query ARN --output text
   ```

   Keep the printed ARN. Keep `STAGING_TOKEN` in this terminal only (or
   in your private note) for the smoke test.

5. **Deploy, reviewing the change set before confirming:**

   ```bash
   export API_AUTH_SECRET_ARN="<ARN from step 4>"
   ./infrastructure/deploy.sh staging
   ```

   SAM prints the change set and asks `Deploy this changeset? [y/N]`.
   **Approve only if** the stack is `ruztiq-staging` and every row is
   `+ Add`. Any `Modify`, `Remove` or `Replace`, or any name without
   `staging`, means stop and answer `N`.

6. **Record the staging endpoint** from the stack outputs (`ApiEndpoint`).
   It goes in your private note, not the repo.

The authenticated smoke test (P2) is a separate step with its own plan.

## Rollback and teardown

Staging can be removed completely without affecting production:

```bash
sam delete --stack-name ruztiq-staging --region eu-west-1
# Tables are retained by design; delete them explicitly:
for table in Transactions-staging CustomerProfiles-staging FraudResults-staging; do
  aws dynamodb delete-table --table-name "$table" --region eu-west-1
done
aws secretsmanager delete-secret --secret-id ruztiq/staging/api/auth \
  --recovery-window-in-days 7 --region eu-west-1
```

Log groups (`/aws/lambda/ruztiq-staging-…`) can be deleted from the
console or left to expire. If step 5 fails partway, CloudFormation rolls
the new stack back automatically. Then run the teardown above for
anything that remains.

## Approval

- [x] Owner approved this plan on 2026-12-07 and ran steps 1–5 on their
      Mac, with each step's output reviewed.

## Execution record (2026-12-07)

| Step | Result |
|---|---|
| 1 Identity | Account matched the owner's private note; region `eu-west-1` |
| 2 Checks | `main` @ `5ad16e4` (CI green); `sam build` succeeded locally |
| 3 Free names | Stack, secret and all three `-staging` tables did not exist |
| 4 Secret | `ruztiq/staging/api/auth` created with a new random token (never printed) |
| 5 Deploy | Change set: 17 resources, every row `+ Add` on `ruztiq-staging`, none Modify, Remove or Replace. `CREATE_COMPLETE` |
| Production check | `sentineliq` still `UPDATE_COMPLETE`, last updated 2026-09-24; production tables unchanged |
| P2 smoke test | 6/6 passed (see `docs/PRODUCTION_READINESS.md`) |

Deviation: `./infrastructure/deploy.sh` was not executable in git, so step 5
ran as `bash infrastructure/deploy.sh staging`. Fixed afterwards; a test now
checks the executable bit.

The staging endpoint and secret ARN are kept in the owner's private note,
not in this repository.
