"""FR-14 at the service level: applying a claimed biller callback exactly once (US-15, HC6).

The endpoint that logs the callback and claims its dedupe key belongs to integrations/. This is the
payments half: given a callback that won its dedupe key, move the money and the state, and say what
happened so the endpoint can write that back to the log. A payment that is already final must not be
charged twice, however many callbacks arrive.
"""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.catalog.models import BillerService
from paylink.integrations.models import BillerCallbackLog
from paylink.payments import service as payments
from paylink.payments.models import Payment
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM


def in_flight(db: Session, payment: Payment) -> Payment:
    """The payment as it looks after a successful biller call: hold taken, sent, reference known."""
    accounts.hold(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )
    payments.transition(db, payment, PaymentEvent.FUNDS_HELD)
    payments.transition(db, payment, PaymentEvent.SENT_TO_BILLER)

    payment.biller_reference = "BILL-1"
    db.flush()

    return payment


def callback(
    db: Session,
    payment: Payment | None,
    *,
    biller_id=None,
    status: str = "SUCCESS",
    event: str = "evt-1",
    reference: str = "BILL-1",
    payload: dict | None = None,
) -> BillerCallbackLog:
    """A callback as integrations logs it: claimed APPLIED for this dedupe key before applying."""
    if payment is not None:
        service = db.get(BillerService, payment.biller_service_id)
        biller_id = service.biller_id

    log = BillerCallbackLog(
        biller_id=biller_id,
        payment_id=payment.id if payment is not None else None,
        biller_reference=reference,
        external_event_id=event,
        callback_status=status,
        dedupe_key=f"topupnet:{event}",
        payload=payload or {"eventId": event},
        processing_result="APPLIED",
        received_at=datetime.now(UTC),
    )

    db.add(log)
    db.flush()

    return log


def held(db: Session, payment: Payment) -> tuple[Decimal, Decimal]:
    balance = accounts.balance(db, payment.wallet_id)

    return balance.available, balance.held


def test_a_success_callback_completes_and_charges_the_hold(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available
    service = db.get(BillerService, payment.biller_service_id)

    outcome = payments.apply_callback(db, callback(db, payment))

    assert outcome.note == "APPLIED"
    assert outcome.payment is payment
    assert payment.status == "COMPLETED"
    assert held(db, payment) == (Decimal("147.50"), Decimal("0.00"))

    biller_wallet = accounts.biller_wallet(db, service.biller_id)

    assert accounts.balance(db, biller_wallet.id).available == Decimal("350.00")
    assert accounts.balance(
        db, accounts.system_wallet(db, "FEE_INCOME").id
    ).available == fee_before + Decimal("2.50")


def test_a_failure_callback_refunds_and_posts_no_fee(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))
    fee_before = accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available

    outcome = payments.apply_callback(
        db,
        callback(
            db,
            payment,
            status="FAILED",
            payload={"eventId": "evt-2", "reason": "The meter is disconnected."},
        ),
    )

    assert outcome.note == "APPLIED"
    assert payment.status == "REFUNDED"
    assert payment.failure_reason == "The meter is disconnected."
    assert held(db, payment) == (Decimal("500.00"), Decimal("0.00"))
    assert accounts.balance(db, accounts.system_wallet(db, "FEE_INCOME").id).available == fee_before


def test_a_late_success_completes_an_unknown_payment(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))

    payments.transition(db, payment, PaymentEvent.TIMED_OUT)

    outcome = payments.apply_callback(db, callback(db, payment, event="evt-3"))

    assert outcome.note == "APPLIED"
    assert payment.status == "COMPLETED"
    assert held(db, payment) == (Decimal("147.50"), Decimal("0.00"))


def test_an_unknown_reference_is_not_applied(db: Session, make_payment, make_biller, sara) -> None:
    payment = make_payment(sara)
    other = make_biller("OtherCo")

    outcome = payments.apply_callback(
        db, callback(db, None, biller_id=other.id, reference="BILL-NOT-OURS", event="evt-4")
    )

    assert outcome.payment is None
    assert outcome.note == "IGNORED_UNKNOWN_REFERENCE"
    assert payment.status == "INITIATED"


def test_a_callback_for_a_completed_payment_changes_nothing(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))

    first = payments.apply_callback(db, callback(db, payment, event="evt-5"))
    assert first.note == "APPLIED"

    service = db.get(BillerService, payment.biller_service_id)
    biller_before = accounts.balance(db, accounts.biller_wallet(db, service.biller_id).id).available

    second = payments.apply_callback(db, callback(db, payment, event="evt-6"))

    assert second.note == "IGNORED_FINAL"
    assert payment.status == "COMPLETED"
    assert held(db, payment) == (Decimal("147.50"), Decimal("0.00"))
    assert (
        accounts.balance(db, accounts.biller_wallet(db, service.biller_id).id).available
        == biller_before
    )


def test_a_callback_for_a_refunded_payment_changes_nothing(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))

    payments.apply_callback(db, callback(db, payment, status="FAILED", event="evt-7"))
    assert payment.status == "REFUNDED"

    outcome = payments.apply_callback(db, callback(db, payment, event="evt-8"))

    assert outcome.note == "IGNORED_FINAL"
    assert held(db, payment) == (Decimal("500.00"), Decimal("0.00"))


def test_a_callback_status_we_do_not_know_is_ignored(
    db: Session,
    sara,
    fund,
    make_payment,
) -> None:
    fund(sara, "500.00")
    payment = in_flight(db, make_payment(sara))

    outcome = payments.apply_callback(db, callback(db, payment, status="PENDING", event="evt-9"))

    assert outcome.note == "IGNORED_CALLBACK"
    assert payment.status == "SENT_TO_BILLER"
    assert held(db, payment) == (Decimal("147.50"), Decimal("352.50"))
