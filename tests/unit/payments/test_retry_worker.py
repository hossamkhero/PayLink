"""Unit test for the FR-13 background UNKNOWN-payment retry worker."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.integrations.base import BillerAccepted
from paylink.payments import service as payments
from paylink.payments import worker as retry_worker
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM


def test_payment_retry_worker_retries_due_unknown_payment(
    db: Session, sara, fund, make_payment, monkeypatch: Any
) -> None:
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
    payments.transition(db, payment, PaymentEvent.SENT_TO_BILLER)
    payments.transition(db, payment, PaymentEvent.TIMED_OUT)
    payment.next_retry_at = datetime.now(UTC) - timedelta(seconds=5)
    db.flush()

    monkeypatch.setattr(
        "paylink.integrations.service.check_status",
        lambda *_a, **_kw: BillerAccepted(biller_reference="EC-RECOVERED-1"),
    )

    class _ReuseSession:
        @contextmanager
        def begin(self) -> Any:
            with db.begin_nested():
                yield db

    count = retry_worker.process_once(_ReuseSession())
    db.refresh(payment)

    assert count == 1
    assert payment.status == "COMPLETED"
    assert payment.biller_reference == "EC-RECOVERED-1"
