# Instructions for Coding Agents

## Read before acting

Read these files in full before making changes:
- AGENTS.md
- HANDOFF.md
- docs/ARCHITECTURE.md
- docs/DECISIONS.md
- docs/RELEASE_STATUS.md
- docs/SECURITY_AND_DEPLOYMENT.md
- README.md
- documentation.md

Inspect the actual repository state. Historical descriptions and test results are not proof of current state.

## First response

Before implementation, report:
1. Repository root, branch, commit, and working-tree status.
2. Architecture and transaction-processing flow.
3. Idempotency and atomic persistence behaviour.
4. Tests and build checks independently verified.
5. Outstanding risks and release blockers.
6. The single best next task and why.

Wait for user approval before implementation.

## Preserve work

- Inspect status and diffs before editing.
- Never discard or overwrite existing work.
- Do not use reset, clean, stash, restore, or destructive checkout operations.
- Do not stage, commit, push, merge, rebase, tag, or release without explicit approval.
- Do not reintroduce removed legacy files (`*.candidate.md`, `*.upstream.md`, `RELEASE_MANIFEST*.json`). They were removed on 2026-12-18 with the owner's approval and remain in git history.
- Keep changes focused, reviewable, and reversible.

## Architecture constraints

RuztIQ is intended to remain a compact, low-cost fintech fraud decisioning service.
- Core: API Gateway REST, Lambda, DynamoDB, Secrets Manager, CloudWatch.
- PostgreSQL is not a core dependency.
- Avoid unnecessary services and recurring costs.
- Keep IAM permissions scoped to required resources and actions.

## Correctness invariants

Preserve and test:
1. transaction_reference is the idempotency key.
2. Fraud result, customer profile, and transaction record are persisted atomically.
3. Duplicate transactions do not learn or persist a second time.
4. Customer profile updates use optimistic version conditions.
5. Profile conflicts reload the profile and velocity history consistently, then rescore and reapply learning, so the committed decision reflects transactions committed by concurrent requests (approved by the owner 2026-12-07).
6. Duplicate winner reads are strongly consistent.
7. Malformed AWS errors do not mask original exceptions.
8. Metrics failures do not change persistence outcomes.
9. Ambiguous transport failures are not represented as confirmed commits or rollbacks.
10. Declined transactions are recorded but never learned into the customer profile.
11. Customer profiles are written only by the version-conditioned atomic commit.
12. The handler never generates or scores synthetic transactions.
13. client_id comes only from the authorizer context, never the request body, and a stored result is returned only to the client that created it.
14. Only hashes of API key secrets are stored; plain keys are shown once at issue and never logged.
15. Feedback is recorded only on the caller's own fraud results (404 otherwise) and never changes a stored decision, score or profile.

## Verification

Run focused tests, then the full suite. Run git diff --check. Validate OpenAPI, SAM builds, and infrastructure changes when relevant. Report exact commands and results. Never claim checks passed unless they were actually run.

## AWS restrictions

No production AWS changes or deployments are authorized.

Do not create, modify, deploy, or delete production resources, including tables, IAM, Lambda, API Gateway, secrets, backups, or monitoring.

A demo environment must be isolated, use separate resources, and contain synthetic data only. Planning is not authorization to execute.

Before any AWS write, present the exact account, region, resources, change set, IAM impact, data impact, and rollback plan. Obtain explicit approval for that exact plan. Stop if the actual plan differs.

Never expose credentials, tokens, secret values, or sensitive customer data.

## Communication

Work in small auditable stages. Distinguish verified facts from historical evidence and assumptions. Explain risks before consequential changes.
