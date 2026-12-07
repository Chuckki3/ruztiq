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


def test_customer_id_zero_is_not_rejected_by_current_contract(
    validator,
    valid_payload,
):
    valid_payload["customer_id"] = 0

    assert validator.validate(valid_payload) is True


def test_negative_customer_id_is_not_rejected_by_current_contract(
    validator,
    valid_payload,
):
    valid_payload["customer_id"] = -1

    assert validator.validate(valid_payload) is True