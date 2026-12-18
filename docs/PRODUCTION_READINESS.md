# RuztIQ Production Readiness Tracker

The single source of truth for how close RuztIQ is to a production pilot.
Every pull request that resolves an item updates this file in the same PR,
so the history of this file is the history of the work.

**Goal:** a shadow-mode pilot with a host fintech. RuztIQ scores copies of
live transactions, and its decisions are compared with confirmed outcomes
before any decision is enforced.

**Last updated:** 2026-12-18, production alarm emails restored; dead code removed from the Lambda package

## Summary

| Stage | Status |
|---|---|
| Core scoring logic | Working, tested |
| Request validation | ✅ Done; limits published in `openapi.yaml` and kept in step by tests |
| Atomic persistence | ✅ Fixed (PR #1). Previously failed on every write against real DynamoDB |
| Concurrency safety | ✅ Conflicts rescore (B2); velocity counts bursts in any order (B8) |
| Deployability | ✅ Staging deploys automatically from `main` (P11); production `sentineliq` upgraded and verified 2026-12-11 (P12) |
| Client onboarding (auth, docs) | ✅ Per-client keys live in staging and production (P3); partner guide written (P6) |
| Operations (alerts, recovery) | ✅ Alarm emails (P4) and 90-day log retention (P9) live in staging and production; recovery drill passed (P7); load test passed (P10) |
| Shadow-mode pilot | ⏳ Not started. Next: 24-hour production alarm watch, then a partner key |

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
| P4 | Alarms wired to SNS/email | ✅ Code: SNS topic per stack, email subscription from `ALARM_EMAIL` (never committed), all 6 alarms notify on ALARM and OK, new authorizer-errors alarm. Production diff: additions only. **Live in staging 2026-12-08**: subscription confirmed; test ALARM and recovery OK emails both received | **Production:** live with the 2026-12-11 upgrade, but its email subscription was never confirmed and SNS removed it; found 2026-12-18, re-subscribed, confirmed and tested (ALARM and OK emails sent)
| P5 | Feedback endpoint for confirmed fraud, to measure precision/recall | ✅ Code: `POST /feedback` (owner-only, 404 for unknown or foreign references, corrections replace), stored on the fraud result; `scripts/accuracy_report.py` (catch rate, precision, false-positive rate; flagged vs blocked; per client and date). Authorizer Allow widened to the stage so cached keys work on both routes. **Live in staging 2026-12-08**, verified end to end |
| P6 | Partner integration guide (shadow mode, retries, error codes) | ✅ `docs/INTEGRATION_GUIDE.md` |
| P7 | Tested recovery procedure (restore from PITR into a scratch table) | ✅ First staging drill 2026-12-08: `FraudResults-staging` restored in 197 s, copy identical (5 items, 0 missing, 0 extra), scratch deleted. Repeat quarterly; see `docs/RECOVERY_RUNBOOK.md` |
| P10 | Load test through the real API | ✅ **Cold re-run 2026-12-11 after the Lambda limit was raised to 1,000:** 600/600 at 10 req/s (100%, previously 94.3% with 34 × HTTP 500). Latency p50 354 ms, p90 523 ms, p99 4.4 s, max 4.6 s: the slow tail is Lambda cold starts in the first seconds, inside the 5-second client timeout in `INTEGRATION_GUIDE.md`, and retries are safe (same reference). Warm: 10 and 20 req/s 100%, p99 ≤ 627 ms; 30 req/s throttled by API Gateway (429) as designed |
| P9 | Bounded log retention | ✅ Code: stack-owned log groups, `LogRetentionDays` (default 90). Old implicit groups need a one-off retention command (see `SECURITY_AND_DEPLOYMENT.md`). **Live in staging 2026-12-08** |
| P11 | Automated staging deploys from `main` (GitHub OIDC, no stored AWS keys) | ✅ **Live 2026-12-10.** Every merge to `main` runs tests → build → change set → automatic safety check → execute → health check on `ruztiq-staging` only; production stays manual. Setup found three things, each fixed and logged: GitHub's OIDC subject now carries permanent owner/repo IDs; SAM needs read access to its bucket stack; the execution role runs the SAM transform. See `docs/AUTOMATED_DEPLOYS.md` |
| P12 | Upgrade production (`sentineliq`) to the verified code | ✅ **Upgraded and verified 2026-12-11.** Preflight: all gates passed (stack stable, PITR on, deletion protection on, Lambda limit 1,000, no removals; 2 test records per table); pre-upgrade backups taken; rollback copy saved privately and its code artifact confirmed present. Change set reviewed before apply: 9 Add, 15 Modify (no replacement), 1 Delete (old API deployment). `UPDATE_COMPLETE`. End to end: `scripts/smoke_test.py` 8/8 (401, 403, 200, identical replay, 400, feedback 200, unknown 404, shared token on another client's reference 409); temporary key revoked. Re-run 2026-12-18: 8/8 again; it also found the production alarm topic had no email subscriber, fixed the same day (P4). Next: 24 h alarm watch from 2026-12-18 14:30 UTC, then partner keys |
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
| 2026-12-18 | `docs/production-alarm-email-fix` | Removed code unreachable from both Lambda handlers (synthetic generators and their constants, `Customer` model, unused `BehaviorEngine`, old `FraudEngine` in `services/fraud_service.py`, empty `profile_builder.py`), the batch-mode `events/event.json` and the `Faker` pin; with the owner's approval, also the legacy `*.candidate.md` / `*.upstream.md` copies and the handoff `RELEASE_MANIFEST*.json` files (recoverable from `ad4465b`) | `pytest` 536 passed (545 before; the 9 removed tests covered only `BehaviorEngine`); `sam build` and `sam validate --lint` OK |
| 2026-12-18 | `sentineliq` (production) | Alarm email re-subscribed (owner-approved plan); tested with `set-alarm-state` on `sentineliq-Authorizer-Errors` | The topic had 0 subscriptions although the stack records `AlarmEmailSubscription` as `CREATE_COMPLETE` (SNS removes subscriptions left unconfirmed for 3 days). `aws sns subscribe` with the stack's `AlarmEmail`; confirmed 14:24 UTC. Test ALARM 14:24:54 and OK 14:26:12 UTC, both SNS actions succeeded. **This subscription is outside CloudFormation:** if a deploy ever changes `AlarmEmail`, unsubscribe it to avoid duplicate emails |
| 2026-12-18 | `sentineliq` (production) | `scripts/smoke_test.py --env production` (second run, owner-approved plan) | 8/8 passed (reference `SMOKE-20261218T135729-3743`); temporary key revoked; rejected requests wrote nothing. The 5 deliberate 4XX responses fired `sentineliq-ApiGateway-4XX` as expected (ALARM 13:58, OK 14:13 UTC), which exposed the missing subscriber above |
| 2026-12-11 | `ruztiq-staging` | Cold load test, 10 req/s × 60 s, after the Lambda limit was raised to 1,000 | 600/600 HTTP 200; p50 354 ms, p90 523 ms, p99 4,417 ms (cold starts), max 4,559 ms; temporary key revoked |
| 2026-12-11 | `sentineliq` (production) @ `423543a` | `scripts/smoke_test.py --env production` | 8/8 PASSED (reference `SMOKE-20261211T164538-7203`, synthetic customer); temporary `smoke-test` key revoked |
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

Each row names where its check ran. Production runs the Lambda code upgraded on 2026-12-11 (`0af1258`); later merges to `main` deploy to staging automatically and reach production only through a separately approved upgrade.
