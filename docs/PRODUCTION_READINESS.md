# RuztIQ Production Readiness Tracker

The single source of truth for how close RuztIQ is to a production pilot.
Every pull request that resolves an item updates this file in the same PR,
so the history of this file is the history of the work.

**Goal:** a shadow-mode pilot with a host fintech. RuztIQ scores copies of
live transactions, and its decisions are compared with confirmed outcomes
before any decision is enforced.

**Last updated:** 2026-12-18, production smoke test passed 8/8 after the upgrade

## Summary

| Stage | Status |
|---|---|
| Core scoring logic | Working, tested |
| Request validation | ✅ Done; limits published in `openapi.yaml` and kept in step by tests |
| Atomic persistence | ✅ Fixed (PR #1). Previously failed on every write against real DynamoDB |
| Concurrency safety | ✅ Conflicts rescore (B2); velocity counts bursts in any order (B8) |
| Deployability (staging) | ✅ Staging stack `ruztiq-staging` live; end-to-end smoke test passed |
| Client onboarding (auth, docs) | ✅ Per-client keys live in staging (P3); partner guide written (P6) |
| Operations (alerts, recovery) | 🔧 Alarm emails (P4) and 90-day log retention (P9) live in staging; recovery drill open (P7) |
| Shadow-mode pilot | Not started |

Status key: ✅ done · 🔧 in progress · ⛔ open blocker · ⏳ not started

## Release blockers

| ID | Item | Status | Evidence / PR |
|---|---|---|---|
| B1 | Atomic write double-serialised every attribute, so DynamoDB rejected all new transactions | ✅ | PR #1: 7 emulated-DynamoDB tests fail on the old code and pass on the fix |
| B2 | Concurrent requests for one customer were scored on stale history, and on a version conflict the stale decision was kept. In a simulated burst of 8, all 8 were approved | ✅ | `fix/rescore-on-profile-conflict`: conflicts reload and rescore; history reads are strongly consistent. Burst test: before, all 8 saw 0 prior transactions; after, they see 0–7 and the last 3 go to REVIEW |
| B3 | Declined transactions were learned into the customer profile, so a fraudster's device, IP and location became "known" | ✅ | `fix/pilot-blockers-b3-b4-b5-b7`: declines are recorded, profile behaviour unchanged (version still advances). A repeat fraud attempt is still flagged "New Device" / "New IP Address" |
| B4 | Validation gaps: future timestamps accepted (e.g. 2099); no length limits; `transaction_reference` accepted spaces and newlines; zero/negative `customer_id` accepted | ✅ | Same PR: >5 min future rejected; length limits on every text field; reference restricted to `A-Z a-z 0-9 _ . : / -` (max 128); `customer_id` 1..2^53−1. `tests/test_openapi_contract.py` keeps the API spec in step |
| B5 | Synthetic batch path reachable from the production handler, and it crashed (`generate_transaction` not imported) | ✅ | Same PR: body-less invocations return HTTP 400 and run nothing; batch methods and `main.py` removed |
| B6 | Table and secret names hardcoded, so a staging stack could not run alongside production | ✅ | `fix/b6-parameterise-resource-names`: `ResourceNameSuffix` parameter (empty = production), per-environment metrics namespace, authorizer reads its stack's secret, `deploy.sh staging`. Full diff of resolved production resources: 156 properties, 2 changed, both behaviour-neutral (secret referenced by ARN; namespace stays `RuztIQ`). No production table is renamed or replaced |
| B7 | Legacy unconditional `CustomerProfileRepository.save()` could bypass version protection | ✅ | Same PR: `save()`, `CustomerProfileService.learn()` and `FraudStateService.learn_from_transaction()` removed; a guard test fails if they return |
| B8 | Velocity counted only transactions dated at or before the one being scored, so in a burst a later-dated request that committed first was never counted by either request | ✅ | `fix/velocity-window-both-sides`: count the largest 5-minute window containing the transaction, before or after it. Out-of-order burst: before, all approved; after, each request counts every competitor committed before it, and the last 3 go to REVIEW. Sequential-traffic tests pass on both versions, so normal behaviour is unchanged |

## Pilot readiness (after blockers)

| ID | Item | Status |
|---|---|---|
| P1 | Isolated staging stack with synthetic data | ✅ Deployed 2026-12-07 per `docs/STAGING_DEPLOYMENT_PLAN.md`: 17 resources, all `+ Add`, `CREATE_COMPLETE`; production stack and tables unchanged |
| P2 | Authenticated end-to-end smoke test through API Gateway | ✅ 2026-12-07, 6/6: no token 401; wrong token 403; valid 200 APPROVE; replay 200 identical (idempotent); negative amount 400; reference with a space 400. Staging held exactly 1 result, 1 transaction, profile v1 |
| P3 | Per-client API keys (replace the single shared token) | ✅ Code: `ApiClients` table (hashed secrets), authorizer identifies the client, results attributed, cross-client reference reuse → 409, `scripts/manage_api_clients.py`. Legacy token still accepted until `AllowLegacySharedToken=false`. Production diff: additions only. **Live in staging 2026-12-07** (change set: 1 Add, 5 Modify, no Remove or Replace); verified end to end, see the log |
| P4 | Alarms wired to SNS/email | ✅ Code: SNS topic per stack, email subscription from `ALARM_EMAIL` (never committed), all 6 alarms notify on ALARM and OK, new authorizer-errors alarm. Production diff: additions only. **Live in staging 2026-12-08**: subscription confirmed; test ALARM and recovery OK emails both received |
| P5 | Feedback endpoint for confirmed fraud, to measure precision/recall | ✅ Code: `POST /feedback` (owner-only, 404 for unknown or foreign references, corrections replace), stored on the fraud result; `scripts/accuracy_report.py` (catch rate, precision, false-positive rate; flagged vs blocked; per client and date). Authorizer Allow widened to the stage so cached keys work on both routes. **Live in staging 2026-12-08**, verified end to end |
| P6 | Partner integration guide (shadow mode, retries, error codes) | ✅ `docs/INTEGRATION_GUIDE.md` |
| P7 | Tested recovery procedure (restore from PITR into a scratch table) | ✅ First staging drill 2026-12-08: `FraudResults-staging` restored in 197 s, copy identical (5 items, 0 missing, 0 extra), scratch deleted. Repeat quarterly; see `docs/RECOVERY_RUNBOOK.md` |
| P10 | Load test through the real API | ⛔ **Found: AWS account Lambda concurrency limit is 10** (shared by production and staging). Cold-start run at 10 req/s: 94.3% success, 34 × HTTP 500 = 18 + 16 Lambda throttles. Warm: 10 and 20 req/s 100%, p50 ≈ 356 ms, p99 ≤ 627 ms; 30 req/s throttled by API Gateway (429) as designed. Fix: quota increase to 1,000 (requested by owner), then re-run. Authorizer throttle alarm added |
| P9 | Bounded log retention | ✅ Code: stack-owned log groups, `LogRetentionDays` (default 90). Old implicit groups need a one-off retention command (see `SECURITY_AND_DEPLOYMENT.md`). **Live in staging 2026-12-08** |
| P11 | Automated staging deploys from `main` (GitHub OIDC, no stored AWS keys) | ✅ **Live 2026-12-10.** Every merge to `main` runs tests → build → change set → automatic safety check → execute → health check on `ruztiq-staging` only; production stays manual. Setup found three things, each fixed and logged: GitHub's OIDC subject now carries permanent owner/repo IDs; SAM needs read access to its bucket stack; the execution role runs the SAM transform. See `docs/AUTOMATED_DEPLOYS.md` |
| P12 | Upgrade production (`sentineliq`) to the verified code | 🟡 **Upgraded 2026-12-11.** Preflight: all gates passed (stack stable, PITR on, deletion protection on, Lambda limit 1,000, no removals; 2 test records per table); pre-upgrade backups taken; rollback copy saved privately and its code artifact confirmed present. Change set reviewed before apply: 9 Add, 15 Modify (no replacement), 1 Delete (old API deployment). `UPDATE_COMPLETE`. **End-to-end check passed 2026-12-18** (`scripts/smoke_test.py --env production`, 8/8; temporary key revoked; see the log). The check found the production alarm topic had no email subscriber; re-subscribed and confirmed the same day, test ALARM and OK emails sent (see the log). Remaining: 24 hours of watching alarms and errors before onboarding a partner key |
| P8 | Tenant-scoped customer data, so several partners can share one environment. Until then, one environment per partner (DECISIONS §17) | ⏳ |

## Housekeeping

| Item | Status |
|---|---|
| CI ran only on PRs into `main` and ignored `requirements-dev.txt` | ✅ Fixed in PR #1 |
| AWS account ID, API ID and secret ARN were committed in public files | ✅ Removed from current files (`chore/redact-aws-identifiers`); values kept privately by the owner. They remain in git history, and none of them is a credential |
| `deploy.sh` now requires `API_AUTH_SECRET_ARN` to be exported instead of reading it from `samconfig.toml` | ✅ |
| `docs/RELEASE_STATUS.md` said candidate changes were uncommitted | ✅ Corrected |

## Verification log

| Date | Branch / commit | Check | Result |
|---|---|---|---|
| 2026-12-18 | `sentineliq` (production) | Alarm email re-subscribed (owner-approved plan) and tested with `set-alarm-state` on `sentineliq-Authorizer-Errors` | `aws sns subscribe` (email, the stack's `AlarmEmail`) on the stack's alarm topic; confirmation email resent once; confirmed 14:24 UTC. Test: ALARM 14:24:54 and OK 14:26:12 UTC, both SNS actions executed successfully. **Note:** this subscription is outside CloudFormation; the stack's `AlarmEmailSubscription` still points to the removed one. If a future deploy changes `AlarmEmail`, CloudFormation will create its own subscription: then unsubscribe this manual one to avoid duplicate emails |
| 2026-12-18 | `sentineliq` (production) | Smoke test through API Gateway (`scripts/smoke_test.py --env production`), owner-approved plan; account and stack confirmed first, all 7 alarms `OK` beforehand | 8/8 passed: no token 401; wrong key 403; smoke key 200 APPROVE; replay identical 200; negative amount 400; feedback 200; unknown-reference feedback 404; legacy token on the smoke reference 409. Temporary `smoke-test` key revoked (confirmed in `ApiClients`). Stored result attributed to `smoke-test`, feedback `LEGITIMATE`; the rejected requests wrote nothing. Leaves 1 synthetic record each in `FraudResults`, `Transactions`, `CustomerProfiles` (customer ID ≥ 990000000, reference `SMOKE-…`). The test's 5 deliberate 4XX responses fired `sentineliq-ApiGateway-4XX` as expected (ALARM 13:58 UTC, OK 14:13 UTC). **Found: the production alarm topic has 0 subscriptions** (0 confirmed, 0 pending), although the stack records `AlarmEmailSubscription` as `CREATE_COMPLETE` and `AlarmEmail` is set. Most likely the confirmation email was never clicked and SNS removed the unconfirmed subscription after 3 days. Production alarm emails are not delivered until it is re-subscribed and confirmed |
| 2026-12-11 | `sentineliq` (production) @ `0af1258` | Upgrade from the 2026-09-24 code | `UPDATE_COMPLETE`: 9 Add, 15 Modify (no replacement), 1 Delete (old API deployment), as reviewed. Tables and their data kept in place |
| 2026-12-10 | `ruztiq-staging` @ `084eb8c` | First automated deploy (GitHub Actions, OIDC) | SUCCESS: tests passed; change set 1 Add (`AuthorizerThrottlesAlarm`), 4 Modify (2 functions, API, authorizer permission), all allowed by the safety check; health check 401 as expected. Production untouched |
| 2026-12-07 | `handoff/agent-ready` @ `2e6dc4d` | `pytest` | 322 passed (all persistence tests mocked the client) |
| 2026-12-07 | `handoff/agent-ready` @ `2e6dc4d` | Emulated-DynamoDB write | Failed: `TransactionCanceledException [TypeError x3]` |
| 2026-12-07 | `handoff/agent-ready` @ `2e6dc4d` | OpenAPI validation, `cfn-lint`, `bash -n deploy.sh` | Passed |
| 2026-12-07 | `fix/atomic-write-serialization` (PR #1) | `pytest`, GitHub CI | 329 passed; CI passed |
| 2026-12-07 | `chore/redact-aws-identifiers` (PR #2) | `pytest`, OpenAPI, `cfn-lint`, `bash -n deploy.sh`, GitHub CI | 329 passed; all OK |
| 2026-12-07 | `fix/rescore-on-profile-conflict` (PR #3) | `pytest` | 331 passed, 1 expected failure (B8) |
| 2026-12-07 | `fix/velocity-window-both-sides` (PR #4) | `pytest`, GitHub CI | 337 passed; CI passed |
| 2026-12-07 | `fix/pilot-blockers-b3-b4-b5-b7` (PR #5) | `pytest`, GitHub CI | 385 passed; CI passed |
| 2026-12-07 | `fix/b6-parameterise-resource-names` (PR #6) | `pytest`, GitHub CI | 409 passed; CI passed |
| 2026-12-07 | `main` @ `5ad16e4` | `sam build` (SAM CLI 1.164.0), staging deploy | Build succeeded; `ruztiq-staging` `CREATE_COMPLETE` |
| 2026-12-07 | `ruztiq-staging` | Authenticated smoke test through API Gateway | 6/6 passed; production `sentineliq` unchanged (`UPDATE_COMPLETE`, last updated 2026-09-24) |
| 2026-12-07 | `feat/per-client-api-keys` (PR #8) | `pytest`, GitHub CI | 438 passed; CI passed |
| 2026-12-08 | `feat/alarm-notifications` (PR #10) | `pytest`, GitHub CI | 450 passed; CI passed |
| 2026-12-08 | `ruztiq-staging` @ `4f14982` | Alarm email test (`set-alarm-state` on Authorizer-Errors) | Subscription confirmed; ALARM email received |
| 2026-12-08 | `feat/log-retention` (PR #11) | `pytest`, GitHub CI | 453 passed; CI passed |
| 2026-12-08 | `feat/feedback-endpoint` (PR #13) | `pytest`, GitHub CI | 489 passed; CI passed |
| 2026-12-08 | `ruztiq-staging` | Recovery drill (`FraudResults-staging`) | PASSED: 197 s, 5/5 items, scratch deleted |
| 2026-12-08 | `ruztiq-staging` | Load test, 10 req/s × 60 s (cold) | 566 × 200, 34 × 500 (all Lambda throttles: account limit 10); p50 359 ms, p99 4,095 ms |
| 2026-12-08 | `ruztiq-staging` | Load test, steps 10/20/30 req/s × 20 s (warm) | 10 and 20 req/s: 100%, p99 589/627 ms; 30 req/s: 447 × 200, 153 × 429 (rate limit); p99 604 ms |
| 2026-12-08 | `ruztiq-staging` @ `930c264` | Deploy (2 Add, 6 Modify, 1 Delete: the superseded API deployment) and feedback test | Score 200; feedback straight after scoring 200 (stage-wide Allow works); other client 404 (×5, nothing changed); unknown reference 404; invalid outcome 400; correction 200; stored `LEGITIMATE`, 2 updates, owner correct, decision unchanged; accuracy report ran. One 403 from API Gateway seconds after the deploy (new deployment still propagating), see `SECURITY_AND_DEPLOYMENT.md`. Production unchanged |
| 2026-12-08 | `ruztiq-staging` @ `ec2dde0` | Deploy (2 Add, 4 Modify, no Remove or Replace; alarm subscription untouched) and log check | Test request 200; both log groups 90-day retention and receiving logs; no DELETE events; recovery OK email received. Production unchanged |
| 2026-12-07 | `ruztiq-staging` @ `cb41844` | Per-client key test through API Gateway | Client key 200; replay identical 200; other client reusing the reference 409 (nothing written); legacy token 200 (attributed `legacy`); key revoked before use 403; forged key 403; stored result attributed to its client; test keys revoked. Production unchanged |

`sam build` has not been run in this environment (SAM CLI not installed).
Nothing in this tracker has been deployed to AWS.
