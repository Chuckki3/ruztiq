# RuztIQ Release Status

## Current status

The handoff workspace contains a candidate implementation layered over the public main branch.

- Base commit: 771184f4368937bccd80424bd345ca3a432243c0
- Branch: handoff/agent-ready
- Candidate changes are committed (`2e6dc4d`) and are being promoted to `main`.
- Live progress is tracked in `docs/PRODUCTION_READINESS.md`.
- This handoff does not authorize a production release or deployment.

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

1. Inspect all tracked and untracked changes.
2. Run the full test suite and relevant focused tests.
3. Review atomic duplicate handling and ambiguous transaction outcomes.
4. ~~Review legacy unconditional profile writes and mixed-writer risks.~~ Resolved: the unconditional save path was removed (see `docs/PRODUCTION_READINESS.md`, B7).
5. Reconcile release manifests deliberately.
6. Validate API implementation, OpenAPI contract, and documentation alignment.
7. Build and inspect SAM artifacts.
8. Review alarms, logs, metrics, and operational failure handling.
9. Establish and test a recovery procedure.
10. Prepare and independently verify an isolated synthetic-data demo plan.
11. Obtain explicit approval for any deployment or AWS changes.

Passing tests alone does not constitute release approval.
