# RuztIQ Architecture

## Purpose

RuztIQ is a compact, serverless fintech fraud-detection API. Its intended core uses API Gateway, AWS Lambda, DynamoDB, Secrets Manager, and CloudWatch.

PostgreSQL is not part of the intended production architecture.

## Request flow

1. A payment platform sends a transaction to API Gateway.
2. A custom REQUEST authorizer validates the bearer token using a secret in Secrets Manager.
3. The fraud-detection Lambda validates the request.
4. The pipeline loads the relevant customer profile and transaction history.
5. Fraud scoring and the decision engine evaluate the transaction.
6. The pipeline atomically persists the fraud result, updated customer profile, and transaction using DynamoDB TransactWriteItems.
7. The API returns the decision.

## DynamoDB tables

- Transactions: partition key customer_id; transaction_key as the sort key.
- CustomerProfiles: customer_id as the key.
- FraudResults: transaction_reference as the key.

## Persistence and idempotency

transaction_reference is the idempotency key.

A successful new transaction writes all three records in one DynamoDB transaction. A duplicate request must return the previously persisted result and must not learn from or persist the transaction again.

Customer profile updates use optimistic version checks. A profile conflict means another request for the same customer committed first. The pipeline reloads the profile and velocity history with strongly consistent reads, rescores the transaction against that fresh state, and retries within the bound. Velocity history is always read with strong consistency. The pipeline allows up to four attempts.

When a duplicate-write conflict occurs, the winning fraud result must be read consistently before it is returned.

Transport failures can leave the caller uncertain whether a transaction committed. This is an unresolved operational concern; do not assume every failed response means the write failed.

## Decision logic

The documented decision rules are:

- Score of 80 or higher: DECLINE.
- Fraud flagged with score of 40 or higher: DECLINE.
- Velocity rule triggered: REVIEW.
- Score of 40 or higher: REVIEW.
- Otherwise: APPROVE.

The documented velocity rule uses a five-minute window, a threshold of five, and a 25-point score increase. The count is the largest number of other transactions in any five-minute window containing the transaction, before or after it, so the result does not depend on which concurrent request commits first.

These values are handoff context, not permission to change scoring. Verify the current implementation and tests before modifying behavior.

## Operational boundaries

- Keep IAM permissions scoped to the three existing DynamoDB tables.
- Keep metrics outside the atomic persistence transaction; metric failures must not invalidate a committed transaction.
- Customer profiles are written only by the atomic commit; the legacy unconditional save path was removed (DECISIONS §13).
- Declined transactions are recorded but not learned into the profile (DECISIONS §12).
- Preserve the compact architecture unless a demonstrated requirement justifies added services.
