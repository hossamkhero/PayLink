"""Use cases. This is the module's public interface: other modules call only this file."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.catalog import service as catalog
from paylink.catalog.models import Biller, BillerService
from paylink.fees import service as fees
from paylink.fraud import service as fraud
from paylink.integrations import service as integrations
from paylink.integrations.base import (
    BillerAccepted,
    BillerError,
    BillerPending,
    BillerRefused,
    BillerResult,
    BillerTimedOut,
    PayRequest,
)
from paylink.integrations.models import BillerCallbackLog, BillerCallLog
from paylink.notifications.models import Notification
from paylink.payments import states
from paylink.payments.models import IdempotencyRecord, Inquiry, Payment, PaymentStateHistory
from paylink.shared import events
from paylink.shared.audit import SYSTEM, Actor
from paylink.shared.config import get_settings
from paylink.shared.errors import (
    BadGateway,
    Conflict,
    GatewayTimeout,
    NotFound,
    Unprocessable,
)
from paylink.shared.money import ZERO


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


BillerInquiry = Callable[[Biller, dict[str, str]], BillerResult]


def create_inquiry(
    db: Session,
    account_holder_id: UUID,
    biller_service_id: UUID,
    input_fields: dict[str, str],
    *,
    ask: BillerInquiry | None = None,
) -> Inquiry:
    """Ask the biller what is owed, price it, and store the preview (US-09, FR-8).

    The quote is frozen on the inquiry: the payment copies the amount, the fee and the rule, so a
    rule change after the customer saw the total does not change what they pay.
    """
    service = catalog.get_payable_service(db, biller_service_id)
    missing = [field for field in service.required_fields if not input_fields.get(field)]

    if missing:
        raise Unprocessable(
            "This bill needs more details.",
            code="REQUIRED_FIELD_MISSING",
            details={"fields": missing},
        )

    biller = catalog.get_biller(db, service.biller_id)
    call_log_id: UUID | None = None

    if ask is None:
        result, call_log_id = integrations.inquire_with_log(db, biller, input_fields)
    else:
        result = ask(biller, input_fields)

    amount_due = amount_owed(result)
    quote = fees.quote(db, service, amount_due)

    inquiry = Inquiry(
        account_holder_id=account_holder_id,
        biller_service_id=service.id,
        input_fields=input_fields,
        amount_due=amount_due,
        service_fee=quote.service_fee,
        total=quote.total,
        fee_rule_id=quote.fee_rule_id,
        fee_snapshot=quote.snapshot,
        expires_at=datetime.now(UTC) + timedelta(minutes=get_settings().inquiry_ttl_minutes),
    )

    db.add(inquiry)
    db.flush()

    if call_log_id is not None:
        integrations.attach_inquiry(db, call_log_id, inquiry.id)

    return inquiry


def amount_owed(result: BillerResult) -> Decimal:
    """The amount the biller says is due, or the reason there is no inquiry to store."""
    match result:
        case BillerAccepted(amount_due=amount) if amount is not None:
            return amount
        case BillerRefused(reason=reason):
            raise Unprocessable(reason, code="BILLER_REFUSED")
        case BillerTimedOut():
            raise GatewayTimeout(
                "The biller did not answer. Try again in a moment.", code="BILLER_TIMEOUT"
            )
        case BillerError():
            raise BadGateway("The biller is not answering right now.", code="BILLER_UNAVAILABLE")
        case _:
            raise BadGateway("The biller gave no usable answer.", code="BILLER_UNAVAILABLE")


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


def pay(
    db: Session,
    inquiry: Inquiry,
    idempotency_key: str,
    actor: Actor,
    *,
    initiated_by_agent_id: UUID | None = None,
) -> Payment:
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
            initiated_by_agent_id=initiated_by_agent_id,
            agent_type="AGENT" if initiated_by_agent_id is not None else None,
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


# Biller callbacks (FR-14, US-15). The endpoint that logs a callback and claims its dedupe key is
# integrations/; what is left for payments is the money and the state, once per callback.

CALLBACK_APPLIED = "APPLIED"
CALLBACK_UNKNOWN_REFERENCE = "IGNORED_UNKNOWN_REFERENCE"
CALLBACK_ALREADY_FINAL = "IGNORED_FINAL"
CALLBACK_IGNORED = "IGNORED_CALLBACK"

EVENTS_BY_CALLBACK_STATUS = {
    "SUCCESS": states.PaymentEvent.CONFIRMED,
    "FAILED": states.PaymentEvent.REFUSED,
}


@dataclass(frozen=True)
class CallbackOutcome:
    """What applying a callback did, so integrations can write it back to the log."""

    payment: Payment | None
    note: str


def apply_callback(db: Session, callback: BillerCallbackLog) -> CallbackOutcome:
    """Apply one biller callback to its payment (US-15 AC1-AC3).

    A callback the caller has already claimed as `APPLIED` for its dedupe key reaches here once.
    The payment may be final already (a second event id for the same bill): then nothing moves, so
    no second charge and no second fee (AC2).
    """
    payment = payment_for_callback(db, callback)

    if payment is None:
        return CallbackOutcome(None, CALLBACK_UNKNOWN_REFERENCE)

    status = states.PaymentStatus(payment.status)

    if status in states.FINAL_STATUSES:
        return CallbackOutcome(payment, CALLBACK_ALREADY_FINAL)

    event = EVENTS_BY_CALLBACK_STATUS.get(callback.callback_status.upper())

    if event is None or event not in states.TRANSITIONS[status]:
        return CallbackOutcome(payment, CALLBACK_IGNORED)

    if event is states.PaymentEvent.CONFIRMED:
        complete(db, payment)
    else:
        refund(db, payment, callback.payload.get("reason"))

    return CallbackOutcome(payment, CALLBACK_APPLIED)


def payment_for_callback(db: Session, callback: BillerCallbackLog) -> Payment | None:
    """The payment this callback is about, if it is one of ours.

    The callback carries the biller's reference, which is only unique within a biller, so the
    biller must match too.
    """
    if callback.payment_id is not None:
        return db.get(Payment, callback.payment_id)

    return db.scalars(
        select(Payment)
        .join(BillerService, BillerService.id == Payment.biller_service_id)
        .where(
            Payment.biller_reference == callback.biller_reference,
            BillerService.biller_id == callback.biller_id,
        )
    ).one_or_none()


def complete(db: Session, payment: Payment) -> None:
    """The biller said yes: charge the hold, pay the biller and earn the fee (BR-16, US-10)."""
    service = catalog.get_service(db, payment.biller_service_id)
    fee_income = accounts.system_wallet(db, "FEE_INCOME")
    biller = accounts.biller_wallet(db, service.biller_id)

    accounts.capture(
        db,
        payment.wallet_id,
        payment.total,
        [
            accounts.Movement(biller.id, "CHARGE", available_delta=payment.amount),
            accounts.Movement(fee_income.id, "FEE", available_delta=payment.service_fee),
        ],
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )

    commission_rate = None
    commission_amount = None

    if payment.initiated_by_agent_id is not None:
        agent = db.get(AccountHolder, payment.initiated_by_agent_id)

        if agent is not None:
            comm = fees.commission(db, agent, payment.service_fee)
            commission_rate = comm.rate
            commission_amount = comm.amount

            if comm.amount > ZERO:
                agent_wallet = accounts.wallet_of(db, agent.id)
                accounts.post(
                    db,
                    [
                        accounts.Movement(
                            fee_income.id, "COMMISSION", available_delta=-comm.amount
                        ),
                        accounts.Movement(
                            agent_wallet.id, "COMMISSION", available_delta=comm.amount
                        ),
                    ],
                    reason_code="AGENT_COMMISSION",
                    actor=SYSTEM,
                    payment_id=payment.id,
                    correlation_id=payment.correlation_id,
                )

    transition(db, payment, states.PaymentEvent.CONFIRMED)

    # Clear retry schedule and record commission after transition() refreshes the row.
    payment.next_retry_at = None

    if commission_rate is not None:
        payment.commission_rate = commission_rate
        payment.commission_amount = commission_amount

    db.flush()
    events.publish(
        db,
        events.PAYMENT_COMPLETED,
        {"payment_id": str(payment.id), "reference": payment.reference},
    )


def refund(db: Session, payment: Payment, reason: str | None = None) -> None:
    """The biller said no: fail the payment and put the hold back (US-13, BR-16)."""
    transition(db, payment, states.PaymentEvent.REFUSED)

    # After transition(): its refresh would drop a value set before the lock.
    payment.failure_reason = reason
    payment.next_retry_at = None
    db.flush()

    accounts.release(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )

    transition(db, payment, states.PaymentEvent.HOLD_RELEASED)
    events.publish(
        db,
        events.PAYMENT_FAILED,
        {"payment_id": str(payment.id), "reference": payment.reference, "reason": reason},
    )


# Sending the payment to the biller (FR-9, US-10). The adapter call is integrations/'; what is
# payments' here is the state, the money and the reference a callback will match on.

BillerDelivery = Callable[[Session, Biller, PayRequest], BillerResult]

SENDABLE = states.PaymentStatus.FUNDS_HELD


def send_to_biller(
    db: Session,
    biller: Biller,
    request: PayRequest,
    *,
    payment_id: UUID | None = None,
) -> BillerResult:
    """Hand the payment to integrations.service.pay, which logs BillerCallLog."""
    return integrations.pay(db, biller, request, payment_id=payment_id)


def send(
    db: Session,
    payment: Payment,
    *,
    deliver: BillerDelivery = send_to_biller,
) -> Payment:
    """Send a payment whose funds are held, then settle it by what the biller answered (US-10).

    Accepted: the hold is charged and the payment completes. Refused: the hold goes back and the
    payment ends REFUNDED. A timeout or a broken call leaves it UNKNOWN with the hold still
    taken, because the biller may have received the request (BR-9, BR-17); a late callback or
    reconciliation settles it later. A `BillerPending` stays SENT_TO_BILLER until its callback
    arrives.
    """
    status = states.PaymentStatus(payment.status)

    if status is not SENDABLE:
        raise Conflict(
            "This payment is not holding funds, so it cannot be sent.",
            code="PAYMENT_NOT_SENDABLE",
            details={"status": status.value},
        )

    service = catalog.get_service(db, payment.biller_service_id)
    biller = catalog.get_biller(db, service.biller_id)
    request = PayRequest(
        reference=payment.reference,
        amount=payment.amount,
        input_fields=payment.input_fields,
        callback_url=biller.config.get("callback_url"),
    )

    transition(db, payment, states.PaymentEvent.SENT_TO_BILLER)

    # transition() re-reads the row, so the attempt is counted afterwards.
    payment.attempt_count += 1
    db.flush()

    return apply_answer(db, payment, deliver(db, biller, request, payment_id=payment.id))


def apply_answer(db: Session, payment: Payment, result: BillerResult) -> Payment:
    """Move the payment to the state the biller's answer implies."""
    if isinstance(result, BillerAccepted):
        payment.biller_reference = result.biller_reference or payment.biller_reference
        db.flush()
        complete(db, payment)
    elif isinstance(result, BillerRefused):
        refund(db, payment, result.reason)
    elif isinstance(result, BillerPending):
        payment.biller_reference = result.biller_reference or payment.biller_reference
        db.flush()
    else:
        # BillerTimedOut, BillerError, or an answer we do not understand: we do not know whether
        # the biller took the money, so the payment waits in UNKNOWN (BR-9, BR-10).
        transition(db, payment, states.PaymentEvent.TIMED_OUT)

        schedule = get_settings().unknown_retry_minutes
        payment.next_retry_at = (
            datetime.now(UTC) + timedelta(minutes=schedule[0]) if schedule else None
        )
        db.flush()

    return payment


BillerStatusCheck = Callable[..., BillerResult]


def check_biller_status(
    db: Session,
    biller: Biller,
    reference: str,
    *,
    payment_id: UUID | None = None,
) -> BillerResult:
    """Re-query a biller for an UNKNOWN payment through integrations.service."""
    return integrations.check_status(db, biller, reference, payment_id=payment_id)


def retry_unknown(
    db: Session,
    payment: Payment,
    *,
    check: BillerStatusCheck = check_biller_status,
    now: datetime | None = None,
) -> Payment:
    """Re-query one UNKNOWN payment on the +1/+5/+15 minute schedule (FR-13, BR-10, BR-17).

    Never auto-refunds on timeout, pending, or error. Once all retries are spent, next_retry_at is
    cleared and the payment waits for reconciliation.
    """
    if payment.status != states.PaymentStatus.UNKNOWN.value:
        raise Conflict(
            "Only UNKNOWN payments can be retried.",
            code="PAYMENT_NOT_UNKNOWN",
            details={"status": payment.status},
        )

    schedule = get_settings().unknown_retry_minutes
    # attempt_count includes the initial send(), so subtract 1 to count completed retries.
    retries_done = max(payment.attempt_count - 1, 0)

    if retries_done >= len(schedule):
        payment.next_retry_at = None
        db.flush()

        return payment

    service = catalog.get_service(db, payment.biller_service_id)
    biller = catalog.get_biller(db, service.biller_id)
    result = check(db, biller, payment.reference, payment_id=payment.id)

    payment.attempt_count += 1
    db.flush()

    if isinstance(result, BillerAccepted):
        payment.biller_reference = result.biller_reference or payment.biller_reference
        db.flush()
        complete(db, payment)
    elif isinstance(result, BillerRefused):
        refund(db, payment, result.reason)
    else:
        current = now or datetime.now(UTC)
        next_index = retries_done + 1
        payment.next_retry_at = (
            current + timedelta(minutes=schedule[next_index])
            if next_index < len(schedule)
            else None
        )
        db.flush()

    return payment


def retry_due_unknown(
    db: Session,
    *,
    check: BillerStatusCheck = check_biller_status,
    now: datetime | None = None,
) -> list[Payment]:
    """Retry every UNKNOWN payment whose next_retry_at has arrived (BR-10)."""
    current = now or datetime.now(UTC)
    due = db.scalars(
        select(Payment)
        .where(
            Payment.status == states.PaymentStatus.UNKNOWN.value,
            Payment.next_retry_at.is_not(None),
            Payment.next_retry_at <= current,
        )
        .order_by(Payment.next_retry_at, Payment.id)
    ).all()

    return [retry_unknown(db, payment, check=check, now=current) for payment in due]
