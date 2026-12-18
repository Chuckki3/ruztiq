# RuztIQ Release Status

## Current status

`main` is the release line. The original handoff candidate (`handoff/agent-ready` @ `2e6dc4d`, over base `771184f`) was promoted to `main` in December 2026.

- Staging (`ruztiq-staging`) deploys automatically from `main`.
- Production (`sentineliq`) was upgraded and verified on 2026-12-11; every production change still needs explicit approval.
- Live progress is tracked in `docs/PRODUCTION_READINESS.md`, which supersedes the gate list below.
- Nothing in this document authorizes a production release or deployment.

## Historical verification

Previously reported results include:

- Full test suite: 322 passed.
- Focused atomic-persistence suite: 96 passed.
- SAM build completed.
- OpenAPI validation completed.
- Deployment script shell syntax check completed.
- Git whitespace check completed.

These are historical results. The receiving agent must inspect the current worktree and rerun relevant checks before relying on them.

## Documentation changes

The candidate README and documentation were promoted to README.md and documentation.md.

The original upstream files were preserved as:

- README.upstream.md
- documentation.upstream.md

Do not delete these backups.

## Release manifests

RELEASE_MANIFEST.json and RELEASE_MANIFEST_STAGE626.json are historical artifacts.

A previous comparison reported 61 of 62 entries matching, with documentation.md accounting for the known discrepancy. Subsequent documentation promotion may have changed additional hashes.

Do not regenerate, overwrite, or treat these manifests as current until their purpose and expected contents have been reviewed.

## Infrastructure safeguards

The candidate template was previously reported to include retained DynamoDB resources, deletion protection, point-in-time recovery, on-demand billing, and narrowly scoped TransactWriteItems permission.

Reinspect the current template. A template setting is not proof of the live AWS resource state.

## Outstanding release gates

Status as of 2026-12-18; evidence for each is in `docs/PRODUCTION_READINESS.md`.

1. ~~Inspect all tracked and untracked changes.~~ Done for every merged PR.
2. ~~Run the full test suite and relevant focused tests.~~ Run by CI on every PR and merge.
3. ~~Review atomic duplicate handling and ambiguous transaction outcomes.~~ Done (B1, B2, B8); the ambiguous-outcome risk is documented for callers in `docs/INTEGRATION_GUIDE.md`.
4. ~~Review legacy unconditional profile writes and mixed-writer risks.~~ Resolved: the unconditional save path was removed (see `docs/PRODUCTION_READINESS.md`, B7).
5. Reconcile release manifests deliberately.
6. ~~Validate API implementation, OpenAPI contract, and documentation alignment.~~ Kept in step by `tests/test_openapi_contract.py`.
7. ~~Build and inspect SAM artifacts.~~ Built on every merge by the staging pipeline.
8. ~~Review alarms, logs, metrics, and operational failure handling.~~ Done (P4, P9); production alarm emails restored 2026-12-18.
9. ~~Establish and test a recovery procedure.~~ Done (P7, `docs/RECOVERY_RUNBOOK.md`).
10. ~~Prepare and independently verify an isolated synthetic-data demo plan.~~ The isolated staging stack serves this purpose (P1).
11. Obtain explicit approval for any deployment or AWS changes. Standing rule.

Passing tests alone does not constitute release approval.
