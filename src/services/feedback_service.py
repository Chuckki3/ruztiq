"""
Outcome feedback (pilot step P5).

Partners report what really happened to a transaction RuztIQ scored:
confirmed fraud, a chargeback, or legitimate. The outcome is stored on the
transaction's fraud result so RuztIQ's decisions can be measured against
reality (see scripts/accuracy_report.py).

A client can only report on transactions it submitted. An unknown
reference and another client's reference both look like "not found", so
the endpoint cannot be used to discover which references exist.
"""

import logging
from datetime import datetime, timedelta, timezone

from botocore.exceptions import ClientError

from src.services.validation_service import ValidationService

logger = logging.getLogger(__name__)

# Client identity for the legacy shared token and for records written
# before per-client keys (matches pipeline_service.LEGACY_CLIENT_ID).
LEGACY_CLIENT_ID = "legacy"


class FeedbackValidationError(Exception):
    """The feedback request is malformed (HTTP 400)."""


class FeedbackNotFoundError(Exception):
    """No result with this reference exists for this client (HTTP 404)."""


class FeedbackService:
    VALID_OUTCOMES = frozenset({"CONFIRMED_FRAUD", "CHARGEBACK", "LEGITIMATE"})

    ALLOWED_FIELDS = frozenset(
        {"transaction_reference", "outcome", "reported_at", "note"}
    )

    MAX_NOTE_LENGTH = 500
    MAX_FUTURE_SKEW = timedelta(minutes=5)

    def __init__(self, fraud_repository=None):
        if fraud_repository is None:
            from src.repositories.fraud_repository import FraudRepository

            fraud_repository = FraudRepository()
        self.fraud_repository = fraud_repository

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def validate(self, payload, now=None):
        """Return a normalised feedback dict or raise FeedbackValidationError."""
        now = now or datetime.now(timezone.utc)

        if not isinstance(payload, dict):
            raise FeedbackValidationError("Request body must be a JSON object")

        unknown = sorted(set(payload) - self.ALLOWED_FIELDS)
        if unknown:
            raise FeedbackValidationError(f"Unknown field: {unknown[0]}")

        reference = payload.get("transaction_reference")
        if not isinstance(reference, str) or not reference.strip():
            raise FeedbackValidationError("transaction_reference is required")
        if not ValidationService.TRANSACTION_REFERENCE_PATTERN.fullmatch(reference):
            raise FeedbackValidationError(
                "transaction_reference must be 1-128 characters of letters, "
                "digits, '_', '.', ':', '/' or '-'"
            )

        outcome = payload.get("outcome")
        if not isinstance(outcome, str) or outcome.strip().upper() not in self.VALID_OUTCOMES:
            raise FeedbackValidationError(
                "outcome must be one of CONFIRMED_FRAUD, CHARGEBACK, LEGITIMATE"
            )
        outcome = outcome.strip().upper()

        reported_at = payload.get("reported_at")
        if reported_at is None:
            reported_at_value = now
        else:
            if not isinstance(reported_at, str):
                raise FeedbackValidationError("reported_at must be an ISO 8601 string")
            try:
                reported_at_value = datetime.fromisoformat(reported_at)
            except ValueError:
                raise FeedbackValidationError("Invalid reported_at")
            if reported_at_value.tzinfo is None:
                reported_at_value = reported_at_value.replace(tzinfo=timezone.utc)
            if reported_at_value > now + self.MAX_FUTURE_SKEW:
                raise FeedbackValidationError(
                    "reported_at cannot be more than 5 minutes in the future"
                )

        note = payload.get("note")
        if note is not None:
            if not isinstance(note, str):
                raise FeedbackValidationError("note must be a string")
            if len(note) > self.MAX_NOTE_LENGTH:
                raise FeedbackValidationError(
                    f"note must be at most {self.MAX_NOTE_LENGTH} characters"
                )
            note = note.strip() or None

        return {
            "transaction_reference": reference,
            "outcome": outcome,
            "reported_at": reported_at_value.astimezone(timezone.utc).isoformat(),
            "note": note,
        }

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------

    def record(self, feedback, client_id=None, now=None):
        """
        Store feedback on the client's own fraud result.

        Later reports for the same reference replace earlier ones (a
        correction); feedback_updates counts how many were received.
        """
        now = now or datetime.now(timezone.utc)
        caller = client_id or LEGACY_CLIENT_ID

        set_clauses = [
            "feedback_outcome = :outcome",
            "feedback_reported_at = :reported_at",
            "feedback_received_at = :received_at",
            "feedback_client_id = :caller",
        ]
        values = {
            ":outcome": feedback["outcome"],
            ":reported_at": feedback["reported_at"],
            ":received_at": now.astimezone(timezone.utc).isoformat(),
            ":caller": caller,
            ":one": 1,
            ":legacy": LEGACY_CLIENT_ID,
        }
        update = "SET " + ", ".join(set_clauses)
        if feedback.get("note"):
            update += ", feedback_note = :note"
            values[":note"] = feedback["note"]
        else:
            update += " REMOVE feedback_note"
        update += " ADD feedback_updates :one"

        # Owner check in the same write: the result must exist and belong
        # to the caller. Records without client_id belong to "legacy".
        condition = (
            "attribute_exists(transaction_reference) AND ("
            "client_id = :caller OR "
            "(attribute_not_exists(client_id) AND :caller = :legacy))"
        )

        try:
            self.fraud_repository.table.update_item(
                Key={"transaction_reference": feedback["transaction_reference"]},
                UpdateExpression=update,
                ConditionExpression=condition,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code == "ConditionalCheckFailedException":
                raise FeedbackNotFoundError(feedback["transaction_reference"]) from exc
            raise

        logger.info(
            "Feedback recorded | Reference=%s | Client=%s | Outcome=%s",
            feedback["transaction_reference"],
            caller,
            feedback["outcome"],
        )
        return {
            "transaction_reference": feedback["transaction_reference"],
            "outcome": feedback["outcome"],
            "recorded": True,
        }
