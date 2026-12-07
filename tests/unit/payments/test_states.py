"""FR-11 / US-12: payments move only through the life cycle in docs/RULES.md.

The seeded payment_transition_rule table and the code's TRANSITIONS map must agree; the last test
is what keeps the two from drifting apart.
"""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.catalog.models import Biller, BillerService
from paylink.fees.models import FeeRule
from paylink.payments import service as payments
from paylink.payments.models import Payment, PaymentStateHistory, PaymentTransitionRule
from paylink.payments.states import (
    FINAL_STATUSES,
    TRANSITIONS,
    IllegalTransition,
    PaymentEvent,
    PaymentStatus,
)

AMOUNT = Decimal("350.00")
FEE = Decimal("2.50")
TOTAL = Decimal("352.50")


def make_payment(db: Session, sara: AccountHolder, status: str = "INITIATED") -> Payment:
    """A payment with its biller service and fee rule; status is set directly for tests."""
    suffix = uuid4().hex[:8]
    biller = Biller(
        code=f"ELECTROCO-{suffix}",
        name="ElectroCo",
        protocol="REST",
        adapter_key="electroco",
        config={},
    )

    db.add(biller)
    db.flush()

    biller_service = BillerService(
        biller_id=biller.id,
        code="ELECTRICITY",
        name="Electricity",
        category="ELECTRICITY",
        required_fields=["meterNumber"],
    )

    db.add(biller_service)
    db.flush()

    fee_rule = FeeRule(
        biller_service_id=biller_service.id,
        fee_type="FIXED",
        fixed_amount=FEE,
    )

    db.add(fee_rule)
    db.flush()

    wallet = accounts.wallet_of(db, sara.id)
    payment = Payment(
        reference=uuid4().hex,
        account_holder_id=sara.id,
        wallet_id=wallet.id,
        biller_service_id=biller_service.id,
        input_fields={"meterNumber": "123"},
        amount=AMOUNT,
        service_fee=FEE,
        total=TOTAL,
        fee_rule_id=fee_rule.id,
        fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
        status=status,
    )

    db.add(payment)
    db.flush()

    return payment


def test_the_happy_path_reaches_completed(db: Session, sara: AccountHolder) -> None:
    payment = make_payment(db, sara)

    for event in [PaymentEvent.FUNDS_HELD, PaymentEvent.SENT_TO_BILLER, PaymentEvent.CONFIRMED]:
        payments.transition(db, payment, event)

    assert payment.status == PaymentStatus.COMPLETED
    assert db.scalar(select(func.count()).select_from(PaymentStateHistory)) == 3


def test_a_completed_payment_is_final(db: Session, sara: AccountHolder) -> None:
    payment = make_payment(db, sara, status="COMPLETED")

    for event in PaymentEvent:
        with pytest.raises(IllegalTransition):
            payments.transition(db, payment, event)

    assert payment.status == PaymentStatus.COMPLETED
    assert db.scalar(select(func.count()).select_from(PaymentStateHistory)) == 0


def test_unknown_never_refunds_directly_and_failed_does(db: Session, sara: AccountHolder) -> None:
    unknown = make_payment(db, sara, status="UNKNOWN")

    with pytest.raises(IllegalTransition):
        payments.transition(db, unknown, PaymentEvent.HOLD_RELEASED)

    assert unknown.status == PaymentStatus.UNKNOWN

    failed = make_payment(db, sara, status="FAILED")
    payments.transition(db, failed, PaymentEvent.HOLD_RELEASED)

    assert failed.status == PaymentStatus.REFUNDED


def test_biller_retries_resolve_unknown_in_either_direction(
    db: Session, sara: AccountHolder
) -> None:
    confirmed = make_payment(db, sara, status="UNKNOWN")
    payments.transition(db, confirmed, PaymentEvent.CONFIRMED)

    refused = make_payment(db, sara, status="UNKNOWN")
    payments.transition(db, refused, PaymentEvent.REFUSED)

    assert confirmed.status == PaymentStatus.COMPLETED
    assert refused.status == PaymentStatus.FAILED


def test_every_applied_transition_writes_history(db: Session, sara: AccountHolder) -> None:
    payment = make_payment(db, sara)
    payments.transition(db, payment, PaymentEvent.FUNDS_HELD)

    history = db.scalars(select(PaymentStateHistory)).one()

    assert history.payment_id == payment.id
    assert history.from_state == "INITIATED"
    assert history.to_state == "FUNDS_HELD"
    assert history.event == "FUNDS_HELD"
    assert history.created_at is not None


def test_the_code_transitions_are_the_seeded_rules(db: Session) -> None:
    rows = db.execute(select(PaymentTransitionRule.from_state, PaymentTransitionRule.to_state))

    seeded = {(row.from_state, row.to_state) for row in rows}
    in_code = {
        (source.value, target.value)
        for source, events in TRANSITIONS.items()
        for target in events.values()
    }

    assert in_code == seeded


def test_completed_rejected_and_refunded_have_no_transitions(db: Session) -> None:
    assert all(status not in TRANSITIONS for status in FINAL_STATUSES)
