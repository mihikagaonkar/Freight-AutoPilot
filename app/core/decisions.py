from enum import Enum


class PaymentDecision(str, Enum):
    """Terminal outcomes for a freight payment evaluation."""

    AUTO_APPROVE = "AUTO_APPROVE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    DISPUTE = "DISPUTE"
