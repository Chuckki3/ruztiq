from copy import deepcopy
from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError

from src.models.customer_profile import CustomerProfile
from src.models.fraud_result import FraudResult
from src.models.transaction import Transaction
from src.profiles.customer_profile_service import CustomerProfileService
from src.services.fraud_state_service import FraudStateService
from src.services.pipeline_service import PipelineService


def make_transaction(reference="TX-TEST-001", customer_id=1001, amount=125.0):
    return Transaction(
        customer_id=customer_id,
        transaction_reference=reference,
        amount=amount,
        merchant_name=f"Merchant {reference}",
        merchant_category="Retail",
        payment_method="CARD",
        device_type=f"Device {reference}",
        transaction_time=datetime(2026, 8, 5, 12, 0, tzinfo=UTC),
        location="Lagos",
        ip_address="192.0.2.1",
        status="APPROVED",
    )


def make_fraud_result(reference="TX-TEST-001", score=42):
    return FraudResult(
        transaction_reference=reference,
        risk_score=score,
        risk_level="MEDIUM",
        is_fraud=False,
        reasons="New Device",
        evaluated_at=datetime(2026, 8, 5, 12, 0, tzinfo=UTC),
    )


def make_decision(score=42):
    return {
        "decision": "REVIEW",
        "decision_reason": "Risk score requires additional review.",
        "risk_score": score,
        "risk_level": "MEDIUM",
        "is_fraud": False,
        "velocity_violation": False,
    }


def make_profile(version=3):
    profile = CustomerProfile(customer_id=1001, version=version)
    profile.total_transactions = 2
    profile.total_amount = 200.0
    profile.average_amount = 100.0
    profile.highest_amount = 150.0
    profile.lowest_amount = 50.0
    profile.known_devices = ["Known Device"]
    return profile


def make_pipeline(monkeypatch, profile=None, repository=None):
    from unittest.mock import MagicMock

    monkeypatch.setattr(
        "src.services.pipeline_service.MetricsService.transaction_processed",
        MagicMock(),
    )
    monkeypatch.setattr(
        "src.services.pipeline_service.MetricsService.fraud_score",
        MagicMock(),
    )
    monkeypatch.setattr(
        "src.services.pipeline_service.MetricsService.fraud_detected",
        MagicMock(),
    )
    monkeypatch.setattr(
        "src.services.metrics_service.MetricsService.publish_metrics",
        MagicMock(),
    )

    profile_service = CustomerProfileService(repository=MagicMock())
    state = FraudStateService(
        profile_service=profile_service,
        transaction_repository=MagicMock(),
    )
    state.get_existing_customer_profile = MagicMock(return_value=profile)
    state.get_customer_profile = MagicMock()
    state.get_recent_transactions = MagicMock(return_value=[])
    state.learn_from_transaction = MagicMock()
    state.persist_transaction = MagicMock()
    state.learn_from_profile = MagicMock(
        side_effect=profile_service.learn_from_profile
    )

    pipeline = PipelineService(
        fraud_state_service=state,
        fraud_repository=repository,
    )
    return pipeline


def make_profile_version_conflict():
    return ClientError(
        {
            "Error": {
                "Code": "TransactionCanceledException",
                "Message": "Customer profile version changed",
            },
            "CancellationReasons": [
                {"Code": "None"},
                {"Code": "ConditionalCheckFailed"},
                {"Code": "None"},
            ],
        },
        "TransactWriteItems",
    )


def test_pipeline_scores_then_submits_all_state_for_atomic_persistence(
    monkeypatch,
):
    from unittest.mock import MagicMock

    profile = make_profile()
    updated_profile = deepcopy(profile)
    transaction = make_transaction()
    fraud_result = make_fraud_result()
    decision = make_decision()
    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.return_value = True
    pipeline = make_pipeline(monkeypatch, profile, repository)
    pipeline.fraud_state_service.learn_from_profile = MagicMock(
        return_value=updated_profile
    )
    velocity_result = {"score": 0, "recent_transactions": 1, "is_violation": False}
    pipeline.velocity_engine.score = MagicMock(return_value=velocity_result)
    pipeline.fraud_engine.evaluate = MagicMock(return_value=fraud_result)
    pipeline.determine_decision = MagicMock(return_value=decision)

    result = pipeline.process_existing_transaction(transaction)

    pipeline.fraud_state_service.get_existing_customer_profile.assert_called_once_with(
        transaction.customer_id,
        consistent_read=True,
    )
    pipeline.fraud_state_service.get_customer_profile.assert_not_called()
    pipeline.fraud_engine.evaluate.assert_called_once_with(
        transaction,
        profile,
        velocity_result=velocity_result,
    )
    pipeline.velocity_engine.score.assert_called_once_with(
        transaction_time=transaction.transaction_time,
        transaction_history=[],
    )
    pipeline.determine_decision.assert_called_once()
    pipeline.fraud_state_service.learn_from_profile.assert_called_once_with(
        profile,
        transaction,
    )
    repository.persist_transaction_atomically.assert_called_once_with(
        result=fraud_result,
        decision=decision,
        profile=updated_profile,
        transaction=transaction,
    )
    pipeline.fraud_state_service.learn_from_transaction.assert_not_called()
    pipeline.fraud_state_service.persist_transaction.assert_not_called()
    assert result["fraud_result"] is fraud_result
    assert result["decision"] == decision


def test_pipeline_processes_transaction_in_correct_order(monkeypatch):
    from unittest.mock import MagicMock

    events = []
    transaction = make_transaction()
    profile = make_profile()
    updated_profile = deepcopy(profile)
    historical_transaction = make_transaction("TX-HISTORY")
    history = [historical_transaction]
    velocity_result = {
        "score": 0,
        "recent_transactions": 1,
        "is_violation": False,
    }
    fraud_result = make_fraud_result()
    decision = make_decision()
    repository = MagicMock()
    repository.get_result.side_effect = lambda reference: (
        events.append("result_lookup"), None
    )[1]
    repository.persist_transaction_atomically.side_effect = lambda **kwargs: (
        events.append("atomic_persist"), True
    )[1]
    pipeline = make_pipeline(monkeypatch, profile, repository)
    pipeline.fraud_state_service.get_existing_customer_profile.side_effect = (
        lambda customer_id, **kwargs: (events.append("profile_lookup"), profile)[1]
    )
    pipeline.fraud_state_service.get_recent_transactions.side_effect = (
        lambda **kwargs: (events.append("history_lookup"), history)[1]
    )
    pipeline.velocity_engine.score = MagicMock(
        side_effect=lambda **kwargs: (
            events.append("velocity_score"), velocity_result
        )[1]
    )

    def evaluate_fraud(*args, **kwargs):
        events.append("fraud_evaluation")
        assert profile.total_transactions == 2
        return fraud_result

    pipeline.fraud_engine.evaluate = MagicMock(side_effect=evaluate_fraud)
    pipeline.determine_decision = MagicMock(
        side_effect=lambda **kwargs: (events.append("decision"), decision)[1]
    )

    def learn_profile(profile_arg, transaction_arg):
        events.append("profile_learning")
        return updated_profile

    pipeline.fraud_state_service.learn_from_profile = MagicMock(
        side_effect=learn_profile
    )

    result = pipeline.process_existing_transaction(transaction)

    assert events == [
        "result_lookup",
        "profile_lookup",
        "history_lookup",
        "velocity_score",
        "fraud_evaluation",
        "decision",
        "profile_learning",
        "atomic_persist",
    ]
    repository.get_result.assert_called_once_with(
        transaction.transaction_reference
    )
    pipeline.fraud_state_service.get_existing_customer_profile.assert_called_once_with(
        transaction.customer_id,
        consistent_read=True,
    )
    pipeline.fraud_state_service.get_recent_transactions.assert_called_once_with(
        customer_id=transaction.customer_id,
        transaction_time=transaction.transaction_time,
        window_minutes=pipeline.velocity_engine.window_minutes,
        consistent_read=True,
        window_after_minutes=pipeline.velocity_engine.window_minutes,
    )
    pipeline.velocity_engine.score.assert_called_once_with(
        transaction_time=transaction.transaction_time,
        transaction_history=history,
    )
    pipeline.fraud_engine.evaluate.assert_called_once_with(
        transaction,
        profile,
        velocity_result=velocity_result,
    )
    pipeline.determine_decision.assert_called_once_with(
        fraud_result=fraud_result,
        velocity_result=velocity_result,
    )
    pipeline.fraud_state_service.learn_from_profile.assert_called_once_with(
        profile,
        transaction,
    )
    repository.persist_transaction_atomically.assert_called_once_with(
        result=fraud_result,
        decision=decision,
        profile=updated_profile,
        transaction=transaction,
    )
    assert result["fraud_result"] is fraud_result
    assert result["decision"] == decision


def test_pipeline_does_not_learn_transaction_before_fraud_evaluation(
    monkeypatch,
):
    from unittest.mock import MagicMock

    events = []
    profile = make_profile()
    transaction = make_transaction()
    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.return_value = True
    pipeline = make_pipeline(monkeypatch, profile, repository)
    pipeline.velocity_engine.score = MagicMock(return_value={"score": 0})

    def evaluate_fraud(*_args, **_kwargs):
        events.append("fraud")
        assert profile.total_transactions == 2
        return make_fraud_result()

    def determine_decision(*_args, **_kwargs):
        events.append("decision")
        return make_decision()

    def learn_profile(*_args, **_kwargs):
        events.append("learn")
        return profile

    pipeline.fraud_engine.evaluate = MagicMock(side_effect=evaluate_fraud)
    pipeline.determine_decision = MagicMock(side_effect=determine_decision)
    pipeline.fraud_state_service.learn_from_profile = MagicMock(
        side_effect=learn_profile
    )

    pipeline.process_existing_transaction(transaction)

    assert events == ["fraud", "decision", "learn"]


def test_pipeline_does_not_count_current_transaction_in_history(monkeypatch):
    from unittest.mock import MagicMock

    events = []
    transaction = make_transaction()
    historical_transaction = make_transaction("TX-PRIOR")
    history = [historical_transaction]
    profile = make_profile()
    velocity_result = {"score": 5, "recent_transactions": 1, "is_violation": False}
    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.side_effect = lambda **_kwargs: (
        events.append("atomic_persist"), True
    )[1]
    pipeline = make_pipeline(monkeypatch, profile, repository)
    pipeline.fraud_state_service.get_recent_transactions.side_effect = (
        lambda **_kwargs: (events.append("history_lookup"), history)[1]
    )
    pipeline.velocity_engine.score = MagicMock(
        side_effect=lambda **kwargs: (
            events.append("velocity_score"), velocity_result
        )[1]
    )
    pipeline.fraud_engine.evaluate = MagicMock(
        side_effect=lambda *_args, **_kwargs: (
            events.append("fraud_evaluation"), make_fraud_result()
        )[1]
    )
    pipeline.determine_decision = MagicMock(
        side_effect=lambda **_kwargs: (events.append("decision"), make_decision())[1]
    )

    pipeline.process_existing_transaction(transaction)

    pipeline.velocity_engine.score.assert_called_once_with(
        transaction_time=transaction.transaction_time,
        transaction_history=history,
    )
    assert transaction not in history
    assert events == [
        "history_lookup",
        "velocity_score",
        "fraud_evaluation",
        "decision",
        "atomic_persist",
    ]


def test_transaction_failure_propagates_without_separate_state_writes(
    monkeypatch,
):
    from unittest.mock import MagicMock

    profile = make_profile()
    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.side_effect = RuntimeError(
        "DynamoDB transaction failed"
    )
    pipeline = make_pipeline(monkeypatch, profile, repository)
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result()
    )
    pipeline.determine_decision = MagicMock(return_value=make_decision())

    with pytest.raises(RuntimeError, match="DynamoDB transaction failed"):
        pipeline.process_existing_transaction(make_transaction())

    repository.persist_transaction_atomically.assert_called_once()
    pipeline.fraud_state_service.learn_from_transaction.assert_not_called()
    pipeline.fraud_state_service.persist_transaction.assert_not_called()
    pipeline.fraud_state_service.profile_service.repository.save.assert_not_called()
    pipeline.fraud_state_service.transaction_repository.insert_transaction.assert_not_called()


def test_existing_duplicate_returns_stored_result_without_scoring_or_learning(
    monkeypatch,
):
    from unittest.mock import MagicMock

    repository = MagicMock()
    stored_result = make_fraud_result()
    stored_decision = make_decision()
    repository.get_result.return_value = {
        "fraud_result": stored_result,
        "decision": stored_decision,
    }
    pipeline = make_pipeline(monkeypatch, repository=repository)
    pipeline.fraud_engine.evaluate = MagicMock()
    pipeline.determine_decision = MagicMock()
    pipeline.velocity_engine.score = MagicMock()

    result = pipeline.process_existing_transaction(make_transaction())

    assert result["fraud_result"] is stored_result
    assert result["decision"] == stored_decision
    repository.get_result.assert_called_once_with("TX-TEST-001")
    pipeline.fraud_state_service.get_existing_customer_profile.assert_not_called()
    pipeline.fraud_state_service.get_recent_transactions.assert_not_called()
    pipeline.velocity_engine.score.assert_not_called()
    pipeline.fraud_engine.evaluate.assert_not_called()
    pipeline.determine_decision.assert_not_called()
    pipeline.fraud_state_service.learn_from_profile.assert_not_called()
    repository.persist_transaction_atomically.assert_not_called()


def test_competing_duplicate_returns_winning_result_without_state_write(
    monkeypatch,
):
    from unittest.mock import MagicMock

    repository = MagicMock()
    winning_result = make_fraud_result(score=91)
    losing_result = make_fraud_result(score=42)
    winning_decision = {
        **make_decision(91),
        "decision": "DECLINE",
    }
    repository.get_result.side_effect = [
        None,
        {"fraud_result": winning_result, "decision": winning_decision},
    ]
    repository.persist_transaction_atomically.return_value = False
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=losing_result
    )
    pipeline.determine_decision = MagicMock(return_value=make_decision())

    result = pipeline.process_existing_transaction(make_transaction())

    assert result["fraud_result"] is winning_result
    assert result["fraud_result"] is not losing_result
    assert result["decision"] == winning_decision
    repository.persist_transaction_atomically.assert_called_once()
    assert repository.get_result.call_args_list[1].kwargs == {
        "consistent_read": True
    }
    pipeline.fraud_state_service.learn_from_profile.assert_called_once()
    pipeline.fraud_state_service.learn_from_transaction.assert_not_called()
    pipeline.fraud_state_service.persist_transaction.assert_not_called()


def test_missing_winning_duplicate_result_uses_existing_error_path(monkeypatch):
    from unittest.mock import MagicMock

    repository = MagicMock()
    repository.get_result.side_effect = [None, None]
    repository.persist_transaction_atomically.return_value = False
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    metric_publisher = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.MetricsService.publish_metrics",
        metric_publisher,
    )

    with pytest.raises(
        RuntimeError,
        match="Fraud result disappeared after conditional write conflict",
    ):
        pipeline.process_existing_transaction(make_transaction())

    assert repository.get_result.call_count == 2
    assert repository.get_result.call_args_list[1].kwargs == {
        "consistent_read": True
    }
    repository.persist_transaction_atomically.assert_called_once()
    metric_data = metric_publisher.call_args.args[0]
    workflow = next(
        item
        for item in metric_data
        if item["MetricName"] == "AtomicPersistenceWorkflowDuration"
    )
    assert workflow["Dimensions"] == [
        {"Name": "Outcome", "Value": "DuplicateRecoveryFailure"}
    ]


def test_missing_profile_is_read_without_creation_and_initialized_for_transaction(
    monkeypatch,
):
    from unittest.mock import MagicMock

    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.return_value = True
    pipeline = make_pipeline(monkeypatch, profile=None, repository=repository)
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result()
    )
    pipeline.determine_decision = MagicMock(return_value=make_decision())
    learned_profile = CustomerProfile(customer_id=1001, version=0)
    pipeline.fraud_state_service.learn_from_profile = MagicMock(
        return_value=learned_profile
    )

    pipeline.process_existing_transaction(make_transaction())

    pipeline.fraud_state_service.get_existing_customer_profile.assert_called_once_with(
        1001,
        consistent_read=True,
    )
    pipeline.fraud_state_service.get_customer_profile.assert_not_called()
    profile_arg = pipeline.fraud_state_service.learn_from_profile.call_args.args[0]
    assert isinstance(profile_arg, CustomerProfile)
    assert profile_arg.customer_id == 1001
    assert profile_arg.total_transactions == 0
    assert profile_arg.version == 0
    repository.persist_transaction_atomically.assert_called_once()


def test_profile_version_conflict_reloads_state_and_rescores(
    monkeypatch,
):
    from unittest.mock import MagicMock

    class ConcurrentRepository:
        def __init__(self, initial_profile):
            self.profile = deepcopy(initial_profile)
            self.results = {}
            self.transactions = []
            self.attempts = []

        def get_result(self, reference):
            return self.results.get(reference)

        def persist_transaction_atomically(
            self,
            *,
            result,
            decision,
            profile,
            transaction,
        ):
            self.attempts.append((result, decision, deepcopy(profile), transaction))
            if result.transaction_reference in self.results:
                return False
            if profile.version != self.profile.version:
                raise make_profile_version_conflict()
            committed_profile = deepcopy(profile)
            committed_profile.version = (
                1 if self.profile.version is None else self.profile.version + 1
            )
            self.profile = committed_profile
            self.transactions.append(transaction.transaction_reference)
            self.results[result.transaction_reference] = {
                "fraud_result": result,
                "decision": decision,
            }
            return True

    initial_profile = make_profile(version=5)
    repository = ConcurrentRepository(initial_profile)

    first_transaction = make_transaction("TX-FIRST", amount=100.0)
    first_pipeline = make_pipeline(
        monkeypatch,
        deepcopy(initial_profile),
        repository,
    )
    first_pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result("TX-FIRST", score=20)
    )
    first_pipeline.determine_decision = MagicMock(
        return_value=make_decision(20)
    )
    first_pipeline.process_existing_transaction(first_transaction)

    assert repository.profile.version == 6
    assert repository.profile.total_transactions == 3
    assert repository.transactions == ["TX-FIRST"]

    second_transaction = make_transaction("TX-SECOND", amount=125.0)
    stale_profile = deepcopy(initial_profile)
    second_pipeline = make_pipeline(monkeypatch, repository=repository)

    def load_second_customer_profile(_customer_id, **_kwargs):
        if second_pipeline.fraud_state_service.get_existing_customer_profile.call_count == 1:
            return stale_profile
        return deepcopy(repository.profile)

    second_pipeline.fraud_state_service.get_existing_customer_profile.side_effect = (
        load_second_customer_profile
    )
    # The first evaluation sees stale state; the second sees the
    # committed TX-FIRST and therefore scores differently.
    stale_result = make_fraud_result("TX-SECOND", score=47)
    stale_decision = make_decision(47)
    fresh_result = make_fraud_result("TX-SECOND", score=63)
    fresh_decision = make_decision(63)
    second_pipeline.fraud_engine.evaluate = MagicMock(
        side_effect=[stale_result, fresh_result]
    )
    second_pipeline.determine_decision = MagicMock(
        side_effect=[stale_decision, fresh_decision]
    )

    result = second_pipeline.process_existing_transaction(second_transaction)

    assert len(repository.attempts) == 3
    # The stale attempt carried the stale decision and was rejected ...
    assert repository.attempts[1][0] is stale_result
    assert repository.attempts[1][2].version == 5
    # ... and the committed attempt carries the rescored decision.
    assert repository.attempts[2][0] is fresh_result
    assert repository.attempts[2][1] == fresh_decision
    assert repository.attempts[2][2].version == 6
    assert repository.results["TX-SECOND"]["fraud_result"] is fresh_result

    state = second_pipeline.fraud_state_service
    assert state.get_existing_customer_profile.call_count == 2
    assert all(
        call.kwargs == {"consistent_read": True}
        for call in state.get_existing_customer_profile.call_args_list
    )
    assert state.get_recent_transactions.call_count == 2
    assert all(
        call.kwargs["consistent_read"] is True
        for call in state.get_recent_transactions.call_args_list
    )
    # The rescore evaluated the profile reloaded after TX-FIRST committed.
    rescored_profile = second_pipeline.fraud_engine.evaluate.call_args_list[1].args[1]
    assert rescored_profile.version == 6
    assert state.learn_from_profile.call_count == 2
    assert second_pipeline.fraud_engine.evaluate.call_count == 2
    assert second_pipeline.determine_decision.call_count == 2
    assert result["fraud_result"] is fresh_result
    assert result["decision"] == fresh_decision
    assert repository.profile.version == 7
    assert repository.profile.total_transactions == 4
    assert repository.profile.total_amount == 425.0
    assert "Device TX-FIRST" in repository.profile.known_devices
    assert "Device TX-SECOND" in repository.profile.known_devices
    assert repository.transactions == ["TX-FIRST", "TX-SECOND"]


def test_unknown_transaction_cancellation_error_is_not_retried_or_returned_as_duplicate(
    monkeypatch,
):
    from unittest.mock import MagicMock

    error = ClientError(
        {
            "Error": {
                "Code": "TransactionCanceledException",
                "Message": "Unclassified cancellation",
            },
            "CancellationReasons": [None, None, None],
        },
        "TransactWriteItems",
    )
    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.side_effect = error
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result()
    )
    pipeline.determine_decision = MagicMock(return_value=make_decision())

    with pytest.raises(ClientError) as raised:
        pipeline.process_existing_transaction(make_transaction())

    assert raised.value is error
    repository.persist_transaction_atomically.assert_called_once()
    repository.get_result.assert_called_once_with("TX-TEST-001")
    pipeline.fraud_state_service.get_existing_customer_profile.assert_called_once_with(
        1001,
        consistent_read=True,
    )


def test_profile_version_conflicts_exhaust_after_four_total_attempts(
    monkeypatch,
):
    from unittest.mock import MagicMock

    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.side_effect = [
        make_profile_version_conflict(),
        make_profile_version_conflict(),
        make_profile_version_conflict(),
        make_profile_version_conflict(),
    ]
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    metric_publisher = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.MetricsService.publish_metrics",
        metric_publisher,
    )
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result()
    )
    pipeline.determine_decision = MagicMock(return_value=make_decision())

    with pytest.raises(ClientError):
        pipeline.process_existing_transaction(make_transaction())

    assert repository.persist_transaction_atomically.call_count == 4
    assert pipeline.fraud_state_service.get_existing_customer_profile.call_count == 4
    assert pipeline.fraud_state_service.get_recent_transactions.call_count == 4
    assert pipeline.fraud_engine.evaluate.call_count == 4
    assert pipeline.determine_decision.call_count == 4
    pipeline.fraud_state_service.learn_from_transaction.assert_not_called()
    pipeline.fraud_state_service.persist_transaction.assert_not_called()
    published = metric_publisher.call_args.args[0]
    workflow_metric = next(
        item
        for item in published
        if item["MetricName"] == "AtomicPersistenceWorkflowDuration"
    )
    retries_metric = next(
        item
        for item in published
        if item["MetricName"] == "AtomicPersistenceApplicationRetries"
    )
    assert workflow_metric["Dimensions"] == [
        {"Name": "Outcome", "Value": "ProfileConflictExhausted"}
    ]
    assert retries_metric["Value"] == 3


def test_persistence_workflow_metrics_capture_retry_context_and_success(
    monkeypatch,
):
    from unittest.mock import MagicMock

    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.side_effect = [
        make_profile_version_conflict(),
        True,
    ]
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    metric_publisher = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.MetricsService.publish_metrics",
        metric_publisher,
    )
    clock_values = iter([100.0, 100.045])
    monkeypatch.setattr(
        "src.services.pipeline_service.perf_counter",
        lambda: next(clock_values),
    )
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result(score=51)
    )
    pipeline.velocity_engine.score = MagicMock(
        return_value={"recent_transactions": 0, "is_violation": False}
    )
    pipeline.determine_decision = MagicMock(
        return_value=make_decision(score=51)
    )
    context = MagicMock()
    context.get_remaining_time_in_millis.return_value = 42000

    result = pipeline.process_existing_transaction(
        make_transaction(),
        context=context,
    )

    assert result["fraud_result"].risk_score == 51
    assert result["decision"]["risk_score"] == 51
    assert pipeline.fraud_engine.evaluate.call_count == 2
    assert pipeline.determine_decision.call_count == 2
    assert pipeline.velocity_engine.score.call_count == 2
    assert pipeline.fraud_state_service.learn_from_profile.call_count == 2
    context.get_remaining_time_in_millis.assert_called_once_with()

    metric_data = metric_publisher.call_args.args[0]
    workflow = next(
        item
        for item in metric_data
        if item["MetricName"] == "AtomicPersistenceWorkflowDuration"
    )
    retries = next(
        item
        for item in metric_data
        if item["MetricName"] == "AtomicPersistenceApplicationRetries"
    )
    remaining = next(
        item
        for item in metric_data
        if item["MetricName"] == "LambdaRemainingTimeAtPersistenceStart"
    )
    assert workflow["Dimensions"] == [
        {"Name": "Outcome", "Value": "Success"}
    ]
    assert workflow["Value"] == pytest.approx(45)
    assert retries["Value"] == 1
    assert remaining["Value"] == 42000


def test_duplicate_recovery_records_terminal_duplicate_workflow_outcome(
    monkeypatch,
):
    from unittest.mock import MagicMock

    winning_result = make_fraud_result("TX-TEST-001", score=8)
    winning_decision = make_decision(score=8)
    repository = MagicMock()
    repository.get_result.side_effect = [
        None,
        {"fraud_result": winning_result, "decision": winning_decision},
    ]
    repository.persist_transaction_atomically.return_value = False
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    metric_publisher = MagicMock()
    monkeypatch.setattr(
        "src.services.metrics_service.MetricsService.publish_metrics",
        metric_publisher,
    )
    pipeline.fraud_engine.evaluate = MagicMock(
        return_value=make_fraud_result(score=99)
    )
    pipeline.determine_decision = MagicMock(
        return_value=make_decision(score=99)
    )

    result = pipeline.process_existing_transaction(make_transaction())

    assert result["fraud_result"] is winning_result
    assert result["decision"] is winning_decision
    pipeline.fraud_state_service.learn_from_profile.assert_called_once()
    repository.persist_transaction_atomically.assert_called_once()
    metric_data = metric_publisher.call_args.args[0]
    workflow = next(
        item
        for item in metric_data
        if item["MetricName"] == "AtomicPersistenceWorkflowDuration"
    )
    assert workflow["Dimensions"] == [
        {"Name": "Outcome", "Value": "Duplicate"}
    ]
    assert not any(
        item["MetricName"] == "LambdaRemainingTimeAtPersistenceStart"
        for item in metric_data
    )


@pytest.mark.parametrize(
    "outcome,learns",
    [("APPROVE", True), ("REVIEW", True), ("DECLINE", False)],
)
def test_only_non_declined_transactions_are_learned(monkeypatch, outcome, learns):
    from unittest.mock import MagicMock

    repository = MagicMock()
    repository.get_result.return_value = None
    repository.persist_transaction_atomically.return_value = True
    pipeline = make_pipeline(monkeypatch, make_profile(), repository)
    pipeline.fraud_engine.evaluate = MagicMock(return_value=make_fraud_result())
    decision = dict(make_decision(), decision=outcome)
    pipeline.determine_decision = MagicMock(return_value=decision)

    pipeline.process_existing_transaction(make_transaction())

    learn = pipeline.fraud_state_service.learn_from_profile
    assert learn.called is learns
    # The profile is committed either way, so its version still advances.
    repository.persist_transaction_atomically.assert_called_once()
    committed = repository.persist_transaction_atomically.call_args.kwargs["profile"]
    if not learns:
        loaded = pipeline.fraud_state_service.get_existing_customer_profile.return_value
        assert committed is loaded
