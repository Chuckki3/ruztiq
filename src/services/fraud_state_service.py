from src.profiles.customer_profile_service import (
    CustomerProfileService,
)
from src.repositories.transaction_repository import (
    TransactionRepository,
)


class FraudStateService:
    """
    Provides the operational customer state required by RuztIQ.

    This service creates a persistence boundary between the fraud
    decision pipeline and the underlying storage implementation.

    The fraud engines do not know where customer state comes from.

    PipelineService should interact with this service instead of
    reaching directly into persistence implementations.

    Current implementation:

        FraudStateService
                ↓
        CustomerProfileService
                ↓
        CustomerProfileRepository

        FraudStateService
                ↓
        TransactionRepository

    Future implementations may use another operational state store
    without requiring changes to FraudEngine, VelocityEngine or
    DecisionEngine.
    """

    def __init__(
        self,
        profile_service=None,
        transaction_repository=None,
    ):
        """
        Initialise the operational fraud state provider.

        Dependencies remain injectable so the service can be
        independently unit tested and replaced in future.
        """
        self.profile_service = (
            profile_service
            if profile_service is not None
            else CustomerProfileService()
        )

        self.transaction_repository = (
            transaction_repository
            if transaction_repository is not None
            else TransactionRepository()
        )

    # ==========================================================
    # CUSTOMER PROFILE
    # ==========================================================

    def get_customer_profile(
        self,
        customer_id,
    ):
        """
        Retrieve an existing customer profile or create one.

        CustomerProfileService owns the customer-profile persistence
        boundary. FraudStateService therefore does not access the
        underlying repository directly.
        """
        return self.profile_service.get_or_create(
            customer_id
        )

    def get_existing_customer_profile(
        self,
        customer_id,
        consistent_read=False,
    ):
        """
        Retrieve an existing profile without creating a new record.

        This supports transaction evaluation before state persistence.
        """
        if consistent_read:
            return self.profile_service.get_profile(
                customer_id,
                consistent_read=True,
            )

        return self.profile_service.get_profile(customer_id)

    # ==========================================================
    # RECENT TRANSACTION HISTORY
    # ==========================================================

    def get_recent_transactions(
        self,
        customer_id,
        transaction_time,
        window_minutes,
        consistent_read=False,
        window_after_minutes=0,
    ):
        """
        Retrieve historical transactions for velocity analysis.

        The current transaction is not persisted until after fraud
        evaluation, so this history represents prior activity.
        """
        kwargs = {
            "customer_id": customer_id,
            "transaction_time": transaction_time,
            "window_minutes": window_minutes,
        }
        if consistent_read:
            kwargs["consistent_read"] = True
        if window_after_minutes:
            kwargs["window_after_minutes"] = window_after_minutes
        return self.transaction_repository.get_recent_transactions(**kwargs)

    # ==========================================================
    # CUSTOMER LEARNING
    # ==========================================================

    def learn_from_transaction(
        self,
        transaction,
    ):
        """
        Update the customer's behavioural state after the
        transaction has been evaluated.
        """
        return self.profile_service.learn(
            transaction
        )

    def learn_from_profile(self, profile, transaction):
        """
        Apply behavioural learning to an in-memory profile.

        Persistence is intentionally left to the caller so profile
        changes can participate in an atomic state update.
        """
        return self.profile_service.learn_from_profile(
            profile,
            transaction,
        )

    # ==========================================================
    # TRANSACTION PERSISTENCE
    # ==========================================================

    def persist_transaction(
        self,
        transaction,
    ):
        """
        Persist the evaluated transaction for future historical
        and velocity analysis.
        """
        return self.transaction_repository.insert_transaction(
            transaction
        )

    # ==========================================================
    # SYNTHETIC TRANSACTION SUPPORT
    # ==========================================================

    def get_random_customer_id(self):
        """
        Return a customer identifier for synthetic transaction
        generation.

        This preserves the existing development/demo behaviour
        while keeping transaction-state access behind the state
        boundary.
        """
        return self.transaction_repository.get_random_customer_id()
