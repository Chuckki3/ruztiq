# RuztIQ Integration Guide

For engineering teams connecting a payment platform to RuztIQ. It covers
everything needed to send transactions for scoring, handle every response
safely, and run a **shadow-mode pilot**: RuztIQ scores live transactions
while your existing controls keep making the real decisions.

The full API contract is in [`openapi.yaml`](../openapi.yaml). Scoring
rules are documented in [`documentation.md`](../documentation.md).

---

## 1. What RuztIQ does

You send one HTTPS request per transaction. RuztIQ:

1. Validates the request.
2. Scores it against fraud rules, the customer's learned behaviour (known
   devices, IPs, locations and merchants; spending pattern) and
   transaction velocity.
3. Returns a risk score, risk level, fraud flag, reasons, and an
   operational decision: `APPROVE`, `REVIEW` or `DECLINE`.
4. Stores the result. Sending the same `transaction_reference` again
   returns the stored result instead of scoring twice.

## 2. Onboarding

From the RuztIQ team you receive:

| Item | Example |
|---|---|
| Endpoint | `https://<api-id>.execute-api.eu-west-1.amazonaws.com/Prod/score` |
| API key | `rzq_<16 hex characters>_<secret>`, shown once; store it in your secrets manager |

Each partner gets its **own environment**: a separate API, separate
storage and a separate key. Your customers' data is never mixed with
another partner's.

## 3. Authentication

Send the key on every request:

```
Authorization: Bearer rzq_0123456789abcdef_<secret>
```

- Treat the key like a password: server-side only, never in mobile apps,
  browsers or logs.
- **Rotation:** ask for a second key, deploy it, confirm traffic works,
  then ask for the old key to be revoked. Both keys work in between.
- After revocation, a key can keep working for up to 5 minutes (cached
  authorization).

## 4. Request

`POST /score` with `Content-Type: application/json`. Unknown fields are
rejected.

| Field | Type | Required | Rules |
|---|---|---|---|
| `transaction_reference` | string | yes | **Unique per transaction**, 1–128 characters: `A-Z a-z 0-9 _ . : / -`. Your idempotency key; see §7 |
| `customer_id` | integer | yes | Your stable ID for the customer, 1 to 2⁵³−1. Use a pseudonymous ID, not a phone number or BVN |
| `amount` | number | yes | Greater than 0, in the transaction currency's major unit (e.g. naira) |
| `merchant_name` | string | yes | ≤ 200 characters |
| `merchant_category` | string | yes | ≤ 100 characters. Use consistent values; matching is exact |
| `payment_method` | string | yes | `CARD`, `TRANSFER` or `USSD` (case-insensitive) |
| `device_type` | string | yes | ≤ 100 characters, e.g. `MOBILE`, `WEB` |
| `location` | string | yes | ≤ 200 characters, e.g. `Lagos, Nigeria`. Use one consistent format |
| `ip_address` | string | yes | Valid IPv4 or IPv6 address of the customer |
| `status` | string | yes | Your outcome for the payment: `APPROVED` or `FAILED` |
| `transaction_time` | string | no | ISO 8601 with offset, e.g. `2026-12-07T18:30:00+01:00`. Defaults to now. More than 5 minutes in the future is rejected |
| `currency` | string | no | ≤ 16 characters. Accepted, not yet used in scoring |
| `merchant_id` | string | no | ≤ 128 characters. Accepted, not yet used in scoring |
| `device_id` | string | no | ≤ 128 characters. Accepted, not yet used in scoring |

**Consistency matters more than precision.** RuztIQ learns each customer's
normal devices, IPs, locations and merchants by exact match. If the same
phone is sometimes `MOBILE` and sometimes `Android`, it looks like a new
device each time and raises the score.

## 5. Response

HTTP `200`:

```json
{
  "transaction_reference": "HOSTCAP/2026/000123",
  "risk_score": 45,
  "risk_level": "MEDIUM",
  "is_fraud": false,
  "reasons": "New Device, New IP Address, First-Time Merchant",
  "decision": "REVIEW",
  "decision_reason": "Risk score requires additional review.",
  "velocity_violation": false
}
```

| Field | Meaning |
|---|---|
| `risk_score` | Additive score; higher is riskier |
| `risk_level` | `LOW` (< 30), `MEDIUM` (30–59), `HIGH` (≥ 60) |
| `is_fraud` | `true` when the score is ≥ 50 |
| `reasons` | Comma-separated signals that contributed, or `No suspicious activity` |
| `decision` | Recommended action: `APPROVE`, `REVIEW` or `DECLINE` |
| `decision_reason` | Why that decision was reached |
| `velocity_violation` | `true` when the customer made unusually many transactions in a 5-minute window |

Use **`decision`** to act. The other fields explain it. A customer's
very first transaction scores low because there is no history yet;
accuracy improves as RuztIQ learns their behaviour.

## 6. Errors

| Status | Meaning | What to do |
|---|---|---|
| `400` | Request failed validation; body is `{"error": "..."}` | Fix the request. Do not retry unchanged |
| `401` | `Authorization` header missing | Fix configuration. Do not retry |
| `403` | API key rejected (unknown, revoked or wrong) | Check the key. Do not retry |
| `409` | `transaction_reference` already used by another client | Use a unique reference. Do not retry unchanged |
| `429` | Rate limit exceeded | Retry with backoff (§7) |
| `500`, `502`, `503`, `504`, timeout, connection error | Temporary failure | Retry with backoff, **same reference** (§7) |

Rate limit per environment: 20 requests per second sustained, bursts up to
40. Ask the RuztIQ team if you need more.

## 7. Retries and idempotency

`transaction_reference` makes retries safe:

- **Always retry with the same reference.** If the first attempt was
  actually stored, the retry returns that stored result; nothing is scored
  or recorded twice.
- **Never reuse a reference for a different transaction.** RuztIQ does
  not compare payloads; a reused reference returns the first
  transaction's result.
- Retry only `429`, `5xx`, timeouts and connection errors. Never retry
  `400`, `401`, `403` or `409` unchanged.
- Use exponential backoff with jitter, for example 0.5 s, 1 s, 2 s (±25%),
  up to 3 attempts. In shadow mode, giving up after the last attempt is
  fine: log it and move on.

## 8. Shadow mode (the pilot)

In shadow mode, RuztIQ **never blocks or delays a real payment**:

1. Your system makes its normal decision and completes the payment as
   usual.
2. Asynchronously (a queue, background job or fire-and-forget task), send
   the transaction to RuztIQ with your final `status`.
3. Log RuztIQ's response next to your own outcome: reference, RuztIQ
   `decision`, `risk_score`, `reasons`, your decision, and any later
   chargeback or confirmed-fraud flag.
4. Report confirmed outcomes with `POST /feedback` (§9) as they become
   known: confirmed fraud, chargebacks and, ideally, transactions you
   know to be legitimate. RuztIQ's decisions are then measured against
   reality: how much fraud it catches, and how often it flags good
   customers.

Recommended settings: a 5-second client timeout, the retry policy above,
and alerting if more than 1% of calls fail over an hour.

Moving from shadow mode to acting on `DECLINE` or `REVIEW` should be a
joint decision, based on the measured results.

## 9. Reporting outcomes (`POST /feedback`)

Send one request per transaction whose real outcome you learn, using the
same endpoint host, key and headers as `/score`:

```
POST /feedback
{
  "transaction_reference": "HOSTCAP/2026/000123",
  "outcome": "CONFIRMED_FRAUD",
  "reported_at": "2026-12-20T09:15:00+01:00",
  "note": "Customer disputed the payment"
}
```

| Field | Required | Rules |
|---|---|---|
| `transaction_reference` | yes | A reference you previously sent to `/score` |
| `outcome` | yes | `CONFIRMED_FRAUD`, `CHARGEBACK` or `LEGITIMATE` |
| `reported_at` | no | When you learned the outcome; defaults to now |
| `note` | no | ≤ 500 characters; no personal data |

Responses: `200` `{"transaction_reference": "...", "outcome": "...", "recorded": true}`;
`400` invalid request; `404` no transaction with that reference for your
key. Reporting again for the same reference replaces the earlier outcome,
so corrections are simple. Outcomes never change RuztIQ's stored decision;
they are used to measure it. Retries are safe: retry `429` and `5xx` the
same way as for `/score`.

The more outcomes you report, including `LEGITIMATE` ones, the more
precise the accuracy figures from the pilot will be.

## 10. Examples

### curl

```bash
curl -sS -X POST "$RUZTIQ_ENDPOINT" \
  -H "Authorization: Bearer $RUZTIQ_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "transaction_reference": "HOSTCAP/2026/000123",
    "customer_id": 1001,
    "amount": 25000,
    "merchant_name": "Shoprite Jabi",
    "merchant_category": "Groceries",
    "payment_method": "CARD",
    "device_type": "MOBILE",
    "location": "Abuja, Nigeria",
    "ip_address": "102.89.1.10",
    "status": "APPROVED",
    "transaction_time": "2026-12-07T18:30:00+01:00",
    "currency": "NGN"
  }'
```

### Python (requests)

```python
import os
import random
import time

import requests

ENDPOINT = os.environ["RUZTIQ_ENDPOINT"]
API_KEY = os.environ["RUZTIQ_API_KEY"]
RETRYABLE = {429, 500, 502, 503, 504}


def score_transaction(payload, attempts=3, timeout=5):
    """Return RuztIQ's result, or None if it could not be scored."""
    headers = {"Authorization": f"Bearer {API_KEY}"}
    for attempt in range(attempts):
        try:
            response = requests.post(ENDPOINT, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException:
            response = None
        if response is not None and response.status_code == 200:
            return response.json()
        if response is not None and response.status_code not in RETRYABLE:
            # 400, 401, 403, 409: retrying the same request will not help.
            raise ValueError(f"RuztIQ rejected request: {response.status_code} {response.text}")
        if attempt < attempts - 1:
            time.sleep(0.5 * 2**attempt * random.uniform(0.75, 1.25))
    return None
```

### Node.js (18+)

```javascript
const RETRYABLE = new Set([429, 500, 502, 503, 504]);

export async function scoreTransaction(payload, attempts = 3) {
  for (let attempt = 0; attempt < attempts; attempt++) {
    let response;
    try {
      response = await fetch(process.env.RUZTIQ_ENDPOINT, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${process.env.RUZTIQ_API_KEY}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
        signal: AbortSignal.timeout(5000),
      });
    } catch {
      response = undefined;
    }
    if (response?.ok) return response.json();
    if (response && !RETRYABLE.has(response.status)) {
      throw new Error(`RuztIQ rejected request: ${response.status} ${await response.text()}`);
    }
    if (attempt < attempts - 1) {
      const delay = 500 * 2 ** attempt * (0.75 + Math.random() * 0.5);
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }
  return null;
}
```

## 11. Data handling

RuztIQ stores, per transaction: the request fields used for scoring, the
result and decision, and your client identifier. Per customer, it stores a
behaviour profile: known devices, IPs, locations, merchants and payment
methods, plus amount statistics and recent transactions. Data is held in
AWS `eu-west-1` (Ireland), encrypted at rest, with point-in-time recovery.

To minimise personal data, send pseudonymous `customer_id` values and no
names, phone numbers, BVNs or card numbers; the API has no fields for
them. Retention periods and deletion requests are agreed per partner
before the pilot.

## 12. Go-live checklist

- [ ] Key stored in your secrets manager, never in code or logs
- [ ] Unique `transaction_reference` per transaction; retries reuse it
- [ ] Consistent values for `device_type`, `location`, `merchant_category`
- [ ] Asynchronous call that cannot block or delay payments
- [ ] 5-second timeout; retry only `429`/`5xx`/timeouts; no retry on `400`/`401`/`403`/`409`
- [ ] RuztIQ responses logged next to your own decisions
- [ ] Test requests pass: a valid transaction (`200`), the same request again (identical `200`), a negative amount (`400`), a wrong key (`403`)
- [ ] Confirmed outcomes reported with `POST /feedback` (test: report an outcome for one of your test transactions and get `200`)
