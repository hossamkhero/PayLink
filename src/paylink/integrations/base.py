"""BillerAdapter, the interface every biller adapter implements, and BillerResult.

Only an adapter knows its biller's protocol, field names, units and error codes. Everything outside
integrations/ sees these types and nothing else (NFR-4, US-16).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from paylink.shared.money import Money


@dataclass(frozen=True, kw_only=True)
class PayRequest:
    """A payment as an adapter receives it. amount is always EGP; the adapter converts (A-6)."""

    reference: str  # PayLink's unique payment reference; the biller sees it on every call
    amount: Money
    input_fields: dict[str, str]
    callback_url: str | None = None  # for billers that answer later (TopUpNet)


@dataclass(frozen=True, kw_only=True)
class BillerResult:
    """What a biller said, in PayLink's terms. raw_code keeps the biller's own code for the logs."""

    biller_reference: str | None = None
    raw_code: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class BillerAccepted(BillerResult):
    """Paid, or for an inquiry: the bill exists and amount_due is what's owed."""

    amount_due: Money | None = None


@dataclass(frozen=True, kw_only=True)
class BillerRefused(BillerResult):
    """The biller said no. reason is written for the customer's SMS, not the biller's code."""

    reason: str


@dataclass(frozen=True, kw_only=True)
class BillerTimedOut(BillerResult):
    """No answer in time (BR-9). The biller may still have taken the payment."""


@dataclass(frozen=True, kw_only=True)
class BillerPending(BillerResult):
    """Taken for processing; the real answer comes later by callback."""


@dataclass(frozen=True, kw_only=True)
class BillerError(BillerResult):
    """The call itself broke (bad response, connection refused). Treat like a timeout."""

    message: str


class BillerAdapter(ABC):
    """One per biller. Built by the registry from the biller's catalog row."""

    def __init__(self, config: dict[str, Any], timeout_seconds: int) -> None:
        self.config = config
        self.timeout_seconds = timeout_seconds

    @abstractmethod
    def inquire(self, input_fields: dict[str, str]) -> BillerResult:
        """Ask what's owed. BillerAccepted carries amount_due."""

    @abstractmethod
    def pay(self, request: PayRequest) -> BillerResult:
        """Send a payment."""

    @abstractmethod
    def check_status(self, reference: str) -> BillerResult:
        """Ask what happened to an earlier payment (retries of UNKNOWN, BR-10)."""
