"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Callable, Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.payments import states
from paylink.payments.models import IdempotencyRecord, Payment, PaymentStateHistory
from paylink.shared.errors import NotFound


def submit_payment(
    db: Session,
    account_holder_id: UUID,
    idempotency_key: str,
    create_payment: Callable[[], Payment],
) -> Payment:
    """The payment first submitted with this key, or a new one from create_payment (BR-18).

    The payment and its key are written in one savepoint, so a duplicate that races the first
    request either finds the committed key or loses the unique-key race and returns the winner's
    payment (US-11 AC1-AC3, HC1).
    """
    record = record_for(db, account_holder_id, idempotency_key)

    if record is not None:
        return payment_for(db, record)

    try:
        with db.begin_nested():
            payment = create_payment()

            db.add(payment)
            db.flush()
            db.add(
                IdempotencyRecord(
                    account_holder_id=account_holder_id,
                    idempotency_key=idempotency_key,
                    payment_id=payment.id,
                )
            )
            db.flush()
    except IntegrityError:
        # A concurrent request claimed the key after our first read; its payment is the answer.
        record = record_for(db, account_holder_id, idempotency_key)

        if record is None:
            raise

        return payment_for(db, record)

    return payment


def record_for(
    db: Session, account_holder_id: UUID, idempotency_key: str
) -> IdempotencyRecord | None:
    return db.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.account_holder_id == account_holder_id,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    )


def payment_for(db: Session, record: IdempotencyRecord) -> Payment:
    payment = db.get(Payment, record.payment_id)

    if payment is None:
        raise NotFound("The payment for this idempotency key is gone.", code="PAYMENT_NOT_FOUND")

    return payment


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
