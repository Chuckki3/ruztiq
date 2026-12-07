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

    @staticmethod
    def _client_id(event):
        """Return the API client identified by the authorizer, if any."""
        request_context = (event or {}).get("requestContext") or {}
        authorizer = request_context.get("authorizer") or {}
        client_id = authorizer.get("client_id")
        return str(client_id) if client_id else None

    def handle(self, event, context=None):
        """
        Route an API Gateway request to the scoring pipeline.

        Invocations without a request body are rejected with HTTP 400.
        """

        event = event or {}

        #
        # API Request metric
        #
        MetricsService.api_request()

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
