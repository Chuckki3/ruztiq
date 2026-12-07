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


def test_later_dated_transactions_inside_the_window_are_counted():
    """B8: a burst is counted whichever request commits first."""
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)

    history = [
        MockTransaction(now),
        MockTransaction(now + timedelta(microseconds=1)),
    ]

    engine = VelocityEngine(
        window_minutes=5,
        transaction_threshold=2,
    )

    result = engine.score(now, history)

    assert result["recent_transactions"] == 2
    assert result["is_violation"] is True


def test_sequential_traffic_counts_the_same_as_a_trailing_window():
    """With nothing dated later, the result equals the classic rule."""
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    history = [
        MockTransaction(now - timedelta(minutes=minutes))
        for minutes in (0.5, 1, 2, 4, 4.99, 5, 5.01, 9)
    ]

    engine = VelocityEngine(window_minutes=5, transaction_threshold=6)

    trailing = sum(
        1
        for transaction in history
        if now - timedelta(minutes=5) <= transaction.transaction_time <= now
    )
    assert trailing == 6
    assert engine.count_recent_transactions(now, history) == trailing
    assert engine.score(now, history)["is_violation"] is True


def test_transactions_that_cannot_share_one_window_are_not_added_together():
    """Four minutes before and four after span eight minutes, not five."""
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    history = [
        MockTransaction(now - timedelta(minutes=4)),
        MockTransaction(now + timedelta(minutes=4)),
    ]

    engine = VelocityEngine(window_minutes=5, transaction_threshold=2)

    assert engine.count_recent_transactions(now, history) == 1
    assert engine.score(now, history)["is_violation"] is False


def test_later_dated_transaction_outside_the_window_is_ignored():
    now = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    history = [
        MockTransaction(now + timedelta(minutes=5, seconds=1)),
    ]

    engine = VelocityEngine(window_minutes=5, transaction_threshold=1)

    assert engine.count_recent_transactions(now, history) == 0


def test_burst_count_does_not_depend_on_which_request_is_scored():
    """Every member of a burst sees the rest of it, early or late."""
    start = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
    burst = [start + timedelta(seconds=second) for second in range(8)]
    engine = VelocityEngine(window_minutes=5, transaction_threshold=5)

    for index, moment in enumerate(burst):
        others = [MockTransaction(t) for i, t in enumerate(burst) if i != index]
        assert engine.count_recent_transactions(moment, others) == 7
        assert engine.score(moment, others)["is_violation"] is True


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
