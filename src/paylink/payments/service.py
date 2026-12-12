"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.fraud import service as fraud
from paylink.integrations.models import BillerCallbackLog, BillerCallLog
from paylink.notifications.models import Notification
from paylink.payments import states
from paylink.payments.models import IdempotencyRecord, Inquiry, Payment, PaymentStateHistory
from paylink.shared.audit import Actor
from paylink.shared.errors import Conflict, NotFound, Unprocessable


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


@dataclass(frozen=True)
class PaymentTrace:
    """Everything support needs about one payment (US-21, FR-20)."""

    payment: Payment
    state_history: Sequence[PaymentStateHistory]
    biller_calls: Sequence[BillerCallLog]
    biller_callbacks: Sequence[BillerCallbackLog]
    notifications: Sequence[Notification]


def trace(db: Session, reference: str) -> PaymentTrace:
    """The payment, its transitions, and the biller and notification logs around it.

    The logs belong to other modules, so they are read here and never written (STRUCTURE.md).
    """
    payment = by_reference(db, reference)

    # A payment call has payment_id; the inquiry call that produced the bill has only inquiry_id.
    call_filters = [BillerCallLog.payment_id == payment.id]

    if payment.inquiry_id is not None:
        call_filters.append(BillerCallLog.inquiry_id == payment.inquiry_id)

    return PaymentTrace(
        payment=payment,
        state_history=history(db, payment.id),
        biller_calls=db.scalars(
            select(BillerCallLog)
            .where(or_(*call_filters))
            .order_by(BillerCallLog.created_at, BillerCallLog.id)
        ).all(),
        biller_callbacks=db.scalars(
            select(BillerCallbackLog)
            .where(BillerCallbackLog.payment_id == payment.id)
            .order_by(BillerCallbackLog.received_at, BillerCallbackLog.id)
        ).all(),
        notifications=db.scalars(
            select(Notification)
            .where(Notification.payment_id == payment.id)
            .order_by(Notification.created_at, Notification.id)
        ).all(),
    )


def inquiry_for(db: Session, inquiry_id: UUID, account_holder_id: UUID) -> Inquiry:
    """The caller's inquiry. Another customer's inquiry is reported as not found."""
    inquiry = db.scalar(
        select(Inquiry).where(
            Inquiry.id == inquiry_id,
            Inquiry.account_holder_id == account_holder_id,
        )
    )

    if inquiry is None:
        raise NotFound("No inquiry has that id.", code="INQUIRY_NOT_FOUND")

    return inquiry


def pay(db: Session, inquiry: Inquiry, idempotency_key: str, actor: Actor) -> Payment:
    """Confirm an inquiry: one payment and one hold, from FUNDS_HELD (US-10, US-11).

    Everything the payment needs is already on the inquiry, so no amount comes from the client.

    A refusal is a payment too. The row is written before the checks run, the fraud chain and the
    hold decide whether it can move on, and a refused attempt ends REJECTED with its reason. The
    payment and its idempotency key are written together, so a replay gets the same refusal back
    and a retry after a top-up needs a new key (US-19, FR-18).

    An inquiry is paid once. A replay with the same key still gets its payment back; a new key for
    an inquiry that already has an accepted payment is a second request for the same bill and is
    refused. Attempts that ended REJECTED do not occupy the inquiry, so the customer can try again.
    """

    def create() -> Payment:
        if inquiry.expires_at <= datetime.now(UTC):
            raise Unprocessable("This inquiry has expired. Run it again.", code="INQUIRY_EXPIRED")

        # Lock before the payment row exists: the insert takes a KEY SHARE lock on this account
        # (its foreign key) and on the wallet, and upgrading after the insert would deadlock two
        # submissions that both wait on the other's key-share lock.
        fraud.lock_account(db, inquiry.account_holder_id)

        if paid(db, inquiry):
            raise already_paid()

        wallet = accounts.wallet_of(db, inquiry.account_holder_id)
        payment = Payment(
            reference=f"PL-{uuid4().hex[:10].upper()}",
            account_holder_id=inquiry.account_holder_id,
            wallet_id=wallet.id,
            biller_service_id=inquiry.biller_service_id,
            inquiry_id=inquiry.id,
            input_fields=inquiry.input_fields,
            amount=inquiry.amount_due,
            service_fee=inquiry.service_fee,
            total=inquiry.total,
            fee_rule_id=inquiry.fee_rule_id,
            fee_snapshot=inquiry.fee_snapshot,
        )

        db.add(payment)
        db.flush()

        # The row exists before the checks, so the daily and velocity counts include this attempt.
        reason = fraud.check(db, payment)

        if reason is not None:
            return reject(db, payment, reason)

        try:
            accounts.hold(
                db,
                wallet.id,
                payment.total,
                actor=actor,
                payment_id=payment.id,
                correlation_id=payment.correlation_id,
            )
        except accounts.InsufficientFunds:
            return reject(db, payment, "INSUFFICIENT_FUNDS")

        transition(db, payment, states.PaymentEvent.FUNDS_HELD)

        return payment

    try:
        return submit_payment(db, inquiry.account_holder_id, idempotency_key, create)
    except Conflict as error:
        # The account lock made this request wait for the first one. If this is the same key, that
        # first payment is the answer even though the key was not visible when we started.
        record = record_for(db, inquiry.account_holder_id, idempotency_key)

        if error.code == "INQUIRY_ALREADY_PAID" and record is not None:
            return payment_for(db, record)

        raise
    except IntegrityError:
        # Another key paid this inquiry after our check; the partial unique index refused this one.
        if paid(db, inquiry):
            raise already_paid() from None

        raise


def reject(db: Session, payment: Payment, reason: str) -> Payment:
    """End a refused attempt REJECTED, keeping the reason for the customer and support."""
    transition(db, payment, states.PaymentEvent.REJECTED)

    # After transition(): its refresh would drop a value set before the lock.
    payment.rejection_reason = reason
    db.flush()

    return payment


def paid(db: Session, inquiry: Inquiry) -> bool:
    """Whether an accepted payment exists for the inquiry. Refused attempts do not count."""
    return (
        db.scalar(
            select(Payment.id).where(
                Payment.inquiry_id == inquiry.id,
                Payment.status != states.PaymentStatus.REJECTED.value,
            )
        )
        is not None
    )


def already_paid() -> Conflict:
    return Conflict(
        "This inquiry is already paid. Run a new inquiry to pay again.",
        code="INQUIRY_ALREADY_PAID",
    )
