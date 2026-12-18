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

## Legacy files (removed)

The candidate README and documentation were promoted to `README.md` and `documentation.md` in December 2026. On 2026-12-18, with the owner's approval, the remaining legacy files were removed from `main`: the pre-promotion copies (`README.candidate.md`, `documentation.candidate.md`), the upstream backups (`README.upstream.md`, `documentation.upstream.md`) and the handoff release manifests (`RELEASE_MANIFEST.json`, `RELEASE_MANIFEST_STAGE626.json`). The manifests described the handoff snapshot, which `main` has long since superseded; releases are now traced by git commits and the deploy pipeline. Any of them can be recovered with `git show ad4465b:<file>`.

## Infrastructure safeguards

The candidate template was previously reported to include retained DynamoDB resources, deletion protection, point-in-time recovery, on-demand billing, and narrowly scoped TransactWriteItems permission.

Reinspect the current template. A template setting is not proof of the live AWS resource state.

## Outstanding release gates

Status as of 2026-12-18; evidence for each is in `docs/PRODUCTION_READINESS.md`.

1. ~~Inspect all tracked and untracked changes.~~ Done for every merged PR.
2. ~~Run the full test suite and relevant focused tests.~~ Run by CI on every PR and merge.
3. ~~Review atomic duplicate handling and ambiguous transaction outcomes.~~ Done (B1, B2, B8); the ambiguous-outcome risk is documented for callers in `docs/INTEGRATION_GUIDE.md`.
4. ~~Review legacy unconditional profile writes and mixed-writer risks.~~ Resolved: the unconditional save path was removed (see `docs/PRODUCTION_READINESS.md`, B7).
5. ~~Reconcile release manifests deliberately.~~ Superseded: the handoff manifests were removed 2026-12-18 (see Legacy files).
6. ~~Validate API implementation, OpenAPI contract, and documentation alignment.~~ Kept in step by `tests/test_openapi_contract.py`.
7. ~~Build and inspect SAM artifacts.~~ Built on every merge by the staging pipeline.
8. ~~Review alarms, logs, metrics, and operational failure handling.~~ Done (P4, P9); production alarm emails restored 2026-12-18.
9. ~~Establish and test a recovery procedure.~~ Done (P7, `docs/RECOVERY_RUNBOOK.md`).
10. ~~Prepare and independently verify an isolated synthetic-data demo plan.~~ The isolated staging stack serves this purpose (P1).
11. Obtain explicit approval for any deployment or AWS changes. Standing rule.

Passing tests alone does not constitute release approval.
