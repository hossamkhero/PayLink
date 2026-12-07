"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.payments import states
from paylink.payments.models import Payment, PaymentStateHistory
from paylink.shared.errors import NotFound


def transition(db: Session, payment: Payment, event: states.PaymentEvent) -> PaymentStateHistory:
    """Apply one legal event and record the transition (US-12 AC3).

    The row is re-read under `SELECT ... FOR UPDATE`, so two events that arrive together apply in
    order: the second one waits, sees the first one's state and is rejected as illegal instead of
    overwriting it. Raises IllegalTransition and changes nothing when the event is not allowed.
    """
    db.refresh(payment, with_for_update=True)

    current = states.PaymentStatus(payment.status)
    target = states.next_status(current, event)

    payment.status = target.value

    # The payment row is locked above, so no other event can read the same maximum.
    sequence = (
        db.scalar(
            select(func.coalesce(func.max(PaymentStateHistory.sequence), 0)).where(
                PaymentStateHistory.payment_id == payment.id
            )
        )
        + 1
    )

    history = PaymentStateHistory(
        payment_id=payment.id,
        from_state=current.value,
        to_state=target.value,
        event=event.value,
        sequence=sequence,
    )

    db.add(history)
    db.flush()

    return history


def by_reference(db: Session, reference: str) -> Payment:
    """The payment with this public reference (US-21)."""
    payment = db.scalar(select(Payment).where(Payment.reference == reference))

    if payment is None:
        raise NotFound("No payment has that reference.", code="PAYMENT_NOT_FOUND")

    return payment


def history(db: Session, payment_id: UUID) -> Sequence[PaymentStateHistory]:
    """Every applied transition, in the order it was applied."""
    return db.scalars(
        select(PaymentStateHistory)
        .where(PaymentStateHistory.payment_id == payment_id)
        .order_by(PaymentStateHistory.sequence)
    ).all()
