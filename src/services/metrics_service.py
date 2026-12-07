import boto3
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar

logger = logging.getLogger(__name__)

cloudwatch = boto3.client("cloudwatch")
_metric_batch = ContextVar("ruztiq_metric_batch", default=None)


class MetricsService:
    """
    Publishes custom CloudWatch metrics for RuztIQ.
    """

    # Each environment publishes to its own namespace (set by the
    # template: "RuztIQ" in production, "RuztIQ-staging" in staging), so
    # test traffic never appears in production metrics.
    NAMESPACE = os.environ.get("METRICS_NAMESPACE", "RuztIQ")

    @classmethod
    def publish_metric(
        cls,
        metric_name: str,
        value: float,
        unit: str = "Count",
    ):

        cls.publish_metrics(
            [{"MetricName": metric_name, "Value": value, "Unit": unit}]
        )

    @classmethod
    def publish_metrics(cls, metric_data):
        """Publish a batch of metrics without affecting request outcomes."""
        if not metric_data:
            return

        try:
            cloudwatch.put_metric_data(
                Namespace=cls.NAMESPACE,
                MetricData=metric_data,
            )
        except Exception:
            logger.exception("Unable to publish RuztIQ metrics")

    @classmethod
    @contextmanager
    def metric_batch(cls):
        """Collect metrics for one operation and publish them in one call."""
        current_batch = _metric_batch.get()
        if current_batch is not None:
            yield
            return

        pending = []
        token = _metric_batch.set(pending)
        try:
            yield
        finally:
            _metric_batch.reset(token)
            cls.publish_metrics(pending)

    @classmethod
    def record_observation(
        cls,
        metric_name,
        value,
        unit,
        dimensions=None,
    ):
        """Add an observation to the active batch or publish it safely."""
        metric = {
            "MetricName": metric_name,
            "Value": value,
            "Unit": unit,
        }
        if dimensions:
            metric["Dimensions"] = [
                {"Name": name, "Value": dimension_value}
                for name, dimension_value in dimensions.items()
            ]

        pending = _metric_batch.get()
        if pending is not None:
            pending.append(metric)
        else:
            cls.publish_metrics([metric])

    @classmethod
    def atomic_persistence_attempt(
        cls,
        duration_ms,
        outcome,
        retry_attempts=None,
    ):
        cls.record_observation(
            "AtomicPersistenceAttemptDuration",
            duration_ms,
            "Milliseconds",
            {"Outcome": outcome},
        )
        if retry_attempts is not None:
            cls.record_observation(
                "AtomicPersistenceSdkRetriesReported",
                retry_attempts,
                "Count",
            )

    @classmethod
    def atomic_persistence_workflow(
        cls,
        duration_ms,
        outcome,
        application_retries,
        remaining_time_ms=None,
    ):
        cls.record_observation(
            "AtomicPersistenceWorkflowDuration",
            duration_ms,
            "Milliseconds",
            {"Outcome": outcome},
        )
        cls.record_observation(
            "AtomicPersistenceApplicationRetries",
            application_retries,
            "Count",
        )
        if remaining_time_ms is not None:
            cls.record_observation(
                "LambdaRemainingTimeAtPersistenceStart",
                remaining_time_ms,
                "Milliseconds",
            )

    @classmethod
    def transaction_processed(cls):

        cls.publish_metric(
            "TransactionsProcessed",
            1,
        )

    @classmethod
    def fraud_detected(cls):

        cls.publish_metric(
            "FraudDetected",
            1,
        )

    @classmethod
    def fraud_score(
        cls,
        score,
    ):

        cls.publish_metric(
            "FraudScore",
            score,
        )

    @classmethod
    def api_request(cls):

        cls.publish_metric(
            "ApiRequests",
            1,
        )

    @classmethod
    def validation_error(cls):

        cls.publish_metric(
            "ValidationErrors",
            1,
        )

    @classmethod
    def lambda_failure(cls):

        cls.publish_metric(
            "LambdaFailures",
            1,
        )
