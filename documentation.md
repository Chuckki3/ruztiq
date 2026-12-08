# RuztIQ Fraud Detection API

Version: 1.0.0
API style: REST over HTTPS
Primary operation: Score a transaction for potential fraud
Runtime: AWS API Gateway, AWS Lambda, and DynamoDB

## 1. Overview

RuztIQ evaluates a submitted transaction using transaction attributes, available customer history, behavioural signals, and transaction velocity. It returns a risk score, risk classification, fraud flag, explanatory reasons, and an operational decision.

The API distinguishes between:

- **Fraud evaluation:** `risk_score`, `risk_level`, `is_fraud`, and `reasons`.
- **Operational decision:** `decision` and `decision_reason`.
- **Velocity analysis:** `velocity_violation`.

These outputs are related but are not interchangeable.

## 2. Endpoint

| Property | Value |
|---|---|
| Method | `POST` |
| Path | `/score` |
| Content type | `application/json` |
| Authentication | Bearer token |
| Success response | `200 OK` |
| Request validation failure | `400 Bad Request` |

The verified deployed endpoint is:

https://<API_ID>.execute-api.eu-west-1.amazonaws.com/Prod/score

Deployment environments can differ; verify the endpoint against the relevant stack output before using this URL for another environment.

## 3. Authentication

Supply your API key in the HTTP `Authorization` header:

`Authorization: Bearer <api key>`

### Per-client API keys

Each integrating client is issued its own key, in the form
`rzq_<16 hex key id>_<secret>`. The Lambda REQUEST authorizer:

1. Reads the `Authorization` header (header-name casing ignored) and a case-insensitive `Bearer` scheme.
2. For a key in the `rzq_` format, looks up the key id in the `ApiClients` table with a strongly consistent read.
3. Allows the request only if the key exists, its status is `active`, and the SHA-256 hash of the secret matches the stored hash (`hmac.compare_digest`).
4. Passes the client's id to the scoring Lambda (`requestContext.authorizer.client_id`), which records it on the fraud result and transaction.

Only the hash of each secret is stored; a key is shown once when issued and cannot be recovered. A client can hold several active keys, which allows rotation: issue a new key, switch callers over, then revoke the old one. Keys are issued, listed and revoked with `scripts/manage_api_clients.py`.

API Gateway caches authorizer decisions for up to 5 minutes per `Authorization` value, so a revoked key may keep working for that long.

### Legacy shared token

The original single token in AWS Secrets Manager (`SecretString` JSON with a non-empty `token` property) is still accepted while the stack parameter `AllowLegacySharedToken` is `true` (the default). Callers using it are recorded as client `legacy`. Set the parameter to `false` once every caller has a per-client key. A key in the `rzq_` format is never checked against the legacy token.

### Responses for rejected credentials

The authorizer returns an IAM policy, not an application-level JSON error. Verified on the deployed staging API (2026-12-07): a missing `Authorization` header returns HTTP `401` with `{"message":"Unauthorized"}`, and a rejected token returns HTTP `403` (explicit deny).

## 4. Request body

Submit a JSON object with the following fields.

| Field | JSON type | Required by current validator | Description |
|---|---|---:|---|
| `transaction_reference` | string | Yes | Unique transaction reference and idempotency key. 1–128 characters: letters, digits, `_` `.` `:` `/` `-` |
| `customer_id` | integer | Yes | Customer identifier; positive, at most 2^53 − 1 |
| `amount` | number | Yes | Transaction amount; must be greater than zero |
| `merchant_name` | string | Yes | Merchant name; not blank, at most 200 characters |
| `merchant_category` | string | Yes | Merchant category; not blank, at most 100 characters |
| `payment_method` | string | Yes | Supported values: `CARD`, `TRANSFER`, `USSD` |
| `device_type` | string | Yes | Device type; not blank, at most 100 characters |
| `location` | string | Yes | Transaction location; not blank, at most 200 characters |
| `ip_address` | string | Yes | Valid IPv4 or IPv6 address |
| `status` | string | Yes | Supported values: `APPROVED`, `FAILED` |
| `transaction_time` | string | No | ISO 8601 timestamp, no more than 5 minutes in the future; omitted or null means current UTC time |
| `currency` | string | No | Non-empty, at most 16 characters, when provided |
| `merchant_id` | string | No | Non-empty, at most 128 characters, when provided |
| `device_id` | string | No | Non-empty, at most 128 characters, when provided |

The table describes the current validator and model together. In particular, `status` is required by request validation even though the Python dataclass defines a default value.

### Timestamp handling

`transaction_time` is parsed with Python's ISO 8601 `datetime.fromisoformat` implementation.

- A timestamp with a UTC offset is converted to UTC.
- A timestamp without an offset is interpreted as UTC.
- If omitted or null, the application uses the current UTC time.
- A timestamp more than 5 minutes after the server's current time is rejected with HTTP `400`.
- The supplied timestamp represents the transaction time used by the internal pipeline; it is not automatically replaced with the request receipt time when a valid value is supplied.

Example: `2026-08-27T18:30:00+01:00` becomes `2026-08-27T17:30:00+00:00`.

### Fields not currently used by the internal transaction model

`currency`, `merchant_id`, and `device_id` are accepted and validated when supplied, but `APITransaction.to_transaction()` does not transfer them into the internal `Transaction` object. Do not assume they currently affect scoring or customer learning.

### Validation behavior and compatibility

The current API rejects unknown request properties, booleans supplied as `customer_id` or `amount`, non-finite or non-positive amounts, empty or whitespace-only required text, malformed IP addresses, invalid optional-field types, and unsupported status or payment-method values. Validation runs before transaction construction; validation errors return HTTP `400` with the existing JSON error response.

Status and payment-method matching is case-insensitive. Accepted values are normalized to uppercase before scoring. These stricter rules may produce HTTP `400` responses for requests that older versions accepted or handled differently. Clients should send only documented properties and valid field values. No versioning or migration policy is implied here.

Text fields have the maximum lengths listed above, and `openapi.yaml` publishes the same limits (a test keeps the two in step). The validator does not enforce a strict currency format or a fixed list of merchant categories and device types.

## 5. Example request

    {
      "transaction_reference": "API-TEST123456",
      "customer_id": 1001,
      "amount": 25000.00,
      "currency": "NGN",
      "merchant_id": "MERCHANT-001",
      "merchant_name": "Test Merchant",
      "merchant_category": "RETAIL",
      "device_id": "DEVICE-001",
      "device_type": "MOBILE",
      "location": "Lagos, Nigeria",
      "transaction_time": "2026-08-27T18:30:00+01:00",
      "payment_method": "CARD",
      "ip_address": "197.210.70.10",
      "status": "APPROVED"
    }

## 6. Successful response

A successful scoring request returns HTTP `200` with a JSON body containing these fields:

| Field | Type | Meaning |
|---|---|---|
| `transaction_reference` | string | Reference associated with the evaluated fraud result |
| `risk_score` | number | Calculated fraud risk score |
| `risk_level` | string | `LOW`, `MEDIUM`, or `HIGH` |
| `is_fraud` | boolean | Whether the fraud engine's score meets its fraud threshold |
| `reasons` | string | Comma-separated explanations, or `No suspicious activity` when no reasons were generated |
| `decision` | string | `APPROVE`, `REVIEW`, or `DECLINE` |
| `decision_reason` | string | Explanation for the operational decision |
| `velocity_violation` | boolean | Whether the configured transaction-velocity threshold was exceeded |

Illustrative APPROVE response from a router test fixture:

    {
      "transaction_reference": "API-TEST123456",
      "risk_score": 18.5,
      "risk_level": "LOW",
      "is_fraud": false,
      "reasons": "No suspicious activity",
      "decision": "APPROVE",
      "decision_reason": "Transaction is below the configured review threshold.",
      "velocity_violation": false
    }
This is a test-fixture example, not a prediction for the sample request. Actual scores and reasons depend on transaction attributes, profile, history, and scoring rules.

### DECLINE response example

The following is an illustrative router-test fixture, not a guaranteed live response for a particular transaction:

    {
      "transaction_reference": "API-DECLINE001",
      "risk_score": 82,
      "risk_level": "HIGH",
      "is_fraud": true,
      "reasons": "New device detected, High transaction velocity",
      "decision": "DECLINE",
      "decision_reason": "Risk score exceeds the automatic decline threshold.",
      "velocity_violation": true
    }

## 7. Risk scoring

The current fraud engine applies additive scoring rules. Confirmed rule weights and thresholds include:

| Signal | Score contribution / condition |
|---|---|
| High amount | +30 when amount is strictly greater than 150,000 |
| Late-night transaction | +15 for hours 00:00 through 05:59, based on the transaction timestamp |
| Entertainment category | +10 when category is exactly `Entertainment` and amount is greater than 5,000 |
| High-value USSD | +15 when payment method is `USSD` and amount is greater than 100,000 |
| Failed payment | +20 when status is `FAILED` |
| New device | +20 when a customer profile exists and the device is unseen |
| New location | +20 when a customer profile exists and the location is unseen |
| New IP address | +15 when a customer profile exists and the IP is unseen |
| New merchant | +10 when a customer profile exists and the merchant is unseen |
| Spending anomaly | +30 when the profile has at least 10 transactions, average amount is positive, and the current amount is more than five times that average |
| Repeated failed payments | +25 when the profile has at least five failed transactions |
| Velocity violation | Adds the score returned by the velocity engine; currently +25 for a violation |

Some profile-based rules only apply when a customer profile exists. The engine's rules use the values and comparisons implemented in code; category comparisons should not be assumed case-insensitive.

### Risk levels

| Score | `risk_level` |
|---:|---|
| 0–29 | `LOW` |
| 30–59 | `MEDIUM` |
| 60 and above | `HIGH` |

The fraud flag is separately set to `true` when the fraud score is at least `50`.

## 8. Operational decision policy

The decision engine applies the following hierarchy:

1. A score of 80 or higher results in `DECLINE`.
2. Otherwise, a transaction flagged as fraud with a score of at least 40 results in `DECLINE`.
3. Otherwise, a velocity violation results in `REVIEW`.
4. Otherwise, a score of 40 or higher results in `REVIEW`.
5. All other transactions result in `APPROVE`.

Consequently, a transaction can be `MEDIUM` risk and still be flagged as fraud. A fraud flag alone does not always cause a decline: the score and the decision hierarchy determine the final outcome.

The decision policy is an application rule, not a guarantee that a downstream bank, issuer, or payment processor will execute the decision.

## 9. Transaction velocity

The current velocity engine uses a five-minute window and a threshold of five other transactions. It finds the largest number of the customer's other transactions that fall inside any single five-minute window containing the target transaction. The window may extend before or after the target time, so concurrent requests count each other whichever is processed first. With ordinary sequential traffic, where nothing is dated after the target, this equals the count over the five minutes ending at the target time. History is read with a strongly consistent query covering five minutes on each side of the target time.

A violation occurs when that count is greater than or equal to five. The violation adds 25 points to the fraud score and can force the operational decision to `REVIEW` unless a higher-priority decline rule applies.

This describes the configured engine. Actual history availability depends on the persisted transaction data returned by the state service.

### Transaction-history pagination

The transaction-history query follows every DynamoDB query page for the requested window. This retrieves more complete history than the previous one-page behavior and can change velocity scoring when additional matching records are on later pages. The query is bounded by customer and time but has no explicit item-count cap. Large result sets can increase DynamoDB read consumption, latency, and memory use; workload impact has not been measured. Any future item cap or partial-pagination behavior must be reviewed for its effect on fraud decisions.

## 10. Idempotency and duplicate references

`transaction_reference` is the idempotency key.

- The pipeline first looks for an existing fraud result for that reference.
- If one exists, the saved fraud result and decision snapshot are returned without repeating customer learning or transaction persistence.
- If no result exists, the pipeline evaluates the transaction and conditionally writes the result using DynamoDB's `attribute_not_exists(transaction_reference)` condition.
- If another concurrent request wins the conditional write, the losing request retrieves and returns the saved result.

A duplicate request normally follows the same HTTP `200` response structure; there is no documented `duplicate` flag in the response.

A reference belongs to the client that first used it. If a **different** client sends a reference that is already stored, the API returns HTTP `409` and does not reveal the stored result. Results stored before per-client keys existed belong to client `legacy`.

The implementation does not compare the new payload with the payload that originally used the reference. Clients should therefore use a stable, unique reference for each logical transaction and should not reuse it for a different transaction.

The fraud-result conditional write is the duplicate guard. DynamoDB commits or rejects the fraud result, customer profile, and transaction record together; metric publication is separate.

### Atomic persistence and ambiguous outcomes

For a new transaction, the fraud result, learned customer profile, and transaction record are submitted together in one DynamoDB transaction. A confirmed duplicate is identified by the fraud-result conditional-write cancellation reason. A confirmed customer-profile version conflict is identified separately; the pipeline reloads the profile and retries persistence without repeating scoring or velocity evaluation.

An ambiguous transport failure means the client did not receive a definitive response. DynamoDB may have committed the transaction, but the transport exception alone does not establish whether it committed. The original caller may receive an error despite successful persistence. Retrying the same transaction reference uses the idempotency path and can recover the stored result if the original transaction committed. Recovery of the original response is not guaranteed by the transport failure itself. Metrics are published separately and are not part of the three-record transaction.

## 11. Outcome feedback

`POST /feedback` records the real outcome of a transaction the calling client previously scored: `CONFIRMED_FRAUD`, `CHARGEBACK` or `LEGITIMATE` (case-insensitive), with optional `reported_at` (ISO 8601, defaults to now, at most 5 minutes in the future) and `note` (≤ 500 characters). Unknown fields are rejected.

The outcome is stored on the transaction's fraud result as `feedback_outcome`, `feedback_reported_at`, `feedback_received_at`, `feedback_client_id`, `feedback_note` and a `feedback_updates` count. The update is a single conditional write: the result must exist and belong to the caller (results without `client_id` belong to `legacy`). Otherwise the response is `404`, identical for unknown and foreign references. A later report replaces the earlier one. Feedback never changes the stored decision or score.

`scripts/accuracy_report.py` compares decisions with outcomes: catch rate (recall), precision and false-positive rate, for "flagged" (REVIEW or DECLINE) and "blocked" (DECLINE), per client and date range.

## 12. Errors

### Invalid JSON

HTTP `400`

    {
      "error": "Invalid JSON body"
    }

### Invalid request

HTTP `400`, with a JSON object containing an `error` string. Examples of current validation messages include:

- `Request body must be a JSON object`
- `Missing required field: transaction_reference`
- `transaction_reference must be a string`
- `transaction_reference cannot be empty`
- `transaction_reference must be 1-128 characters of letters, digits, '_', '.', ':', '/' or '-'`
- `customer_id must be an integer`
- `customer_id must be a positive integer`
- `amount must be numeric`
- `amount must be greater than zero`
- `merchant_name cannot be empty`
- `merchant_category cannot be empty`
- `Unsupported payment_method`
- `Unsupported status`
- `Invalid IP address`
- `transaction_time must be a string`
- `Invalid transaction_time`
- `transaction_time cannot be more than 5 minutes in the future`
- `<field> must be at most <N> characters`
- `currency cannot be empty`
- `merchant_id cannot be empty`
- `device_id cannot be empty`

The first encountered validation failure is returned; this is not a comprehensive list of every possible runtime failure.

### Authentication failure

Missing `Authorization` header: HTTP `401`:

    {
      "message": "Unauthorized"
    }

Rejected key or token (unknown, revoked, wrong secret, or legacy token when disabled): HTTP `403` (explicit deny). Both verified on the deployed staging API on 2026-12-07.

### Reference used by another client

HTTP `409`:

    {
      "error": "transaction_reference has already been used; send a unique reference"
    }

### Unexpected processing failure

The main Lambda handler logs the exception, emits a Lambda failure metric, and re-raises it. The API response is therefore governed by API Gateway's integration and gateway-response configuration; a custom JSON `500` body is not implemented in the shown handler.

## 13. Data stores, rate limits, and infrastructure

The SAM template defines three on-demand DynamoDB tables:

- `Transactions` stores transaction records keyed by customer and transaction-time key; it supplies historical records for velocity analysis.
- `CustomerProfiles` stores customer behavioral aggregates and known device, location, merchant, IP, and payment-method values. Atomic pipeline writes use profile-version conditions; legacy repository methods such as `save()` and `get_or_create()` remain available but are not used by the main API transaction pipeline.
- `FraudResults` stores the fraud evaluation and decision snapshot keyed by transaction reference, supporting idempotency and duplicate-result retrieval.

The main pipeline writes its fraud result, learned customer profile, and transaction record in one DynamoDB transaction. DynamoDB commits all three writes or none of them. The profile condition compares the version observed during the read (or requires the version attribute to be absent for a legacy profile); a confirmed conflict causes a consistent profile reload and bounded persistence retry. Scoring and velocity evaluation are not repeated during those retries. This protects concurrent writes made through the atomic pipeline; it does not make the still-available legacy unconditional profile `save()` method safe for concurrent mixed-writer use by other callers.

Confirmed duplicate recovery reads the stored fraud result with `ConsistentRead=True`, so the response is based on the winning stored result rather than the losing request's locally calculated result. A missing result after the conditional conflict remains an error.

The SAM template configures `/score` POST throttling with:

- Rate limit: 20 requests per second.
- Burst limit: 40 requests.

These are API Gateway throttling settings, not a promise of unlimited sustained throughput. Throttling behavior and client-visible responses are controlled by AWS API Gateway.

The template provisions those DynamoDB tables with deletion protection, point-in-time recovery, and CloudFormation Retain policies. It also defines CloudWatch alarms for Lambda errors/throttles and API Gateway errors/latency. These are candidate-template declarations; they do not by themselves establish live deployment or alarm activity.

## 14. Supported release invocation contract

- This release supports the declared API Gateway `POST /score` route.
- Invocations without an API Gateway request body are rejected with HTTP `400` (`Unsupported invocation: expected an API Gateway request with a JSON body`). The former synthetic batch fallback and `main.py` runner were removed; the handler never generates or scores synthetic transactions.
- Future batch support requires a separately approved invocation contract, implementation, and tests, plus infrastructure review if a new trigger is needed.
- The request and response contracts here reflect the current source code reviewed for this documentation.
- If validation behavior, model fields, decision thresholds, authentication settings, or deployment infrastructure change, update this file and `openapi.yaml` together.

## 15. Production data protection and rollback

The production `Transactions`, `CustomerProfiles`, and `FraudResults` tables require both DynamoDB point-in-time recovery (PITR) and deletion protection. The SAM template declares these settings so they remain part of the reviewed infrastructure configuration. PITR supports recovery to a prior point in time; deletion protection guards against accidental table deletion. Neither setting replaces the need to review infrastructure changes carefully.

The deployed Lambda functions currently use `$LATEST` without published versions or aliases. The production package is referenced from a versioned S3 bucket, but the CloudFormation template uses its bucket and key rather than pinning an S3 object version. Before a future deployment, preserve the original CloudFormation template and the exact production S3 object version and verify both remain available. The local release candidate is not a backup of the deployed package.

Automatic CloudFormation rollback following a failed update is different from intentionally restoring the previous production code after a successful update. An intentional rollback requires a separately approved stack update that references the preserved template and package. Rolling back Lambda code does not reverse DynamoDB transactions or restore customer-profile state written by the newer code.
