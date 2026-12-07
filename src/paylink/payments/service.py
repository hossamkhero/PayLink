"""Use cases. This is the module's public interface: other modules call only this file."""

from sqlalchemy.orm import Session

from paylink.payments import states
from paylink.payments.models import Payment, PaymentStateHistory


def transition(db: Session, payment: Payment, event: states.PaymentEvent) -> PaymentStateHistory:
    """Apply one legal event and record the transition (US-12 AC3).

    Raises IllegalTransition and changes nothing when the event is not allowed from the payment's
    current state.
    """
    current = states.PaymentStatus(payment.status)
    target = states.next_status(current, event)

    payment.status = target.value

    history = PaymentStateHistory(
        payment_id=payment.id,
        from_state=current.value,
        to_state=target.value,
        event=event.value,
    )

    db.add(history)
    db.flush()

    return history
