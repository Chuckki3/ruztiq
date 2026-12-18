# Production upgrade plan (`sentineliq`)

**Status:** steps 1–4 done 2026-12-11 (production upgraded, `UPDATE_COMPLETE`);
step 5 verified the same day: `scripts/smoke_test.py --env production` 8/8.
A second run on 2026-12-18 found the production alarm topic had no email
subscriber; it was re-subscribed and tested the same day. Next: 24-hour alarm
watch, then partner keys. Each step that writes to AWS needs the owner's explicit
approval at the time, against the actual change set (AGENTS.md).

Before this upgrade, production ran the code deployed on 2026-09-24, and
everything verified since then (atomic writes, rescoring, per-client keys,
feedback, alarms, log retention, recovery drill, automated deploys) ran only
in staging.

## Scope

| | |
|---|---|
| Account / region | Owner's account, `eu-west-1` |
| Stack | `sentineliq` (API stage `Prod`) |
| Tables kept in place | `Transactions`, `CustomerProfiles`, `FraudResults` (same names, keys and data) |
| Data migration | None. Old fraud results belong to the `legacy` client; old profiles without `version` are upgraded to version 1 on their next write (tested: `test_legacy_profile_without_version_is_migrated`) |
| Existing callers | Keep working: the shared token stays accepted (`AllowLegacySharedToken=true`) until every caller has its own key |
| Automated deploys | Unchanged: GitHub can deploy staging only; production stays manual |

## Gates (all must pass before step 3)

| Gate | How it is checked |
|---|---|
| Lambda concurrency limit ≥ 100 (10 when planned, shared with staging; raised to 1,000 before the upgrade) | Preflight |
| Point-in-time recovery enabled on all three production tables | Preflight |
| Stack in a stable `*_COMPLETE` state | Preflight |
| No production resource would be removed | Preflight (by logical ID), then the change set itself |
| Rollback copy of the deployed template and parameters saved privately | Preflight |
| Staging has run the same commit through the automated pipeline | GitHub Actions run on `main` |

## Steps

### 1. Read-only preflight (no approval needed: cannot write)

```bash
source ~/.venvs/ruztiq/bin/activate && pip install -q pyyaml
cd ~/ruztiq && git pull
python3 scripts/production_preflight.py --rollback-dir ~/ruztiq-private/prod-rollback
```

Every AWS client in the script is wrapped so only `describe_*`, `get_*` and
`list_*` calls are possible (tested). It prints a summary with no account
ID, ARNs or secret values, and saves the deployed template and parameter
values to a private folder (mode 700) for rollback. Paste the summary; keep
the folder private.

### 2. Backups (approval needed: additive only)

On-demand backups of the three tables, on top of PITR, so the pre-upgrade
state can be restored even after the PITR window moves on:

```bash
for t in Transactions CustomerProfiles FraudResults; do
  aws dynamodb create-backup --table-name "$t" \
    --backup-name "$t-pre-upgrade-$(date -u +%Y%m%d)" --region eu-west-1 \
    --query "BackupDetails.[BackupName,BackupStatus]" --output text
done
```

### 3. Change set, reviewed before anything is applied (approval needed)

```bash
export API_AUTH_SECRET_ARN=<production secret ARN, from the private note>
export ALARM_EMAIL=<alarm address>
./infrastructure/deploy.sh production
```

SAM stops at "Deploy this changeset? [y/N]". **Answer N**, paste the
change set, and it is checked against the same rules as staging
(`scripts/check_changeset.py`). Expected shape:

| Expected | Resources |
|---|---|
| Add | `ApiClientsTable`, `AlarmTopic`, `AlarmEmailSubscription`, `AuthorizerErrorsAlarm`, `AuthorizerThrottlesAlarm`, `AuthorizerLogGroup`, `FraudDetectionLogGroup`, the `/feedback` route's Lambda permission, a new API deployment |
| Modify, no replacement | the three tables (PITR, deletion protection on), both functions (code, environment, log groups), their roles (scoped policies incl. `TransactWriteItems`, `UpdateItem` on `FraudResults`, `ApiClients` read), the five existing alarms (now notify), the API (new route) |
| Remove | the previous `AWS::ApiGateway::Deployment` only |

**Stop if** any table, function, role or alarm shows Remove or
`Replacement: True`, or anything unexpected appears.

### 4. Apply (approval needed, against the reviewed change set)

In a quiet period, rerun step 3 and answer `y` only if the change set is
identical to the reviewed one. Then confirm the alarm email subscription.

### 5. Verify (no customer data touched)

| Check | Expected |
|---|---|
| No token / wrong token | 401 / 403 |
| A temporary `smoke-test` client key (`scripts/smoke_test.py`, revoked automatically) scores a synthetic customer (ID ≥ 990000000, reference `SMOKE-…`) | 200, stored with `client_id=smoke-test`, excluded from partner reports |
| Same reference replayed | identical 200, nothing new written |
| Feedback on that reference | 200; feedback on an unknown reference 404 |
| Existing caller with the shared token | still 200 |
| Alarms | all `OK`, subscription confirmed |
| Shared token replaying the smoke reference | 409 (legacy token still accepted; results stay private to their client) |

Then 24 hours of watching alarms and errors before onboarding HostCap with
its own key.

### 6. Later, separately approved

- Turn off the shared token (`AllowLegacySharedToken=false`) once every
  caller has its own key.
- Per-client rate limits or reserved concurrency for production.
- Production recovery drill (restore into a scratch table), as done in staging.

## Rollback

| Situation | Action |
|---|---|
| Change set looks wrong | Answer N. Nothing changes. |
| Update fails | CloudFormation rolls back automatically to the September state. |
| Problem found after the update | `aws cloudformation update-stack --stack-name sentineliq --template-body file://<rollback folder>/template.original --parameters <from parameters.json> --capabilities CAPABILITY_IAM CAPABILITY_AUTO_EXPAND`. The September code artifacts it points to must still exist in the SAM bucket (check before step 4). Tables are `Retain` and keep their data; `ApiClients` is retained outside the stack. |
| Data problem | Restore from the step 2 backups or PITR into a new table (`docs/RECOVERY_RUNBOOK.md`), compare, then switch. |

New attributes written by the upgraded code (`client_id`, feedback fields,
profile `version`) are ignored by the September code, so a rollback does
not break reads.
