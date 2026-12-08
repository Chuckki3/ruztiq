# RuztIQ Recovery Runbook

How RuztIQ's data is protected, how a restore works, and how the restore
procedure is proven by a regular drill.

## What protects the data

| Protection | Where | Effect |
|---|---|---|
| Point-in-time recovery (PITR) | All four tables (`Transactions`, `CustomerProfiles`, `FraudResults`, `ApiClients`), every environment | Any second in the last 35 days can be restored |
| Deletion protection | Production tables | A table cannot be deleted until protection is switched off |
| `DeletionPolicy` / `UpdateReplacePolicy: Retain` | All tables | Deleting or replacing the stack never deletes a table |
| Atomic writes | Scoring pipeline | A transaction's result, record and profile update are written together or not at all, so there are no half-written records to repair |

**Recovery point (RPO):** data can be restored to any second within the
PITR window. The latest restorable time normally trails real time by up to
about 5 minutes, so writes from the last few minutes before an incident
may not be in a restore.

**Recovery time (RTO):** measured by the drill below; see the results log.

## How a restore works

DynamoDB never restores over an existing table. It restores into a **new**
table, as of a chosen time, and the original stays untouched. That makes
restores safe to rehearse and to inspect before anything is switched over.

### Real incident (production): outline

Production recovery is an AWS change and follows `AGENTS.md`: write the
exact plan (account, region, tables, restore time, cut-over, rollback) and
get the owner's explicit approval first.

1. **Stop the damage.** Find the cause (bad deploy, faulty client, manual
   error) and stop it first, for example by rolling back the deploy or
   revoking the client's key.
2. **Choose the restore time:** the last moment before the incident, from
   logs and alarm emails.
3. **Restore into a new table**, e.g. `FraudResults-restore-<date>`, with
   `aws dynamodb restore-table-to-point-in-time`.
4. **Verify the copy:** item counts, spot checks of known references, and
   the affected records.
5. **Cut over** (one of):
   - copy the affected items from the restored table back into the live
     table (best for a limited incident); or
   - for a total loss, deploy with the restored data under the original
     table name. This needs a planned CloudFormation import and is the
     slower path.
6. **Record** the incident, times and outcome in the results log.

A tool to copy items back from a restored table is not built yet. Until it
exists, step 5 is a scripted one-off reviewed as part of the incident plan.

## The drill (staging)

`scripts/recovery_drill.py` rehearses steps 3–4 on a staging table:

1. checks PITR is on and reads the restorable window;
2. restores the table into `<table>-drill-<timestamp>` (the source is only read);
3. times how long the copy takes to become usable;
4. compares every key in the source and the copy;
5. deletes the scratch copy (`--keep` leaves it for inspection).

It refuses any table that is not a `-staging` table, and only ever deletes
tables whose names contain `-drill-`.

```bash
cd ~/ruztiq
~/.venvs/ruztiq/bin/python scripts/recovery_drill.py --table FraudResults-staging
```

Run it when nothing is writing to the table; items written within the
last few minutes may be after the latest restorable time and show as
"missing in copy". Recommended: run it quarterly and after any change to
table configuration, and record the result below.

## Results log

| Date | Table | Items | Restore time | Result |
|---|---|---|---|---|
| 2026-12-08 | `FraudResults-staging` (latest restorable time) | 5 | 197 s | PASSED: copy identical to source (0 missing, 0 extra); scratch table deleted |

Restore time grows with table size; a small staging table is a lower bound, not a production estimate. Re-run as data grows.
