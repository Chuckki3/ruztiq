"""Load test script: statistics, synthetic payloads, pacing, and a real HTTP run."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from scripts import load_test as lt
from src.services.validation_service import ValidationService


def test_percentile_uses_nearest_rank():
    values = list(range(1, 101))
    assert lt.percentile(values, 0.50) == 50
    assert lt.percentile(values, 0.90) == 90
    assert lt.percentile(values, 0.99) == 99
    assert lt.percentile([7], 0.99) == 7
    assert lt.percentile([], 0.5) is None


def test_payloads_are_synthetic_unique_and_valid():
    import random

    rng = random.Random(1)
    payloads = [lt.make_payload("RUN", n, 1000, rng) for n in range(200)]

    assert len({p["transaction_reference"] for p in payloads}) == 200
    assert all(p["transaction_reference"].startswith("LOAD-RUN-") for p in payloads)
    assert all(990100000 <= p["customer_id"] < 990101000 for p in payloads)
    assert all(p["merchant_name"].startswith("Load Test") for p in payloads)
    validator = ValidationService()
    for payload in payloads:
        assert validator.validate(payload) is True


def test_run_step_paces_requests_and_collects_results():
    sent = []

    def fake_sender(url, key, payload, timeout):
        sent.append(payload["transaction_reference"])
        return (429 if len(sent) % 5 == 0 else 200), 0.05

    clock = {"t": 0.0}
    results, elapsed = lt.run_step(
        "http://x/score", "k", rps=10, duration=2, run_id="R", customers=10, timeout=1,
        sender=fake_sender, sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
        clock=lambda: clock["t"], seed=3,
    )

    assert len(results) == 20
    assert elapsed == pytest.approx(1.9)  # last request due at 19/10 s
    summary = lt.summarise(10, results, 2.0)
    assert summary["statuses"] == {200: 16, 429: 4}
    assert summary["success_rate"] == 0.8
    assert summary["latency_ms"]["p50"] == pytest.approx(50)
    assert "429: 4" in lt.render(summary)


def test_refuses_without_key_or_against_production(monkeypatch, capsys):
    monkeypatch.delenv("RUZTIQ_API_KEY", raising=False)
    assert lt.main(["--endpoint", "https://x/Prod"]) == 2

    monkeypatch.setenv("RUZTIQ_API_KEY", "rzq_test")
    assert lt.main(["--endpoint", "https://sentineliq.example/Prod"]) == 2
    assert "production" in capsys.readouterr().err


def test_end_to_end_against_a_local_server(monkeypatch, tmp_path, capsys):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path, self.headers["Authorization"], body))
            status = 429 if len(received) % 4 == 0 else 200
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"decision": "APPROVE"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("RUZTIQ_API_KEY", "rzq_local_test")
    out = tmp_path / "result.json"

    try:
        code = lt.main([
            "--endpoint", f"http://127.0.0.1:{server.server_port}/Prod",
            "--steps", "20,40", "--duration", "0.5", "--json", str(out),
        ])
    finally:
        server.shutdown()

    assert code == 0
    assert len(received) == 30
    assert all(path == "/Prod/score" for path, _, _ in received)
    assert all(auth == "Bearer rzq_local_test" for _, auth, _ in received)
    report = json.loads(out.read_text())
    assert [step["sent"] for step in report["steps"]] == [10, 20]
    assert sum(step["statuses"].get("429", 0) for step in report["steps"]) == 7
    assert "Target 40 req/s" in capsys.readouterr().out
