import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from ipaddress import ip_address


class ValidationError(Exception):
    """Raised whenever an incoming API request is invalid."""


class ValidationService:
    REQUIRED_FIELDS = (
        "transaction_reference",
        "customer_id",
        "amount",
        "merchant_name",
        "merchant_category",
        "payment_method",
        "device_type",
        "location",
        "ip_address",
        "status",
    )

    OPTIONAL_FIELDS = (
        "transaction_time",
        "currency",
        "merchant_id",
        "device_id",
    )

    ALLOWED_FIELDS = frozenset(
        REQUIRED_FIELDS + OPTIONAL_FIELDS
    )

    VALID_PAYMENT_METHODS = frozenset({
        "CARD",
        "TRANSFER",
        "USSD",
    })

    VALID_STATUS = frozenset({
        "APPROVED",
        "FAILED",
    })

    # transaction_reference is the idempotency key, a DynamoDB key and
    # a value written to logs, so it is limited to a safe character set.
    TRANSACTION_REFERENCE_PATTERN = re.compile(r"[A-Za-z0-9_.:/-]{1,128}")

    # Upper bounds on free-text fields keep items well inside DynamoDB's
    # 400 KB item limit and stop oversized values reaching the profile.
    MAX_LENGTHS = {
        "merchant_name": 200,
        "merchant_category": 100,
        "device_type": 100,
        "location": 200,
        "ip_address": 45,
        "currency": 16,
        "merchant_id": 128,
        "device_id": 128,
    }

    # Largest integer that round-trips safely through JSON clients.
    MAX_CUSTOMER_ID = 2**53 - 1

    # Tolerated client clock skew for transaction_time.
    MAX_FUTURE_SKEW = timedelta(minutes=5)

    def validate(self, payload, now=None):
        """
        Validate an incoming fraud-scoring API request.

        ``now`` is the reference time for the future-timestamp check;
        it defaults to the current UTC time and is injectable for tests.

        Raises:
            ValidationError: If the payload violates the API contract.
        """
        if not isinstance(payload, dict):
            raise ValidationError(
                "Request body must be a JSON object"
            )

        # Reject properties that APITransaction cannot accept.
        unexpected_fields = set(payload) - self.ALLOWED_FIELDS

        if unexpected_fields:
            field = sorted(unexpected_fields, key=str)[0]
            raise ValidationError(
                f"Unexpected field: {field}"
            )

        # Required fields.
        for field in self.REQUIRED_FIELDS:
            if field not in payload:
                raise ValidationError(
                    f"Missing required field: {field}"
                )

        # transaction_reference.
        transaction_reference = payload["transaction_reference"]

        if not isinstance(transaction_reference, str):
            raise ValidationError(
                "transaction_reference must be a string"
            )

        if not transaction_reference.strip():
            raise ValidationError(
                "transaction_reference cannot be empty"
            )

        # fullmatch: re's "$" would also accept a trailing newline.
        if not self.TRANSACTION_REFERENCE_PATTERN.fullmatch(
            transaction_reference
        ):
            raise ValidationError(
                "transaction_reference must be 1-128 characters of "
                "letters, digits, '_', '.', ':', '/' or '-'"
            )

        # customer_id.
        customer_id = payload["customer_id"]

        # bool is a subclass of int in Python, so reject it explicitly.
        if isinstance(customer_id, bool) or not isinstance(
            customer_id, int
        ):
            raise ValidationError(
                "customer_id must be an integer"
            )

        if customer_id <= 0 or customer_id > self.MAX_CUSTOMER_ID:
            raise ValidationError(
                "customer_id must be a positive integer"
            )

        # amount.
        amount = payload["amount"]

        if isinstance(amount, bool) or not isinstance(
            amount, (int, float)
        ):
            raise ValidationError(
                "amount must be numeric"
            )

        try:
            decimal_amount = Decimal(str(amount))
        except (InvalidOperation, ValueError):
            raise ValidationError(
                "amount must be a finite number"
            )

        if not decimal_amount.is_finite():
            raise ValidationError(
                "amount must be a finite number"
            )

        if decimal_amount <= 0:
            raise ValidationError(
                "amount must be greater than zero"
            )

        # merchant_name.
        merchant_name = payload["merchant_name"]

        if not isinstance(merchant_name, str) or not merchant_name.strip():
            raise ValidationError(
                "merchant_name cannot be empty"
            )

        # merchant_category.
        merchant_category = payload["merchant_category"]

        if not isinstance(
            merchant_category, str
        ) or not merchant_category.strip():
            raise ValidationError(
                "merchant_category cannot be empty"
            )

        # payment_method.
        payment_method = payload["payment_method"]

        if not isinstance(payment_method, str):
            raise ValidationError(
                "Unsupported payment_method"
            )

        if payment_method.upper() not in self.VALID_PAYMENT_METHODS:
            raise ValidationError(
                "Unsupported payment_method"
            )

        # device_type.
        device_type = payload["device_type"]

        if not isinstance(device_type, str) or not device_type.strip():
            raise ValidationError(
                "device_type cannot be empty"
            )

        # location.
        location = payload["location"]

        if not isinstance(location, str) or not location.strip():
            raise ValidationError(
                "location cannot be empty"
            )

        # status.
        status = payload["status"]

        if not isinstance(status, str):
            raise ValidationError(
                "Unsupported status"
            )

        if status.upper() not in self.VALID_STATUS:
            raise ValidationError(
                "Unsupported status"
            )

        # IP address.
        ip_value = payload["ip_address"]

        if not isinstance(ip_value, str) or not ip_value.strip():
            raise ValidationError(
                "Invalid IP address"
            )

        try:
            ip_address(ip_value)
        except ValueError:
            raise ValidationError(
                "Invalid IP address"
            )

        # Optional transaction timestamp.
        transaction_time = payload.get("transaction_time")

        if transaction_time is not None:
            if not isinstance(transaction_time, str):
                raise ValidationError(
                    "transaction_time must be a string"
                )

            try:
                parsed_time = datetime.fromisoformat(transaction_time)
            except ValueError:
                raise ValidationError(
                    "Invalid transaction_time"
                )

            if parsed_time.tzinfo is None:
                parsed_time = parsed_time.replace(tzinfo=timezone.utc)

            reference_time = now or datetime.now(timezone.utc)
            if parsed_time > reference_time + self.MAX_FUTURE_SKEW:
                raise ValidationError(
                    "transaction_time cannot be more than 5 minutes "
                    "in the future"
                )

        # Optional currency.
        currency = payload.get("currency")

        if currency is not None:
            if not isinstance(currency, str) or not currency.strip():
                raise ValidationError(
                    "currency cannot be empty"
                )

        # Optional merchant_id.
        merchant_id = payload.get("merchant_id")

        if merchant_id is not None:
            if not isinstance(merchant_id, str) or not merchant_id.strip():
                raise ValidationError(
                    "merchant_id cannot be empty"
                )

        # Optional device_id.
        device_id = payload.get("device_id")

        if device_id is not None:
            if not isinstance(device_id, str) or not device_id.strip():
                raise ValidationError(
                    "device_id cannot be empty"
                )

        # Length limits (types were checked above).
        for field, max_length in self.MAX_LENGTHS.items():
            value = payload.get(field)
            if isinstance(value, str) and len(value) > max_length:
                raise ValidationError(
                    f"{field} must be at most {max_length} characters"
                )

        return True