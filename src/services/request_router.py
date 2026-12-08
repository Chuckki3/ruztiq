import json
import logging

from src.models.api_transaction import APITransaction

from src.services.metrics_service import MetricsService

from src.services.pipeline_service import (
    PipelineService,
    ReferenceOwnedByAnotherClientError,
)

from src.services.validation_service import (
    ValidationService,
    ValidationError,
)

logger = logging.getLogger(__name__)


class RequestRouter:
    """
    Routes Lambda events to the appropriate pipeline.
    """

    def __init__(self):
        self.pipeline = PipelineService()
        self.validator = ValidationService()
        self._feedback = None

    @property
    def feedback(self):
        """Feedback service, created on first use (P5)."""
        if self._feedback is None:
            from src.services.feedback_service import FeedbackService

            self._feedback = FeedbackService()
        return self._feedback

    @staticmethod
    def _is_feedback_request(event):
        """True for POST /feedback (API Gateway resource or path)."""
        resource = str(event.get("resource") or "")
        path = str(event.get("path") or "")
        return resource == "/feedback" or path.rstrip("/").endswith("/feedback")

    def _handle_feedback(self, event):
        from src.services.feedback_service import (
            FeedbackNotFoundError,
            FeedbackValidationError,
        )

        def respond(status, payload):
            return {"statusCode": status, "body": json.dumps(payload)}

        body = event.get("body")
        if isinstance(body, str):
            try:
                body = json.loads(body)
            except json.JSONDecodeError:
                return respond(400, {"error": "Invalid JSON body"})

        try:
            feedback = self.feedback.validate(body)
            result = self.feedback.record(feedback, client_id=self._client_id(event))
        except FeedbackValidationError as exc:
            return respond(400, {"error": str(exc)})
        except FeedbackNotFoundError:
            return respond(
                404,
                {"error": "No scored transaction with this transaction_reference"},
            )

        return respond(200, result)

    @staticmethod
    def _client_id(event):
        """Return the API client identified by the authorizer, if any."""
        request_context = (event or {}).get("requestContext") or {}
        authorizer = request_context.get("authorizer") or {}
        client_id = authorizer.get("client_id")
        return str(client_id) if client_id else None

    def handle(self, event, context=None):
        """
        Route an API Gateway request: POST /feedback records an outcome;
        every other request with a body is scored.

        Invocations without a request body are rejected with HTTP 400.
        """

        event = event or {}

        #
        # API Request metric
        #
        MetricsService.api_request()

        #
        # Outcome feedback (POST /feedback)
        #
        if self._is_feedback_request(event):
            return self._handle_feedback(event)

        #
        # API Gateway request
        #
        if "body" in event:

            body = event["body"]

            #
            # Decode API Gateway JSON body.
            #
            # Malformed JSON is a client request error and
            # should therefore return HTTP 400 rather than
            # becoming an unhandled Lambda exception.
            #
            if isinstance(body, str):
                try:
                    body = json.loads(body)

                except json.JSONDecodeError:
                    MetricsService.validation_error()

                    return {
                        "statusCode": 400,
                        "body": json.dumps(
                            {
                                "error": "Invalid JSON body"
                            }
                        ),
                    }

            #
            # Validate request
            #
            try:
                self.validator.validate(body)

            except ValidationError as e:

                MetricsService.validation_error()

                return {
                    "statusCode": 400,
                    "body": json.dumps(
                        {
                            "error": str(e)
                        }
                    ),
                }

            #
            # Convert external API transaction
            # into the internal Transaction model.
            #
            api_transaction = APITransaction(**body)

            transaction = api_transaction.to_transaction()

            # The authorizer identifies the API client; its context
            # is the only source of client_id.
            transaction.client_id = self._client_id(event)

            #
            # Process the transaction through the
            # complete fraud detection pipeline.
            #
            try:
                if context is None:
                    result = self.pipeline.process_existing_transaction(
                        transaction
                    )
                else:
                    result = self.pipeline.process_existing_transaction(
                        transaction,
                        context=context,
                    )
            except ReferenceOwnedByAnotherClientError:
                return {
                    "statusCode": 409,
                    "body": json.dumps(
                        {
                            "error": (
                                "transaction_reference has already been "
                                "used; send a unique reference"
                            )
                        }
                    ),
                }

            #
            # Extract fraud evaluation result.
            #
            fraud = result["fraud_result"]

            #
            # Extract operational decision.
            #
            # The pipeline may return the decision either
            # as a dictionary or as a DecisionResult
            # dataclass/object.
            #
            decision_result = result.get("decision")

            if isinstance(decision_result, dict):

                decision = decision_result.get("decision")

                decision_reason = decision_result.get(
                    "decision_reason"
                )

                velocity_violation = decision_result.get(
                    "velocity_violation",
                    False,
                )

            else:

                decision = getattr(
                    decision_result,
                    "decision",
                    None,
                )

                decision_reason = getattr(
                    decision_result,
                    "decision_reason",
                    None,
                )

                velocity_violation = getattr(
                    decision_result,
                    "velocity_violation",
                    False,
                )

            #
            # Return the complete API response.
            #
            return {
                "statusCode": 200,
                "body": json.dumps(
                    {
                        "transaction_reference":
                            fraud.transaction_reference,

                        "risk_score":
                            fraud.risk_score,

                        "risk_level":
                            fraud.risk_level,

                        "is_fraud":
                            fraud.is_fraud,

                        "reasons":
                            fraud.reasons,

                        "decision":
                            decision,

                        "decision_reason":
                            decision_reason,

                        "velocity_violation":
                            velocity_violation,
                    }
                ),
            }

        #
        # Anything other than an API Gateway request is rejected. The
        # production handler must never generate or score synthetic
        # transactions (previously a body-less event ran a batch of
        # generated transactions against the live tables).
        #
        logger.warning(
            "Rejected invocation without an API Gateway request body"
        )

        return {
            "statusCode": 400,
            "body": json.dumps(
                {
                    "error": (
                        "Unsupported invocation: expected an API "
                        "Gateway request with a JSON body"
                    )
                }
            ),
        }
