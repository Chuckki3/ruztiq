from unittest.mock import MagicMock

from src.services.metrics_service import MetricsService


def test_metric_batch_publishes_observations_once_with_fixed_dimensions(
    monkeypatch,
):
    put_metric_data = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.cloudwatch.put_metric_data",
        put_metric_data,
    )

    with MetricsService.metric_batch():
        MetricsService.atomic_persistence_attempt(
            duration_ms=12.5,
            outcome="Success",
            retry_attempts=1,
        )
        MetricsService.atomic_persistence_workflow(
            duration_ms=19.0,
            outcome="Success",
            application_retries=0,
            remaining_time_ms=40000,
        )

    put_metric_data.assert_called_once()
    call = put_metric_data.call_args.kwargs
    assert call["Namespace"] == "RuztIQ"
    assert [item["MetricName"] for item in call["MetricData"]] == [
        "AtomicPersistenceAttemptDuration",
        "AtomicPersistenceSdkRetriesReported",
        "AtomicPersistenceWorkflowDuration",
        "AtomicPersistenceApplicationRetries",
        "LambdaRemainingTimeAtPersistenceStart",
    ]
    assert call["MetricData"][0] == {
        "MetricName": "AtomicPersistenceAttemptDuration",
        "Value": 12.5,
        "Unit": "Milliseconds",
        "Dimensions": [{"Name": "Outcome", "Value": "Success"}],
    }
    assert call["MetricData"][1]["Value"] == 1
    assert call["MetricData"][1]["Unit"] == "Count"
    assert call["MetricData"][2]["Dimensions"] == [
        {"Name": "Outcome", "Value": "Success"}
    ]
    assert call["MetricData"][3]["Value"] == 0
    assert call["MetricData"][4]["Value"] == 40000
    assert all(
        "customer" not in str(item).lower()
        and "transaction" not in str(item).lower()
        for item in call["MetricData"]
    )


def test_metric_batch_omits_unavailable_sdk_retry_metadata(monkeypatch):
    put_metric_data = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.cloudwatch.put_metric_data",
        put_metric_data,
    )

    with MetricsService.metric_batch():
        MetricsService.atomic_persistence_attempt(
            duration_ms=1,
            outcome="AmbiguousTransportFailure",
            retry_attempts=None,
        )

    metric_data = put_metric_data.call_args.kwargs["MetricData"]
    assert [item["MetricName"] for item in metric_data] == [
        "AtomicPersistenceAttemptDuration"
    ]


def test_metric_publication_failure_is_swallowed(monkeypatch):
    put_metric_data = MagicMock(side_effect=RuntimeError("metrics unavailable"))
    monkeypatch.setattr(
        "src.services.metrics_service.cloudwatch.put_metric_data",
        put_metric_data,
    )

    with MetricsService.metric_batch():
        MetricsService.atomic_persistence_workflow(
            duration_ms=1,
            outcome="Success",
            application_retries=0,
        )

    put_metric_data.assert_called_once()
