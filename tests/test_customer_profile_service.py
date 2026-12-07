from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

from src.models.customer_profile import CustomerProfile
from src.profiles.customer_profile_service import CustomerProfileService


def make_transaction(
    reference="TX-001",
    amount=125.50,
    status="APPROVED",
):
    return SimpleNamespace(
        customer_id=1001,
        transaction_reference=reference,
        amount=amount,
        merchant_name="Example Merchant",
        merchant_category="Retail",
        payment_method="CARD",
        device_type="MOBILE",
        transaction_time=datetime(
            2026, 12, 1, 12, 0, tzinfo=timezone.utc
        ),
        location="Lagos",
        ip_address="192.0.2.10",
        status=status,
    )


def make_profile():
    return CustomerProfile(customer_id=1001)


def test_get_profile_delegates_to_repository_without_creating():
    profile = make_profile()
    repository = MagicMock()
    repository.get_profile.return_value = profile

    service = CustomerProfileService(repository=repository)

    result = service.get_profile(1001)

    assert result is profile
    repository.get_profile.assert_called_once_with(1001)
    repository.get_or_create.assert_not_called()


def test_get_profile_can_request_strongly_consistent_repository_read():
    repository = MagicMock()
    service = CustomerProfileService(repository=repository)

    service.get_profile(1001, consistent_read=True)

    repository.get_profile.assert_called_once_with(
        1001,
        consistent_read=True,
    )


def test_learn_from_profile_updates_profile_without_saving():
    profile = make_profile()
    transaction = make_transaction()
    repository = MagicMock()

    service = CustomerProfileService(repository=repository)

    result = service.learn_from_profile(profile, transaction)

    assert result is profile
    assert profile.total_transactions == 1
    assert profile.total_amount == 125.50
    assert profile.average_amount == 125.50
    assert profile.highest_amount == 125.50
    assert profile.lowest_amount == 125.50
    assert profile.successful_transactions == 1
    assert profile.failed_transactions == 0

    assert profile.first_seen == transaction.transaction_time
    assert profile.last_seen == transaction.transaction_time

    assert profile.known_devices == ["MOBILE"]
    assert profile.known_locations == ["Lagos"]
    assert profile.known_merchants == ["Example Merchant"]
    assert profile.known_ips == ["192.0.2.10"]
    assert profile.known_payment_methods == ["CARD"]

    assert len(profile.recent_transactions) == 1
    assert (
        profile.recent_transactions[0]["transaction_reference"]
        == "TX-001"
    )

    repository.save.assert_not_called()
    repository.get_or_create.assert_not_called()


def test_learn_from_profile_tracks_failed_transactions():
    profile = make_profile()
    transaction = make_transaction(status="FAILED")

    service = CustomerProfileService(repository=MagicMock())

    service.learn_from_profile(profile, transaction)

    assert profile.failed_transactions == 1
    assert profile.successful_transactions == 0


def test_learn_from_profile_preserves_existing_profile_statistics():
    profile = make_profile()
    profile.total_transactions = 2
    profile.total_amount = 300.0
    profile.average_amount = 150.0
    profile.highest_amount = 200.0
    profile.lowest_amount = 100.0

    transaction = make_transaction(amount=250.0)
    service = CustomerProfileService(repository=MagicMock())

    service.learn_from_profile(profile, transaction)

    assert profile.total_transactions == 3
    assert profile.total_amount == 550.0
    assert profile.average_amount == 550.0 / 3
    assert profile.highest_amount == 250.0
    assert profile.lowest_amount == 100.0


def test_learn_from_profile_keeps_only_latest_twenty_transactions():
    profile = make_profile()
    profile.recent_transactions = [
        {"transaction_reference": f"OLD-{i}"}
        for i in range(20)
    ]

    service = CustomerProfileService(repository=MagicMock())

    service.learn_from_profile(
        profile,
        make_transaction(reference="NEW-001"),
    )

    assert len(profile.recent_transactions) == 20
    assert (
        profile.recent_transactions[-1]["transaction_reference"]
        == "NEW-001"
    )
    assert (
        profile.recent_transactions[0]["transaction_reference"]
        == "OLD-1"
    )


def test_learn_preserves_existing_retrieve_update_save_contract():
    profile = make_profile()
    transaction = make_transaction()
    repository = MagicMock()
    repository.get_or_create.return_value = profile

    service = CustomerProfileService(repository=repository)

    result = service.learn(transaction)

    assert result is profile
    repository.get_or_create.assert_called_once_with(1001)
    repository.save.assert_called_once_with(profile)
    assert profile.total_transactions == 1
    assert profile.successful_transactions == 1
