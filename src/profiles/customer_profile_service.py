from src.repositories.customer_profile_repository import (
    CustomerProfileRepository,
)


class CustomerProfileService:
    """
    Maintains and learns customer behavioural profiles.

    RuztIQ uses these profiles to understand what is
    normal for each customer and identify behavioural changes
    that may indicate fraud.

    The service is responsible for:
    - Building customer transaction history
    - Tracking spending behaviour
    - Tracking known devices
    - Tracking known IP addresses
    - Tracking known locations
    - Tracking known merchants
    - Tracking payment methods
    - Tracking successful and failed transactions
    - Detecting behavioural anomalies
    - Maintaining recent transaction history
    """

    # Maximum number of transactions retained in the profile.
    # The complete transaction history remains in the transactions
    # table; this is only a lightweight behavioural window.
    MAX_RECENT_TRANSACTIONS = 20

    # Minimum history required before amount anomaly detection
    # becomes meaningful.
    MIN_TRANSACTIONS_FOR_AMOUNT_ANOMALY = 10

    # Default multiplier for unusual spending detection.
    DEFAULT_AMOUNT_ANOMALY_MULTIPLIER = 5

    # Failed transaction threshold.
    DEFAULT_FAILED_ATTEMPT_THRESHOLD = 5

    def __init__(self, repository=None):
        """
        Initialise the customer profile service.

        The repository is injectable so the service can be tested
        independently and the underlying persistence implementation
        can be replaced in the future.
        """
        self.repository = (
            repository
            if repository is not None
            else CustomerProfileRepository()
        )

    # ==========================================================
    # PROFILE RETRIEVAL
    # ==========================================================

    def get_or_create(self, customer_id):
        """
        Retrieve an existing customer profile or create one.

        Persistence remains behind the customer profile service
        boundary so callers do not need to access the repository
        directly.
        """
        return self.repository.get_or_create(customer_id)

    # ==========================================================
    # PROFILE LEARNING
    # ==========================================================

    def get_profile(self, customer_id, consistent_read=False):
        """
        Retrieve an existing profile without creating a new record.

        This is useful when a caller needs to evaluate a transaction
        before deciding whether any customer state should be written.
        """
        if consistent_read:
            return self.repository.get_profile(
                customer_id,
                consistent_read=True,
            )

        return self.repository.get_profile(customer_id)

    # ==========================================================

    # PROFILE LEARNING

    # ==========================================================

    def learn_from_profile(self, profile, transaction):
        """
        Apply transaction learning to an existing in-memory profile.

        This method deliberately performs no persistence. Callers
        coordinating an atomic state update can include the returned
        profile in that update.
        """

        # ------------------------------------------------------
        # Transaction statistics
        # ------------------------------------------------------

        profile.total_transactions += 1
        profile.total_amount += transaction.amount
        profile.average_amount = (
            profile.total_amount
            / profile.total_transactions
        )

        # ------------------------------------------------------
        # Highest / lowest transaction amount
        # ------------------------------------------------------

        if (
            profile.total_transactions == 1
            or transaction.amount > profile.highest_amount
        ):
            profile.highest_amount = transaction.amount

        if (
            profile.total_transactions == 1
            or transaction.amount < profile.lowest_amount
        ):
            profile.lowest_amount = transaction.amount

        # ------------------------------------------------------
        # First / last seen
        # ------------------------------------------------------

        if profile.first_seen is None:
            profile.first_seen = transaction.transaction_time

        profile.last_seen = transaction.transaction_time

        # ------------------------------------------------------
        # Known devices
        # ------------------------------------------------------

        if transaction.device_type not in profile.known_devices:
            profile.known_devices.append(transaction.device_type)

        # ------------------------------------------------------
        # Known locations
        # ------------------------------------------------------

        if transaction.location not in profile.known_locations:
            profile.known_locations.append(transaction.location)

        # ------------------------------------------------------
        # Known merchants
        # ------------------------------------------------------

        if transaction.merchant_name not in profile.known_merchants:
            profile.known_merchants.append(transaction.merchant_name)

        # ------------------------------------------------------
        # Known IP addresses
        # ------------------------------------------------------

        if transaction.ip_address not in profile.known_ips:
            profile.known_ips.append(transaction.ip_address)

        # ------------------------------------------------------
        # Known payment methods
        # ------------------------------------------------------

        if (
            transaction.payment_method
            not in profile.known_payment_methods
        ):
            profile.known_payment_methods.append(
                transaction.payment_method
            )

        # ------------------------------------------------------
        # Successful / failed transactions
        # ------------------------------------------------------

        if transaction.status == "FAILED":
            profile.failed_transactions += 1
        else:
            profile.successful_transactions += 1

        # ------------------------------------------------------
        # Recent transaction history
        # ------------------------------------------------------

        recent_transaction = {
            "transaction_reference": (
                transaction.transaction_reference
            ),
            "amount": transaction.amount,
            "merchant_name": transaction.merchant_name,
            "merchant_category": (
                transaction.merchant_category
            ),
            "transaction_time": (
                transaction.transaction_time.isoformat()
            ),
            "device_type": transaction.device_type,
            "location": transaction.location,
            "ip_address": transaction.ip_address,
            "payment_method": transaction.payment_method,
            "status": transaction.status,
        }

        profile.recent_transactions.append(recent_transaction)

        profile.recent_transactions = (
            profile.recent_transactions[
                -self.MAX_RECENT_TRANSACTIONS:
            ]
        )

        return profile

    def learn(self, transaction):
        """
        Preserve the existing retrieve, learn, and save interface.

        This compatibility wrapper remains available to existing
        callers. Atomic pipeline processing will use
        learn_from_profile() instead.
        """
        profile = self.get_or_create(transaction.customer_id)

        updated_profile = self.learn_from_profile(
            profile,
            transaction,
        )

        self.repository.save(updated_profile)

        return updated_profile

    # ==========================================================
    # BEHAVIOURAL SIGNALS
    # ==========================================================

    def is_new_device(
        self,
        profile,
        transaction,
    ):
        """
        Returns True when the customer has never used this
        device before.
        """
        return (
            transaction.device_type
            not in profile.known_devices
        )

    def is_new_location(
        self,
        profile,
        transaction,
    ):
        """
        Returns True when the transaction originates from a
        location never previously associated with the customer.
        """
        return (
            transaction.location
            not in profile.known_locations
        )

    def is_new_ip(
        self,
        profile,
        transaction,
    ):
        """
        Returns True when the IP address has never previously
        been associated with the customer.
        """
        return (
            transaction.ip_address
            not in profile.known_ips
        )

    def is_new_merchant(
        self,
        profile,
        transaction,
    ):
        """
        Returns True when the customer has never previously
        transacted with this merchant.
        """
        return (
            transaction.merchant_name
            not in profile.known_merchants
        )

    def is_new_payment_method(
        self,
        profile,
        transaction,
    ):
        """
        Returns True when the customer is using a payment
        method not previously observed in their profile.
        """
        return (
            transaction.payment_method
            not in profile.known_payment_methods
        )

    # ==========================================================
    # SPENDING ANOMALY
    # ==========================================================

    def is_amount_anomaly(
        self,
        profile,
        transaction,
        multiplier=DEFAULT_AMOUNT_ANOMALY_MULTIPLIER,
    ):
        """
        Detects an unusually large transaction relative to
        the customer's historical spending behaviour.

        Amount anomaly detection only activates after the
        customer has sufficient transaction history.
        """
        if (
            profile.total_transactions
            < self.MIN_TRANSACTIONS_FOR_AMOUNT_ANOMALY
        ):
            return False

        if profile.average_amount <= 0:
            return False

        return (
            transaction.amount
            > profile.average_amount * multiplier
        )

    # ==========================================================
    # FAILED ATTEMPTS
    # ==========================================================

    def has_multiple_failed_attempts(
        self,
        profile,
        threshold=DEFAULT_FAILED_ATTEMPT_THRESHOLD,
    ):
        """
        Returns True when the customer has accumulated an
        unusual number of failed transactions.
        """
        return (
            profile.failed_transactions
            >= threshold
        )

    # ==========================================================
    # PROFILE CHANGE DETECTION
    # ==========================================================

    def get_behavior_signals(
        self,
        profile,
        transaction,
    ):
        """
        Evaluate all customer-profile behavioural signals for
        the current transaction.

        Returns a structured dictionary that can be consumed
        directly by FraudEngine.
        """
        return {
            "new_device": self.is_new_device(
                profile,
                transaction,
            ),
            "new_location": self.is_new_location(
                profile,
                transaction,
            ),
            "new_ip": self.is_new_ip(
                profile,
                transaction,
            ),
            "new_merchant": self.is_new_merchant(
                profile,
                transaction,
            ),
            "new_payment_method": (
                self.is_new_payment_method(
                    profile,
                    transaction,
                )
            ),
            "amount_anomaly": self.is_amount_anomaly(
                profile,
                transaction,
            ),
            "multiple_failed_attempts": (
                self.has_multiple_failed_attempts(
                    profile,
                )
            ),
        }

    # ==========================================================
    # CUSTOMER SUMMARY
    # ==========================================================

    def customer_summary(
        self,
        profile,
    ):
        """
        Return a compact summary of the customer's learned
        behavioural profile.

        Useful for:
        - Fraud explanations
        - API responses
        - Debugging
        - Dashboards
        - Future customer-risk modelling
        """
        return {
            "customer_id": profile.customer_id,
            "total_transactions": (
                profile.total_transactions
            ),
            "total_amount": profile.total_amount,
            "average_amount": profile.average_amount,
            "highest_amount": profile.highest_amount,
            "lowest_amount": profile.lowest_amount,
            "failed_transactions": (
                profile.failed_transactions
            ),
            "successful_transactions": (
                profile.successful_transactions
            ),
            "known_devices": len(
                profile.known_devices
            ),
            "known_locations": len(
                profile.known_locations
            ),
            "known_merchants": len(
                profile.known_merchants
            ),
            "known_ips": len(
                profile.known_ips
            ),
            "known_payment_methods": len(
                profile.known_payment_methods
            ),
            "recent_transactions": len(
                profile.recent_transactions
            ),
        }
