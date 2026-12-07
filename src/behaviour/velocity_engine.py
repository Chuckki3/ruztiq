from bisect import bisect_left, bisect_right
from datetime import UTC, datetime, timedelta


class VelocityEngine:
    """
    Detects unusually high transaction frequency for a customer.

    The engine is intentionally independent of persistence and the
    FraudEngine. It receives transaction history and determines
    whether the customer has exceeded a configurable velocity limit.
    """

    DEFAULT_WINDOW_MINUTES = 5
    DEFAULT_TRANSACTION_THRESHOLD = 5

    def __init__(
        self,
        window_minutes=DEFAULT_WINDOW_MINUTES,
        transaction_threshold=DEFAULT_TRANSACTION_THRESHOLD,
    ):
        if window_minutes <= 0:
            raise ValueError(
                "window_minutes must be greater than zero"
            )

        if transaction_threshold <= 0:
            raise ValueError(
                "transaction_threshold must be greater than zero"
            )

        self.window_minutes = window_minutes
        self.transaction_threshold = transaction_threshold

    def count_recent_transactions(
        self,
        transaction_time,
        transaction_history,
    ):
        """
        Return the largest number of other transactions that fall in
        a single ``window_minutes`` window containing transaction_time.

        Windows may extend before or after transaction_time, so the
        count does not depend on the order in which concurrent
        requests are processed. A burst is counted the same way
        whichever request in it happens to commit first.

        When no history is dated after transaction_time (ordinary,
        sequential traffic), the largest window is the one ending at
        transaction_time, so the result equals the classic
        "transactions in the preceding window" count.

        transaction_history should contain Transaction objects.
        """
        if not transaction_history:
            return 0

        anchor = self._as_utc(transaction_time)
        window = timedelta(minutes=self.window_minutes)

        times = sorted(
            moment
            for moment in (
                self._as_utc(transaction.transaction_time)
                for transaction in transaction_history
            )
            if anchor - window <= moment <= anchor + window
        )

        if not times:
            return 0

        # A window [start, start + window] contains the anchor when
        # anchor - window <= start <= anchor. Sliding it, the count
        # only changes at transaction times, so the maximum is found
        # at the bounds or where the window starts on a transaction.
        candidate_starts = {anchor - window, anchor}
        candidate_starts.update(
            moment for moment in times if moment <= anchor
        )

        return max(
            bisect_right(times, start + window)
            - bisect_left(times, start)
            for start in candidate_starts
        )

    @staticmethod
    def _as_utc(moment):
        """Treat naive timestamps as UTC so mixed history compares safely."""
        if moment.tzinfo is None:
            return moment.replace(tzinfo=UTC)
        return moment

    def is_velocity_violation(
        self,
        transaction_time,
        transaction_history,
    ):
        """
        Return True when transaction velocity reaches
        or exceeds the configured threshold.
        """
        recent_count = self.count_recent_transactions(
            transaction_time,
            transaction_history,
        )

        return (
            recent_count
            >= self.transaction_threshold
        )

    def score(
        self,
        transaction_time,
        transaction_history,
    ):
        """
        Return a velocity risk score and explanation.

        Returns:
            {
                "score": int,
                "recent_transactions": int,
                "is_violation": bool,
                "reason": str | None
            }
        """
        recent_count = self.count_recent_transactions(
            transaction_time,
            transaction_history,
        )

        violation = (
            recent_count
            >= self.transaction_threshold
        )

        if violation:
            return {
                "score": 25,
                "recent_transactions": recent_count,
                "is_violation": True,
                "reason": (
                    "High Transaction Velocity"
                ),
            }

        return {
            "score": 0,
            "recent_transactions": recent_count,
            "is_violation": False,
            "reason": None,
        }
