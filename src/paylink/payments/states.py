"""The payment life cycle: states and the only legal transitions (docs/RULES.md).

A payment is in exactly one state at a time. next_status() is the only way to move it: it looks
the (state, event) pair up in TRANSITIONS and refuses anything the life cycle does not allow
(FR-11, US-12).
"""

from collections.abc import Mapping
from enum import StrEnum

from paylink.shared.errors import Unprocessable


class PaymentStatus(StrEnum):
    INITIATED = "INITIATED"
    FUNDS_HELD = "FUNDS_HELD"
    SENT_TO_BILLER = "SENT_TO_BILLER"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    REJECTED = "REJECTED"
    REFUNDED = "REFUNDED"


# These are the end of the line: no event takes a payment out of them (docs/RULES.md).
FINAL_STATUSES = frozenset(
    {PaymentStatus.COMPLETED, PaymentStatus.REJECTED, PaymentStatus.REFUNDED}
)


class PaymentEvent(StrEnum):
    FUNDS_HELD = "FUNDS_HELD"
    REJECTED = "REJECTED"
    SENT_TO_BILLER = "SENT_TO_BILLER"
    CONFIRMED = "CONFIRMED"
    REFUSED = "REFUSED"
    TIMED_OUT = "TIMED_OUT"
    HOLD_RELEASED = "HOLD_RELEASED"


# Every legal (state, event) -> next state. The payment_transition_rule rows seeded by migration
# 0001 mirror the resulting (from, to) pairs; a unit test checks that the two agree.
TRANSITIONS: Mapping[PaymentStatus, Mapping[PaymentEvent, PaymentStatus]] = {
    PaymentStatus.INITIATED: {
        PaymentEvent.FUNDS_HELD: PaymentStatus.FUNDS_HELD,
        PaymentEvent.REJECTED: PaymentStatus.REJECTED,
    },
    PaymentStatus.FUNDS_HELD: {
        PaymentEvent.SENT_TO_BILLER: PaymentStatus.SENT_TO_BILLER,
    },
    PaymentStatus.SENT_TO_BILLER: {
        PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED,
        PaymentEvent.REFUSED: PaymentStatus.FAILED,
        PaymentEvent.TIMED_OUT: PaymentStatus.UNKNOWN,
    },
    PaymentStatus.UNKNOWN: {
        PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED,
        PaymentEvent.REFUSED: PaymentStatus.FAILED,
    },
    PaymentStatus.FAILED: {
        PaymentEvent.HOLD_RELEASED: PaymentStatus.REFUNDED,
    },
}


class IllegalTransition(Unprocessable):
    """The (state, event) pair is not in the life cycle; the payment keeps its state."""

    code = "ILLEGAL_TRANSITION"

    def __init__(self, current: PaymentStatus, event: PaymentEvent) -> None:
        super().__init__(
            f"{current} has no transition for {event}.",
            details={"from": current.value, "event": event.value},
        )

        self.current = current
        self.event = event


def next_status(current: PaymentStatus, event: PaymentEvent) -> PaymentStatus:
    """The state after event, or IllegalTransition when the life cycle forbids the pair."""
    # A final state, or a state that does not accept this event, has no row in TRANSITIONS.
    try:
        return TRANSITIONS[current][event]
    except KeyError:
        raise IllegalTransition(current, event) from None
