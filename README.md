# RuztIQ

RuztIQ is a Python fraud-scoring API for evaluating a transaction before or during a fintech payment decision. It combines transaction attributes with available customer history and recent transaction velocity, then returns an explainable risk assessment and an operational recommendation.

RuztIQ is a decision-support component. `APPROVE`, `REVIEW`, and `DECLINE` are application outputs; downstream payment systems remain responsible for acting on them.

## What it evaluates

The fraud engine adds rule-based signals for high transaction amounts, late-night activity, high entertainment spend, high-value USSD transactions, failed payments, unfamiliar customer devices, locations, IP addresses and merchants, spending anomalies, repeated failures, and transaction velocity. Profile-based signals depend on a customer profile and its available history.

The current policy is implemented in `src/fraud/fraud_engine.py` and `src/decision/decision_engine.py`:

| Output | Current rule |
|---|---|
| Risk level | `LOW` 0–29, `MEDIUM` 30–59, `HIGH` 60+ |
| Fraud flag | True at a fraud score of 50 or more |
| `APPROVE` | Score below 40, unless a higher-priority rule applies |
| `REVIEW` | Velocity violation or score of 40–79, after decline rules |
| `DECLINE` | Score of 80+, or fraud flagged with score of at least 40 |

These are the candidate's current code rules, not claims about detection accuracy or payment outcomes. The response includes the score, risk level, fraud flag, triggered reasons, decision, decision reason, and velocity flag. See [API and operational documentation](documentation.md) and the separately maintained [OpenAPI specification](openapi.yaml).

## Architecture

```mermaid
flowchart LR
    Client -->|POST /score, Bearer token| Gateway[API Gateway]
    Gateway --> Authorizer[Lambda REQUEST authorizer]
    Authorizer --> Secrets[Secrets Manager]
    Gateway --> FraudLambda[Fraud detection Lambda]
    FraudLambda --> Pipeline[Validation, history, scoring and decision]
    Pipeline --> DynamoDB[(DynamoDB)]
    FraudLambda -. metrics and logs .-> CloudWatch[CloudWatch]
    Authorizer -. logs .-> CloudWatch
```

| Component | Responsibility |
|---|---|
| API Gateway | Exposes the authenticated `POST /score` route and configured throttling |
| Lambda authorizer | Validates per-client API keys (hashed in DynamoDB) or the legacy Secrets Manager token, and identifies the client |
| Fraud detection Lambda | Validates and converts requests, orchestrates history lookup, scoring, decisioning and persistence |
| DynamoDB | Stores transaction history, customer profiles and fraud-result/decision snapshots |
| Secrets Manager | Holds the legacy shared API token |
| CloudWatch | Receives application logs, Lambda/API alarms and RuztIQ custom metrics |

## Processing and data integrity

For a new transaction, the pipeline checks the transaction reference for an existing result, reads the existing customer profile without creating one, retrieves the customer's transactions within five minutes either side for velocity analysis, scores and decides, then applies learning in memory. The current transaction is not included in its own history, and profile learning does not affect the score currently being evaluated.

The fraud result, updated profile, and transaction record are submitted together through DynamoDB `TransactWriteItems`. A profile version condition detects concurrent profile updates; on a confirmed version conflict, the pipeline reloads the profile and reapplies learning without scoring again. The fraud-result conditional write is the duplicate guard. A duplicate returns the stored winning result through the normal response shape, without learning again. Duplicate recovery uses a strongly consistent read.

Metrics are published separately from the atomic data transaction. A transport failure can leave the caller uncertain whether DynamoDB committed; a transport exception alone does not establish the outcome. Retrying the same reference can return the saved result if the transaction committed, but does not guarantee recovery of the original response. Details and operational limitations are in [documentation.md](documentation.md).

## Request and authentication

The supported release route is API Gateway `POST /score`. Requests use JSON and a Bearer token. Validation rejects malformed JSON, unknown properties, missing or invalid fields, non-finite/non-positive amounts, malformed IP addresses, and unsupported status or payment-method values. Status and payment-method matching is case-insensitive and accepted values are normalized before scoring. Validation failures use HTTP 400. The complete request/response contract and compatibility notes are in [documentation.md](documentation.md) and [openapi.yaml](openapi.yaml).

## Technology

| Area | Implementation |
|---|---|
| Runtime | Python 3.11 on AWS Lambda |
| API | Amazon API Gateway REST API |
| Persistence | Amazon DynamoDB, on-demand tables, conditional transactional writes |
| Authentication | Lambda REQUEST authorizer: per-client API keys (`ApiClients` table) and the legacy Secrets Manager token |
| Observability | Amazon CloudWatch logs, alarms and custom metrics |
| Packaging | AWS SAM custom Makefile build with pinned runtime dependencies |
| Tests | pytest unit and integration-boundary tests with AWS clients mocked |

## Repository map

```text
src/
  behaviour/       velocity analysis
  decision/        operational decision policy
  fraud/           fraud scoring rules
  lambda_function/ API and authorizer entry points
  models/          transaction, profile and result models
  profiles/        profile learning and profile construction
  repositories/    DynamoDB access and atomic persistence
  services/        validation, routing and pipeline orchestration
tests/             unit and integration-boundary tests
infrastructure/    SAM template, deployment configuration and wrapper
documentation.md   API behavior, decisions and operational guidance
openapi.yaml       maintained API specification
```

## Local development

Use Python 3.11 where available. From the repository root:

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -p no:cacheprovider -q
```

The runtime pins are maintained in `src/requirements.txt`; root `requirements.txt` includes that manifest. Tests use mocks and are not evidence of live AWS behavior.

## AWS deployment

The SAM template and deployment wrapper are under `infrastructure/`. A deployment changes AWS resources and must be reviewed separately. Before any deployment, verify the intended account and region, inspect the exact release snapshot and dependency/artifact contents, validate the template, review the CloudFormation change set—including replacements and deletions—and obtain explicit approval. Do not treat this repository or a successful local test run as proof that a candidate is deployed or release-approved.

## Implementation status

- **Implemented in this release candidate:** API validation, additive fraud signals, decision policy, full-page retrieval within the configured history window, version-checked atomic persistence, duplicate recovery, and persistence observability.
- **Test evidence:** the latest recorded candidate result is **322 passed**. This is a release-candidate test result — not a claim that this test count is present on public `main` or that production deployment has passed release approval.
- **Production status:** this documentation does not establish that the candidate is deployed. Existing production infrastructure and the isolated candidate must be treated as separate baselines.
- **Hardening still in progress:** data-integrity validation, operational monitoring, recovery and rollback testing, and isolated demonstration deployment.
- **Out of scope:** batch/no-body invocation. The handler now rejects it with HTTP `400`; the former synthetic batch fallback was removed.

## Future integration direction

The API can be integrated as a synchronous scoring step in a fintech transaction lifecycle. A future integration should define the caller's timeout and retry behavior, stable transaction-reference ownership, decision handling, and operational escalation before connecting payment authorization systems. No external institution integration or production performance characteristic is implied by this repository.
