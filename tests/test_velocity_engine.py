from datetime import datetime, timedelta, UTC, timezone

from src.behaviour.velocity_engine import VelocityEngine


class MockTransaction:

    def __init__(self, transaction_time):
        self.transaction_time = transaction_time


def test_velocity_below_threshold():

    now = datetime.now(UTC)

    history = [
        MockTransaction(now - timedelta(minutes=1)),
        MockTransaction(now - timedelta(minutes=2)),
        MockTransaction(now - timedelta(minutes=3)),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=5,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 3
    assert result["is_violation"] is False
    assert result["score"] == 0
    assert result["reason"] is None


def test_velocity_threshold_triggered():

    now = datetime.now(UTC)

    history = [
        MockTransaction(now - timedelta(seconds=30)),
        MockTransaction(now - timedelta(minutes=1)),
        MockTransaction(now - timedelta(minutes=2)),
        MockTransaction(now - timedelta(minutes=3)),
        MockTransaction(now - timedelta(minutes=4)),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=5,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 5
    assert result["is_violation"] is True
    assert result["score"] == 25
    assert result["reason"] == "High Transaction Velocity"


def test_old_transactions_are_ignored():

    now = datetime.now(UTC)

    history = [
        MockTransaction(now - timedelta(minutes=10)),
        MockTransaction(now - timedelta(minutes=20)),
        MockTransaction(now - timedelta(minutes=30)),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=3,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 0
    assert result["is_violation"] is False
    assert result["score"] == 0


def test_transaction_exactly_at_window_start_is_included():

    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    boundary_transaction = MockTransaction(
        now - timedelta(minutes=5)
    )

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=1,
    )

    result = engine.score(now, [boundary_transaction])

    assert result["recent_transactions"] == 1
    assert result["is_violation"] is True
    assert result["score"] == 25


def test_transaction_just_outside_window_is_excluded():

    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    outside_transaction = MockTransaction(
        now - timedelta(minutes=5, microseconds=1)
    )

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=1,
    )

    result = engine.score(now, [outside_transaction])

    assert result["recent_transactions"] == 0
    assert result["is_violation"] is False
    assert result["score"] == 0


def test_transaction_at_end_boundary_is_included():

    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    history = [
        MockTransaction(now),
        MockTransaction(now + timedelta(microseconds=1)),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=1,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 1
    assert result["is_violation"] is True


def test_mixed_naive_and_aware_timestamps_are_supported():

    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    history = [
        MockTransaction(
            (now - timedelta(minutes=1)).replace(tzinfo=None)
        ),
        MockTransaction(
            now - timedelta(minutes=2)
        ),
        MockTransaction(
            (now - timedelta(minutes=3)).replace(tzinfo=None)
        ),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=3,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 3
    assert result["is_violation"] is True


def test_equivalent_timestamps_with_different_utc_offsets_match():

    now_utc = datetime(
        2026, 11, 29, 12, 0, 0, tzinfo=UTC
    )

    transaction_time = now_utc.astimezone(
        timezone(timedelta(hours=3))
    )

    historical_time = (
        now_utc - timedelta(minutes=2)
    ).astimezone(
        timezone(timedelta(hours=-5))
    )

    history = [
        MockTransaction(historical_time)
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=1,
    )

    result = engine.score(transaction_time, history)

    assert result["recent_transactions"] == 1
    assert result["is_violation"] is True
    assert result["score"] == 25
