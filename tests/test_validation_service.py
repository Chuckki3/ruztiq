from datetime import datetime, timezone

import pytest

from src.services.validation_service import (
    ValidationError,
    ValidationService,
)


@pytest.fixture
def validator():
    return ValidationService()


@pytest.fixture
def valid_payload():
    return {
        "transaction_reference": "API-TEST123456",
        "customer_id": 1001,
        "amount": 25000.00,
        "merchant_name": "Test Merchant",
        "merchant_category": "RETAIL",
        "payment_method": "CARD",
        "device_type": "MOBILE",
        "location": "Lagos, Nigeria",
        "ip_address": "197.210.70.10",
        "status": "APPROVED",
    }


def test_valid_payload_is_accepted(validator, valid_payload):
    assert validator.validate(valid_payload) is True


def test_valid_payload_with_all_optional_fields(
    validator,
    valid_payload,
):
    valid_payload.update({
        "transaction_time": "2026-08-27T18:30:00+01:00",
        "currency": "NGN",
        "merchant_id": "MERCHANT-001",
        "device_id": "DEVICE-001",
    })

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "not-an-object",
        123,
        True,
    ],
)
def test_non_object_payload_is_rejected(validator, payload):
    with pytest.raises(
        ValidationError,
        match="Request body must be a JSON object",
    ):
        validator.validate(payload)


@pytest.mark.parametrize(
    "field",
    ValidationService.REQUIRED_FIELDS,
)
def test_missing_required_field_is_rejected(
    validator,
    valid_payload,
    field,
):
    del valid_payload[field]

    with pytest.raises(
        ValidationError,
        match=f"Missing required field: {field}",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        True,
        "",
        "   ",
    ],
)
def test_invalid_transaction_reference_is_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["transaction_reference"] = value

    with pytest.raises(ValidationError):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        1.5,
        "1001",
        None,
    ],
)
def test_invalid_customer_id_is_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["customer_id"] = value

    with pytest.raises(
        ValidationError,
        match="customer_id must be an integer",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        "25000",
        None,
        [],
        {},
    ],
)
def test_non_numeric_amount_is_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["amount"] = value

    with pytest.raises(
        ValidationError,
        match="amount must be numeric",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        0,
        -1,
        -250.50,
    ],
)
def test_non_positive_amount_is_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["amount"] = value

    with pytest.raises(
        ValidationError,
        match="amount must be greater than zero",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_non_finite_amount_is_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["amount"] = value

    with pytest.raises(
        ValidationError,
        match="amount must be a finite number",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        0.01,
        1,
        25000.00,
        999999999999999999999999,
    ],
)
def test_valid_positive_amount_is_accepted(
    validator,
    valid_payload,
    value,
):
    valid_payload["amount"] = value

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "field",
    [
        "merchant_name",
        "merchant_category",
        "device_type",
        "location",
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        True,
        "",
        "   ",
    ],
)
def test_required_text_fields_reject_invalid_values(
    validator,
    valid_payload,
    field,
    value,
):
    valid_payload[field] = value

    with pytest.raises(ValidationError):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        "CARD",
        "card",
        "TRANSFER",
        "transfer",
        "USSD",
        "ussd",
    ],
)
def test_supported_payment_methods_are_accepted(
    validator,
    valid_payload,
    value,
):
    valid_payload["payment_method"] = value

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "CASH",
        "CRYPTO",
        123,
        True,
    ],
)
def test_unsupported_payment_methods_are_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["payment_method"] = value

    with pytest.raises(
        ValidationError,
        match="Unsupported payment_method",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        "APPROVED",
        "approved",
        "FAILED",
        "failed",
    ],
)
def test_supported_status_values_are_accepted(
    validator,
    valid_payload,
    value,
):
    valid_payload["status"] = value

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "PENDING",
        "DECLINED",
        123,
        True,
    ],
)
def test_unsupported_status_values_are_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["status"] = value

    with pytest.raises(
        ValidationError,
        match="Unsupported status",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        "127.0.0.1",
        "197.210.70.10",
        "::1",
        "2001:4860:4860::8888",
    ],
)
def test_valid_ip_addresses_are_accepted(
    validator,
    valid_payload,
    value,
):
    valid_payload["ip_address"] = value

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        "not-an-ip",
        "999.999.999.999",
        None,
        123,
        True,
    ],
)
def test_invalid_ip_addresses_are_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["ip_address"] = value

    with pytest.raises(
        ValidationError,
        match="Invalid IP address",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "value",
    [
        "2026-08-27T18:30:00+01:00",
        "2026-08-27T17:30:00",
        "2026-08-27T17:30:00Z",
    ],
)
def test_valid_transaction_timestamps_are_accepted(
    validator,
    valid_payload,
    value,
):
    valid_payload["transaction_time"] = value

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-date",
        "2026-99-99",
        123,
        True,
    ],
)
def test_invalid_transaction_timestamps_are_rejected(
    validator,
    valid_payload,
    value,
):
    valid_payload["transaction_time"] = value

    with pytest.raises(ValidationError):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "field",
    [
        "currency",
        "merchant_id",
        "device_id",
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        123,
        True,
        [],
    ],
)
def test_invalid_optional_text_fields_are_rejected(
    validator,
    valid_payload,
    field,
    value,
):
    valid_payload[field] = value

    with pytest.raises(ValidationError):
        validator.validate(valid_payload)


@pytest.mark.parametrize(
    "field",
    [
        "currency",
        "merchant_id",
        "device_id",
        "transaction_time",
    ],
)
def test_optional_fields_may_be_null(
    validator,
    valid_payload,
    field,
):
    valid_payload[field] = None

    assert validator.validate(valid_payload) is True


def test_unknown_property_is_rejected(
    validator,
    valid_payload,
):
    valid_payload["unexpected_field"] = "unexpected"

    with pytest.raises(
        ValidationError,
        match="Unexpected field: unexpected_field",
    ):
        validator.validate(valid_payload)


def test_multiple_unknown_properties_are_rejected_deterministically(
    validator,
    valid_payload,
):
    valid_payload["z_field"] = "value"
    valid_payload["a_field"] = "value"

    with pytest.raises(
        ValidationError,
        match="Unexpected field: a_field",
    ):
        validator.validate(valid_payload)


@pytest.mark.parametrize("customer_id", [0, -1, 2**53])
def test_customer_id_must_be_positive_and_json_safe(
    validator,
    valid_payload,
    customer_id,
):
    valid_payload["customer_id"] = customer_id

    with pytest.raises(ValidationError, match="positive integer"):
        validator.validate(valid_payload)


def test_largest_json_safe_customer_id_is_accepted(validator, valid_payload):
    valid_payload["customer_id"] = 2**53 - 1

    assert validator.validate(valid_payload) is True


# ----------------------------------------------------------------------
# B4: transaction_reference character set
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "reference",
    ["API-TEST123456", "TXN_2026.12.07:001", "HOSTCAP/2026/000123", "a", "x" * 128],
)
def test_safe_transaction_references_are_accepted(
    validator, valid_payload, reference
):
    valid_payload["transaction_reference"] = reference

    assert validator.validate(valid_payload) is True


@pytest.mark.parametrize(
    "reference",
    [
        "has space",
        "trailing-newline\n",
        "tab\there",
        "x" * 129,
        "\u00e9moji",
        "semi;colon",
        "quote'",
    ],
)
def test_unsafe_transaction_references_are_rejected(
    validator, valid_payload, reference
):
    valid_payload["transaction_reference"] = reference

    with pytest.raises(ValidationError, match="transaction_reference must be"):
        validator.validate(valid_payload)


# ----------------------------------------------------------------------
# B4: length limits
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "field,limit",
    [
        (field, limit)
        for field, limit in ValidationService.MAX_LENGTHS.items()
        if field != "ip_address"
    ],
)
def test_text_fields_have_length_limits(validator, valid_payload, field, limit):
    valid_payload[field] = "a" * limit
    assert validator.validate(valid_payload) is True

    valid_payload[field] = "a" * (limit + 1)
    with pytest.raises(ValidationError, match=f"at most {limit}"):
        validator.validate(valid_payload)


# ----------------------------------------------------------------------
# B4: future timestamps
# ----------------------------------------------------------------------

REFERENCE_NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "transaction_time",
    [
        "2099-01-01T00:00:00+00:00",
        "2026-12-07T12:05:01+00:00",
        "2026-12-07T13:05:01+01:00",
        "2026-12-07T12:05:01",
    ],
)
def test_future_transaction_time_is_rejected(
    validator, valid_payload, transaction_time
):
    valid_payload["transaction_time"] = transaction_time

    with pytest.raises(ValidationError, match="in the future"):
        validator.validate(valid_payload, now=REFERENCE_NOW)


@pytest.mark.parametrize(
    "transaction_time",
    [
        "2026-12-07T12:05:00+00:00",
        "2026-12-07T12:00:00+00:00",
        "2026-12-07T11:00:00",
        "2026-12-06T23:00:00-05:00",
    ],
)
def test_present_and_past_transaction_times_are_accepted(
    validator, valid_payload, transaction_time
):
    valid_payload["transaction_time"] = transaction_time

    assert validator.validate(valid_payload, now=REFERENCE_NOW) is True


def test_future_check_defaults_to_the_current_time(validator, valid_payload):
    valid_payload["transaction_time"] = "2099-01-01T00:00:00+00:00"

    with pytest.raises(ValidationError, match="in the future"):
        validator.validate(valid_payload)
