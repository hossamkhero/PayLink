"""FR-13 / BR-10: UNKNOWN payments retry at +1, +5 and +15 minutes, never auto-refunding."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.accounts.models import AccountHolder
from paylink.integrations.base import (
    BillerAccepted,
    BillerPending,
    BillerRefused,
    BillerTimedOut,
)
from paylink.payments import service as payments
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM
from paylink.shared.auth import hash_password
from paylink.shared.errors import Conflict


def _held_unknown(db: Session, sara, fund, make_payment):
    fund(sara, "500.00")
    payment = make_payment(sara)
    accounts.hold(
        db,
        payment.wallet_id,
        payment.total,
        actor=SYSTEM,
        payment_id=payment.id,
        correlation_id=payment.correlation_id,
    )
    payments.transition(db, payment, PaymentEvent.FUNDS_HELD)
    payments.send(db, payment, deliver=lambda *a, **kw: BillerTimedOut(raw_code="TIMEOUT"))

    return payment


def test_unknown_retry_follows_1_5_15_schedule_and_never_auto_refunds(
    db: Session, sara, fund, make_payment
) -> None:
    payment = _held_unknown(db, sara, fund, make_payment)
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    assert payment.status == "UNKNOWN"
    assert payment.attempt_count == 1
    assert payment.next_retry_at is not None

    # Retry 1 (+1 min done -> next at +5 min)
    payments.retry_unknown(db, payment, check=lambda *a, **kw: BillerPending(), now=t0)
    assert payment.status == "UNKNOWN"
    assert payment.attempt_count == 2
    assert payment.next_retry_at == t0 + timedelta(minutes=5)

    # Retry 2 (+5 min done -> next at +15 min)
    t1 = t0 + timedelta(minutes=5)
    payments.retry_unknown(db, payment, check=lambda *a, **kw: BillerTimedOut(), now=t1)
    assert payment.status == "UNKNOWN"
    assert payment.attempt_count == 3
    assert payment.next_retry_at == t1 + timedelta(minutes=15)

    # Retry 3 (+15 min done -> stops, waits for reconciliation, hold stays)
    t2 = t1 + timedelta(minutes=15)
    payments.retry_unknown(db, payment, check=lambda *a, **kw: BillerPending(), now=t2)
    assert payment.status == "UNKNOWN"
    assert payment.attempt_count == 4
    assert payment.next_retry_at is None

    bal = accounts.balance(db, payment.wallet_id)
    assert (bal.available, bal.held) == (Decimal("147.50"), Decimal("352.50"))

    # A 4th call does not call the biller again.
    called = []
    payments.retry_unknown(db, payment, check=lambda *a, **kw: called.append(1) or BillerPending())
    assert called == []


def test_unknown_retry_completes_on_accepted(db: Session, sara, fund, make_payment) -> None:
    payment = _held_unknown(db, sara, fund, make_payment)

    payments.retry_unknown(
        db,
        payment,
        check=lambda *a, **kw: BillerAccepted(biller_reference="EC-LATE"),
    )

    assert payment.status == "COMPLETED"
    assert payment.biller_reference == "EC-LATE"
    assert payment.next_retry_at is None


def test_unknown_retry_refunds_on_refused(db: Session, sara, fund, make_payment) -> None:
    payment = _held_unknown(db, sara, fund, make_payment)

    payments.retry_unknown(
        db,
        payment,
        check=lambda *a, **kw: BillerRefused(reason="Not found at biller."),
    )

    assert payment.status == "REFUNDED"
    assert payment.failure_reason == "Not found at biller."
    assert payment.next_retry_at is None

    bal = accounts.balance(db, payment.wallet_id)
    assert (bal.available, bal.held) == (Decimal("500.00"), Decimal("0.00"))


def test_retry_rejects_non_unknown_payment(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara, status="COMPLETED")

    with pytest.raises(Conflict):
        payments.retry_unknown(db, payment)


def test_retry_due_unknown_processes_only_due_rows(db: Session, sara, fund, make_payment) -> None:
    payment = _held_unknown(db, sara, fund, make_payment)
    now = datetime.now(UTC)

    payment.next_retry_at = now + timedelta(minutes=10)
    db.flush()
    assert payments.retry_due_unknown(db, now=now) == []

    payment.next_retry_at = now - timedelta(seconds=1)
    db.flush()
    retried = payments.retry_due_unknown(
        db,
        now=now,
        check=lambda *a, **kw: BillerAccepted(biller_reference="EC-DUE"),
    )

    assert [row.id for row in retried] == [payment.id]
    assert payment.status == "COMPLETED"


def test_agent_commission_is_credited_on_completion(db: Session, sara, fund, make_payment) -> None:
    agent = AccountHolder(
        type="AGENT",
        name="Agent Ali",
        phone=f"019{uuid4().hex[:8]}",
        password_hash=hash_password("x"),
        verification_level=None,
    )
    db.add(agent)
    db.flush()
    agent_wallet = accounts.open_wallet(db, "AGENT", holder=agent)

    fund(sara, "500.00")
    payment = make_payment(sara)
    payment.initiated_by_agent_id = agent.id
    payment.agent_type = "AGENT"
    db.flush()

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

    payments.complete(db, payment)

    # 40% of 2.50 fee = 1.00 EGP commission (BR-7).
    assert payment.commission_rate == Decimal("0.40")
    assert payment.commission_amount == Decimal("1.00")
    assert accounts.balance(db, agent_wallet.id).available == Decimal("1.00")
