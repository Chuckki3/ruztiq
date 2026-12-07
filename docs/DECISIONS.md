# Architecture and Engineering Decisions

This document records the current intended direction. Verify implementation before changing behavior.

## 1. Keep the architecture compact

Use API Gateway, Lambda, DynamoDB, Secrets Manager, and CloudWatch. PostgreSQL was removed from the intended core architecture. Avoid adding services without a demonstrated need.

## 2. Use three DynamoDB tables

Keep transaction records, customer profiles, and fraud results in the existing Transactions, CustomerProfiles, and FraudResults tables.

## 3. Persist related state atomically

The pipeline writes the fraud result, updated customer profile, and transaction in one DynamoDB TransactWriteItems operation. Do not reintroduce separate, independently successful writes in the main pipeline.

## 4. Use transaction_reference for idempotency

A repeated transaction_reference must return the existing result. A duplicate must not cause another learning or persistence operation. The winning result must be retrieved with a strongly consistent read.

## 5. Protect customer profiles with optimistic concurrency

Profile writes must use version conditions. New and legacy profiles require deliberate version handling. The legacy unconditional save method remains a potential mixed-writer risk and must be assessed before release.

## 6. Bound profile-conflict retries

On a profile version conflict, reload the profile and velocity history with strongly consistent reads, rescore the transaction against that fresh state, reapply learning, and retry within the existing bounded attempt policy. Never commit a decision computed from state that a concurrent request has since changed.

*Revised 2026-12-07 (owner approved).* The earlier rule reloaded the profile but kept the original decision. Under a concurrent burst, every request was scored against the same empty history and approved, bypassing the velocity rule. Rescoring costs at most one extra evaluation per conflict.

## 7. Treat ambiguous write outcomes carefully

A timeout or transport failure can occur after DynamoDB commits. Do not assume the transaction was rolled back. Preserve the original error and document how callers can safely retry using the same idempotency key.

## 8. Keep metrics outside the atomic write

Metrics are operational telemetry, not part of the business transaction. A metrics failure must not turn a successfully persisted transaction into a failed business operation.

## 9. Preserve the API contract

The primary scoring endpoint is POST /score. Keep request validation, authentication, response semantics, and OpenAPI documentation aligned. Verify the actual contract before making changes.

## 10. Separate demonstration from production

A demonstration environment must be isolated from production resources and use synthetic data. Production deployment, AWS resource changes, and creation of a demo environment each require explicit approval.

## 11. Count velocity in any window containing the transaction

Velocity counts the largest number of the customer's other transactions inside any single `window_minutes` window that contains the transaction being scored, whether that window falls before or after it.

*Added 2026-12-07 (owner approved).* The earlier rule counted only transactions dated at or before the scored one. In a concurrent burst, a later-dated request that committed first was never counted by either request. For ordinary sequential traffic the new rule gives exactly the old count, so it adds no sensitivity to normal behaviour; it only closes the burst gap.
