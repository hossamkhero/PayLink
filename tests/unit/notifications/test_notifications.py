"""FR-22 / FR-23: SMS and push queueing, 3 retries then UNDELIVERED, independent channels."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from paylink.notifications import service as notifications


def test_queue_payment_result_creates_sms_and_push_on_completed(
    db: Session, sara, make_payment
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    rows = notifications.queue_payment_result(db, payment, "COMPLETED")

    assert sorted(row.channel for row in rows) == ["PUSH", "SMS"]
    assert all(row.status == "QUEUED" for row in rows)
    assert all(payment.reference in row.message for row in rows)
    assert all("350.00" in row.message for row in rows)


def test_failed_notification_uses_human_readable_reason(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara, status="FAILED")
    rows = notifications.queue_payment_result(
        db, payment, "FAILED", reason="AquaCo refused the payment."
    )

    sms = next(row for row in rows if row.channel == "SMS")

    assert "AquaCo refused the payment." in sms.message


def test_failed_sms_retries_three_times_then_marks_undelivered_and_increments_metric(
    db: Session, sara, make_payment
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    [sms, _push] = sorted(
        notifications.queue_payment_result(db, payment, "COMPLETED"),
        key=lambda r: r.channel,
        reverse=True,
    )
    before_metric = notifications.get_undelivered_count()
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    def broken_sms(_notification) -> None:
        raise RuntimeError("SMS gateway timeout")

    notifications.deliver(db, sms, sender=broken_sms, now=t0)
    assert sms.status == "FAILED"
    assert sms.attempts == 1
    assert sms.next_attempt_at is not None

    notifications.deliver(db, sms, sender=broken_sms, now=t0 + timedelta(minutes=1))
    assert sms.status == "FAILED"
    assert sms.attempts == 2
    assert sms.next_attempt_at is not None

    notifications.deliver(db, sms, sender=broken_sms, now=t0 + timedelta(minutes=6))
    assert sms.status == "UNDELIVERED"
    assert sms.attempts == 3
    assert sms.next_attempt_at is None
    assert "SMS gateway timeout" in (sms.last_error or "")
    assert notifications.get_undelivered_count() == before_metric + 1


def test_channels_retry_independently(db: Session, sara, make_payment) -> None:
    payment = make_payment(sara, status="COMPLETED")
    rows = notifications.queue_payment_result(db, payment, "COMPLETED")
    by_channel = {row.channel: row for row in rows}
    t0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    def fail_push(_notification) -> None:
        raise RuntimeError("Push down")

    notifications.dispatch_due(db, senders={"PUSH": fail_push, "SMS": lambda _n: None}, now=t0)

    db.refresh(by_channel["SMS"])
    db.refresh(by_channel["PUSH"])

    assert by_channel["SMS"].status == "SENT"
    assert by_channel["PUSH"].status == "FAILED"
    assert by_channel["PUSH"].attempts == 1

    # On retry, push succeeds while SMS is untouched (still 1 attempt).
    t1 = t0 + timedelta(minutes=10)
    notifications.dispatch_due(db, senders={"PUSH": lambda _n: None}, now=t1)

    db.refresh(by_channel["SMS"])
    db.refresh(by_channel["PUSH"])

    assert by_channel["SMS"].attempts == 1
    assert by_channel["PUSH"].status == "SENT"
    assert by_channel["PUSH"].attempts == 2


def test_customer_can_list_own_notifications(
    sara_client: TestClient, db: Session, sara, make_payment
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    notifications.queue_payment_result(db, payment, "COMPLETED")

    response = sara_client.get("/notifications")

    assert response.status_code == 200, response.text
    assert len(response.json()) == 2
