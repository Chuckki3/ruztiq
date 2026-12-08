"""
Keep the published API contract (openapi.yaml) in step with what
ValidationService actually enforces, so integration partners are never
told a limit that the code does not apply, or vice versa.
"""

from pathlib import Path

import pytest
import yaml

from src.services.validation_service import ValidationService

OPENAPI = Path(__file__).resolve().parents[1] / "openapi.yaml"


@pytest.fixture(scope="module")
def request_properties():
    spec = yaml.safe_load(OPENAPI.read_text())
    return spec["components"]["schemas"]["TransactionRequest"]["properties"]


@pytest.mark.parametrize("field,limit", sorted(ValidationService.MAX_LENGTHS.items()))
def test_length_limits_match(request_properties, field, limit):
    assert request_properties[field].get("maxLength") == limit


def test_customer_id_range_matches(request_properties):
    customer_id = request_properties["customer_id"]
    assert customer_id["minimum"] == 1
    assert customer_id["maximum"] == ValidationService.MAX_CUSTOMER_ID


def test_transaction_reference_pattern_matches(request_properties):
    reference = request_properties["transaction_reference"]
    pattern = ValidationService.TRANSACTION_REFERENCE_PATTERN.pattern
    assert reference["pattern"] == f"^{pattern}$"
    assert reference["maxLength"] == 128


def test_request_fields_match(request_properties):
    assert set(request_properties) == set(ValidationService.ALLOWED_FIELDS)


def test_feedback_contract_matches_the_service():
    from src.services.feedback_service import FeedbackService

    spec = yaml.safe_load(OPENAPI.read_text())
    schema = spec["components"]["schemas"]["FeedbackRequest"]
    assert set(schema["properties"]) == set(FeedbackService.ALLOWED_FIELDS)
    assert set(schema["properties"]["outcome"]["enum"]) == set(FeedbackService.VALID_OUTCOMES)
    assert schema["properties"]["note"]["maxLength"] == FeedbackService.MAX_NOTE_LENGTH
    assert schema["properties"]["transaction_reference"]["pattern"] == (
        f"^{ValidationService.TRANSACTION_REFERENCE_PATTERN.pattern}$"
    )
    security_schemes = set(spec["components"]["securitySchemes"])
    for path in ("/score", "/feedback"):
        for requirement in spec["paths"][path]["post"]["security"]:
            assert set(requirement) <= security_schemes
