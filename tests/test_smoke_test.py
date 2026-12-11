"""Smoke test script: expected outcomes, synthetic data only, nothing secret printed."""

import json
import random
from datetime import datetime, timezone

from scripts import smoke_test


def fake_api(monkeypatch, responses):
    sent = []

    def call(url, body, token=None, timeout=30):
        sent.append((url, body, token))
        return responses(url, body, token)

    monkeypatch.setattr(smoke_test, "call", call)
    return sent


def healthy(url, body, token):
    if token is None:
        return 401, "{}"
    if token.endswith("_wrong"):
        return 403, "{}"
    if url.endswith("/feedback"):
        return (404, "{}") if body["transaction_reference"].endswith("-UNKNOWN") else (200, "{}")
    if body["amount"] < 0:
        return 400, "{}"
    if token.lower().startswith("legacy"):
        return 409, "{}"
    return 200, json.dumps({"transaction_reference": body["transaction_reference"], "decision": "APPROVE"})


def test_healthy_api_passes_every_check(monkeypatch):
    sent = fake_api(monkeypatch, healthy)
    reference, results = smoke_test.run_checks(
        "https://api.example/Prod/score", "rzq_smoke", "legacy",
        now=datetime(2026, 12, 11, tzinfo=timezone.utc), rng=random.Random(1),
    )
    assert all(ok for *_, ok in results), results
    assert len(results) == 8
    assert reference.startswith("SMOKE-20261211T000000-")
    # Synthetic customers only, and feedback goes to the sibling route.
    assert all(b["customer_id"] >= 990000000 for u, b, _ in sent if u.endswith("/score"))
    assert {u for u, *_ in sent} == {"https://api.example/Prod/score", "https://api.example/Prod/feedback"}


def test_replay_with_different_body_fails(monkeypatch):
    bodies = iter(["first", "second"])

    def responses(url, body, token):
        if token == "rzq_smoke" and url.endswith("/score") and body["amount"] > 0:
            return 200, next(bodies)
        return healthy(url, body, token)

    fake_api(monkeypatch, responses)
    _, results = smoke_test.run_checks("https://api.example/Prod/score", "rzq_smoke", "legacy")
    replay = [r for r in results if r[0].startswith("Same request")][0]
    assert replay[3] is False


def test_rendered_report_never_contains_the_keys(monkeypatch):
    fake_api(monkeypatch, healthy)
    reference, results = smoke_test.run_checks("https://api.example/Prod/score", "rzq_abc_SECRET", "LEGACYSECRET")
    report = smoke_test.render("production", reference, results)
    assert "SECRET" not in report
    assert "8/8 passed" in report
