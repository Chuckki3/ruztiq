# RuztIQ Agent Handoff

## Purpose

RuztIQ is a fintech fraud-detection and transaction-decisioning API. It evaluates transaction and customer-behaviour signals and returns APPROVE, REVIEW, or DECLINE to a downstream payment system.

The goal is a functional, explainable, lightweight service—not a large infrastructure platform.

## Workspace identity

- Origin: https://github.com/Chuckki3/ruztiq.git
- Release branch: `main` (staging deploys from it automatically; production only by approved upgrade)
- Current status: `docs/PRODUCTION_READINESS.md`

The original handoff (workspace `/private/tmp/ruztiq-handoff-20261206`, branch `handoff/agent-ready`, base `771184f`) was promoted to `main` in December 2026 and is historical.

## Separate workspaces — do not modify

- Original repository: /Users/user/fraud-detection-lambda
- Separate candidate workspace: /private/tmp/ruztiq-api-release-a49olm3u

Both contain separate work and must remain untouched unless explicitly authorized.

## Architecture

The service uses API Gateway REST, a custom REQUEST authorizer, Secrets Manager, a fraud-detection Lambda, DynamoDB, and CloudWatch.

The three primary DynamoDB tables are:
- Transactions
- CustomerProfiles
- FraudResults

The intended runtime is Python 3.11, with infrastructure defined using AWS SAM/CloudFormation.

## Atomic persistence implementation

The candidate pipeline uses one DynamoDB TransactWriteItems operation for:
1. Conditional fraud-result creation.
2. Version-conditioned customer-profile update.
3. Transaction-record creation.

The pipeline reads the profile without creating one as a side effect, scores the transaction, applies learning in memory, and then attempts atomic persistence.

New profiles use in-memory version 0 and are stored at version 1. Legacy profiles without a version are conditionally migrated to version 1. Existing version N profiles are updated conditionally to N+1.

A profile-version conflict triggers a strongly consistent reload of the profile and velocity history, then the transaction is rescored and learning is reapplied. (Changed 2026-12-07: previously the stale decision was kept, which let concurrent bursts bypass the velocity rule.) A duplicate-result conflict triggers a strongly consistent read of the winning result. Retries are bounded to four attempts.

## Historical verification

Previously recorded results:
- Full test suite: 322 passed.
- Focused atomic/pipeline tests: 96 passed in one recorded run.
- git diff --check: clean.
- SAM build: succeeded in an earlier isolated build.
- OpenAPI validation: passed.
- Deployment script shell syntax check: passed.

These are historical results. Re-run checks against the actual current workspace before relying on them.

The atomic persistence and concurrency/error-handling implementation was reviewed after earlier findings were addressed. Approval of that inspected implementation was not approval of the entire release or a production deployment.

## Known risks

1. A transport failure after DynamoDB commits can leave the caller uncertain. Retrying with the same transaction reference may recover the result, but the original response is not guaranteed.
2. ~~The legacy CustomerProfileRepository.save() path performs an unconditional write.~~ Resolved 2026-12-07: the method and its callers were removed; profiles are written only by the atomic commit.
3. Alert delivery depends on a confirmed email subscription. Production's lapsed unconfirmed after the 2026-12-11 upgrade and was restored 2026-12-18; after any deploy that changes `AlarmEmail`, confirm the new subscription and run a `set-alarm-state` test.
4. PITR had not accrued its full recovery window in the last recorded review, and a historical coverage gap existed.
5. Backup existence is not proof of successful restoration. A PITR restore drill passed on staging 2026-12-08 (`docs/RECOVERY_RUNBOOK.md`); repeat quarterly.
6. ~~Handoff release manifests did not fully match the promoted files.~~ Superseded 2026-12-18: the manifests and legacy README/documentation copies were removed with the owner's approval (recoverable with `git show ad4465b:<file>`).
7. Metrics are separate from atomic persistence and must not mask persistence outcomes.

## Production reference — not deployment authorization

Historical identifiers:
- Account: `<AWS_ACCOUNT_ID>` (kept privately by the project owner)
- Region: eu-west-1
- Stack: sentineliq
- API: `https://<API_ID>.execute-api.eu-west-1.amazonaws.com/Prod` (kept privately)
- Operation: POST /score
- Tables: Transactions, CustomerProfiles, FraudResults

Do not assume candidate code is deployed to production. Production must not be used for demonstrations.

## Recovery assets

A production baseline Lambda package and CloudFormation template were preserved in a protected recovery bucket. This preservation was not a completed disaster-recovery test.

Historical local recovery directory:
`/private/tmp/ruztiq-prod-recovery-9abrv6rd`

Do not delete or overwrite recovery assets.

## Next steps

1. Read all mandatory handoff documents.
2. Fetch `origin` and inspect the actual branch, commit, status, and diffs against `origin/main`, not a local copy that may be behind.
3. Run the full test suite and static checks.
4. Read `docs/PRODUCTION_READINESS.md` for the current next step (as of 2026-12-18: the 24-hour production alarm watch, then a partner key for the shadow-mode pilot).
5. Any AWS write follows the approval protocol in `AGENTS.md`.

## Stop conditions

Stop and ask if files differ unexpectedly, work may be overwritten, production or recovery resources could be affected, or evidence is insufficient to support a conclusion.
