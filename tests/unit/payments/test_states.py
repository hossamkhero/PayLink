"""FR-11 / US-12: payments move only through the life cycle in docs/RULES.md.

The seeded payment_transition_rule table and the code's TRANSITIONS map must agree; the last test
is what keeps the two from drifting apart.
"""

import threading
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, func, select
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
from paylink.shared.auth import hash_password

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


def test_the_history_has_its_own_order(db: Session, sara: AccountHolder, make_payment) -> None:
    payment = make_payment(sara)

    for event in [PaymentEvent.FUNDS_HELD, PaymentEvent.SENT_TO_BILLER, PaymentEvent.CONFIRMED]:
        payments.transition(db, payment, event)

    rows = payments.history(db, payment.id)

    # now() is the transaction clock, so every row written here shares a timestamp: the order has
    # to come from the sequence, not from created_at.
    assert len({row.created_at for row in rows}) == 1
    assert [row.sequence for row in rows] == [1, 2, 3]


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


def committed_payment(engine: Engine) -> UUID:
    """A SENT_TO_BILLER payment in its own committed transaction, so two sessions can race on it."""
    with Session(engine) as session, session.begin():
        suffix = uuid4().hex[:8]
        holder = AccountHolder(
            type="CUSTOMER",
            name="Racer",
            phone=f"011{uuid4().int % 10**8:08d}",
            password_hash=hash_password("x"),
            verification_level="BASIC",
        )

        session.add(holder)
        session.flush()
        wallet = accounts.open_wallet(session, "CUSTOMER", holder=holder)

        biller = Biller(
            code=f"ELECTROCO-{suffix}",
            name="ElectroCo",
            protocol="REST",
            adapter_key="electroco",
            config={},
        )

        session.add(biller)
        session.flush()

        biller_service = BillerService(
            biller_id=biller.id,
            code="ELECTRICITY",
            name="Electricity",
            category="ELECTRICITY",
            required_fields=["meterNumber"],
        )

        session.add(biller_service)
        session.flush()

        fee_rule = FeeRule(biller_service_id=biller_service.id, fee_type="FIXED", fixed_amount=FEE)

        session.add(fee_rule)
        session.flush()

        payment = Payment(
            reference=uuid4().hex,
            account_holder_id=holder.id,
            wallet_id=wallet.id,
            biller_service_id=biller_service.id,
            input_fields={"meterNumber": "123"},
            amount=AMOUNT,
            service_fee=FEE,
            total=TOTAL,
            fee_rule_id=fee_rule.id,
            fee_snapshot={"fee_type": "FIXED", "fixed_amount": str(FEE)},
            status="SENT_TO_BILLER",
        )

        session.add(payment)
        session.flush()

        return payment.id


def histories_for(engine: Engine, payment_id: UUID) -> int:
    with Session(engine) as session:
        return session.scalar(
            select(func.count())
            .select_from(PaymentStateHistory)
            .where(PaymentStateHistory.payment_id == payment_id)
        )


def test_a_stale_read_cannot_apply_a_second_transition(engine: Engine) -> None:
    """Two events from SENT_TO_BILLER: the second one must see the first one's result (HC: race)."""
    payment_id = committed_payment(engine)

    with Session(engine) as stale, stale.begin():
        payment = stale.scalars(select(Payment).where(Payment.id == payment_id)).one()

        with Session(engine) as winner, winner.begin():
            payments.transition(winner, winner.get(Payment, payment_id), PaymentEvent.CONFIRMED)

        # `payment` still holds the pre-CONFIRMED state in memory; transition() must re-read it.
        with pytest.raises(IllegalTransition):
            payments.transition(stale, payment, PaymentEvent.TIMED_OUT)

    with Session(engine) as check:
        assert check.get(Payment, payment_id).status == "COMPLETED"

    assert histories_for(engine, payment_id) == 1


def test_two_transitions_at_once_apply_exactly_once(engine: Engine) -> None:
    payment_id = committed_payment(engine)
    start = threading.Barrier(2)
    outcomes: list[str] = []

    def confirm() -> None:
        with Session(engine) as session, session.begin():
            payment = session.get(Payment, payment_id)
            start.wait(timeout=10)

            try:
                payments.transition(session, payment, PaymentEvent.CONFIRMED)
                outcomes.append("applied")
            except IllegalTransition:
                outcomes.append("rejected")

    threads = [threading.Thread(target=confirm) for _ in range(2)]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert sorted(outcomes) == ["applied", "rejected"]
    assert histories_for(engine, payment_id) == 1

    with Session(engine) as check:
        assert check.get(Payment, payment_id).status == "COMPLETED"
