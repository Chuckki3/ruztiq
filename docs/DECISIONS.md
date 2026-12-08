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

Profile writes must use version conditions. New and legacy profiles require deliberate version handling. The atomic commit is the only profile writer (see §13).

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

## 12. Do not learn from declined transactions

A transaction the pipeline declines is still recorded, with its fraud result and decision, but it does not update the customer's learned behaviour: device, IP address, location, merchant, payment method, amount statistics and recent-transaction list stay unchanged. The profile is still written in the same atomic transaction, so its version advances and concurrent requests stay serialised.

*Added 2026-12-07 (owner approved).* Learning from declines taught the profile a fraudster's device, IP and location, so a repeat attempt looked less unfamiliar than the first.

## 13. Only the atomic commit writes customer profiles

Customer profiles are written only by the version-conditioned `TransactWriteItems` commit. The unconditional `CustomerProfileRepository.save()` and the `learn()` / `learn_from_transaction()` helpers that used it were removed, so no second writer can bypass version protection.

## 14. The production handler scores API requests only

The Lambda handler accepts API Gateway requests with a JSON body and rejects every other invocation with HTTP 400. It never generates or scores synthetic transactions; demonstration data belongs in an isolated environment.

## 15. Per-client API keys

Each integrating client gets its own API key, `rzq_<key id>_<secret>`. Only a SHA-256 hash of the secret is stored, in the `ApiClients` DynamoDB table; keys carry at least 192 bits of randomness, so a fast hash is appropriate. The authorizer identifies the client and passes `client_id` to the backend, which records it on the fraud result and transaction. Clients can hold several active keys for rotation, and keys are managed with `scripts/manage_api_clients.py`.

The legacy shared token stays accepted while `AllowLegacySharedToken` is `true` (the default), so deploying keys does not lock out existing callers. It is recorded as client `legacy`.

*Added 2026-12-07 (owner approved, pilot step P3).* Uses only DynamoDB and Lambda; no new services or recurring costs beyond on-demand reads.

## 16. A transaction reference belongs to the client that first used it

If a different client sends an already-stored `transaction_reference`, the API returns HTTP 409 and does not reveal the stored result. Results written before per-client keys belong to `legacy`.

## 17. One environment per partner until data is tenant-scoped

Customer profiles and velocity history are keyed by `customer_id` alone. Two partners sending the same `customer_id` to one environment would share profile history. Until profiles are scoped per client (tracker item P8), each partner gets its own environment (`ResourceNameSuffix`, see B6).

## 18. Outcome feedback is stored on the fraud result, owner-only

Partners report outcomes with `POST /feedback`. The outcome is written onto the existing fraud result with one conditional `UpdateItem` (no new table), so the decision and its outcome stay together for measurement. Only the client that created the result may report on it; unknown and foreign references both return 404, so the endpoint cannot reveal which references exist. Feedback never changes the stored decision, score or customer profile. Using outcomes to adjust learning or rules is a separate, later decision.

*Added 2026-12-08 (owner approved, pilot step P5).*

## 19. Authorizer decisions cover the whole API stage

API Gateway caches an authorizer result per `Authorization` value and reuses it for every route. An Allow is therefore issued for `<api>/<stage>/*/*`, not just the requested method; otherwise a key cached on `POST /score` would be denied on `POST /feedback` for the cache lifetime.
