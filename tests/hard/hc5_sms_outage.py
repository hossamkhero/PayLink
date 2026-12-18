"""HC5 / US-22 AC3 + US-23 AC1: SMS outage does not block payment completion."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from paylink.accounts import service as accounts
from paylink.integrations.base import BillerAccepted
from paylink.notifications import service as notifications
from paylink.notifications.models import Notification
from paylink.payments import service as payments
from paylink.payments.states import PaymentEvent
from paylink.shared.audit import SYSTEM


def test_sms_provider_down_does_not_prevent_payment_completion(
    db: Session, sara, fund, make_payment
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

    payments.send(db, payment, deliver=lambda *a, **kw: BillerAccepted(biller_reference="EC-OK"))

    assert payment.status == "COMPLETED"

    rows = db.scalars(select(Notification).where(Notification.payment_id == payment.id)).all()
    assert sorted(row.channel for row in rows) == ["PUSH", "SMS"]

    def sms_down(_notification) -> None:
        raise ConnectionError("SMS provider down")

    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    notifications.dispatch_due(db, senders={"SMS": sms_down, "PUSH": lambda _n: None}, now=t0)

    by_channel = {row.channel: row for row in rows}
    for row in rows:
        db.refresh(row)

    # Payment stays COMPLETED; push succeeded; SMS queued for retry until 3 attempts -> UNDELIVERED.
    assert payment.status == "COMPLETED"
    assert by_channel["PUSH"].status == "SENT"
    assert by_channel["SMS"].status == "FAILED"

    notifications.dispatch_due(db, senders={"SMS": sms_down}, now=t0 + timedelta(minutes=2))
    notifications.dispatch_due(db, senders={"SMS": sms_down}, now=t0 + timedelta(minutes=10))
    db.refresh(by_channel["SMS"])

    assert by_channel["SMS"].status == "UNDELIVERED"
    assert by_channel["SMS"].attempts == 3
