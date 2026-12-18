"""Notifications: queue SMS and push on payment outcomes, retry independently (FR-22, FR-23)."""

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from paylink.notifications.models import Notification
from paylink.payments.models import Payment
from paylink.shared import events
from paylink.shared.config import get_settings

logger = logging.getLogger(__name__)

CHANNELS = ("SMS", "PUSH")
RETRY_BACKOFF_MINUTES = (1, 5, 15)
TERMINAL_STATUSES = {"SENT", "UNDELIVERED"}

Sender = Callable[[Notification], None]

_undelivered_count = 0


def get_undelivered_count() -> int:
    """In-process alert counter incremented whenever a notification exhausts retries."""
    return _undelivered_count


def default_sender(notification: Notification) -> None:
    """Simulated provider: logs the message and succeeds without external I/O."""
    logger.info(
        "notification_sent channel=%s payment_id=%s id=%s",
        notification.channel,
        notification.payment_id,
        notification.id,
    )


def format_message(payment: Payment, status: str, reason: str | None = None) -> str:
    """Customer-safe SMS/push message body (never exposes raw biller error codes)."""
    if status == "COMPLETED":
        return (
            f"Your payment {payment.reference} of {payment.amount:.2f} EGP "
            f"(fee {payment.service_fee:.2f} EGP) succeeded."
        )

    detail = reason or "The biller declined the payment."

    return (
        f"Your payment {payment.reference} of {payment.amount:.2f} EGP failed: "
        f"{detail} Any held amount has been released."
    )


def queue_payment_result(
    db: Session,
    payment: Payment,
    status: str,
    *,
    reason: str | None = None,
) -> list[Notification]:
    """Queue one SMS and one push notification for a completed or failed payment (US-22).

    Idempotent per (payment_id, channel) so at-least-once broker retries never duplicate messages.
    """
    existing = db.scalars(select(Notification).where(Notification.payment_id == payment.id)).all()
    existing_by_channel = {row.channel: row for row in existing}
    message = format_message(payment, status, reason=reason)
    rows: list[Notification] = []
    created: list[Notification] = []

    for channel in CHANNELS:
        if channel in existing_by_channel:
            rows.append(existing_by_channel[channel])
        else:
            row = Notification(
                payment_id=payment.id,
                account_holder_id=payment.account_holder_id,
                channel=channel,
                message=message,
                status="QUEUED",
                attempts=0,
            )
            created.append(row)
            rows.append(row)

    if created:
        db.add_all(created)
        db.flush()

    return rows


def deliver(
    db: Session,
    notification: Notification,
    *,
    sender: Sender | None = None,
    now: datetime | None = None,
) -> Notification:
    """Attempt delivery of one notification; retry up to notification_max_retries (BR-11)."""
    global _undelivered_count

    if notification.status in TERMINAL_STATUSES:
        return notification

    current = now or datetime.now(UTC)
    max_retries = get_settings().notification_max_retries
    send = sender or default_sender
    notification.attempts += 1

    try:
        send(notification)
    except Exception as error:
        notification.last_error = str(error)

        if notification.attempts >= max_retries:
            notification.status = "UNDELIVERED"
            notification.next_attempt_at = None
            _undelivered_count += 1
            logger.warning(
                "notification_undelivered channel=%s payment_id=%s id=%s attempts=%s error=%s",
                notification.channel,
                notification.payment_id,
                notification.id,
                notification.attempts,
                error,
            )
        else:
            backoff_index = min(notification.attempts - 1, len(RETRY_BACKOFF_MINUTES) - 1)
            notification.status = "FAILED"
            notification.next_attempt_at = current + timedelta(
                minutes=RETRY_BACKOFF_MINUTES[backoff_index]
            )
    else:
        notification.status = "SENT"
        notification.sent_at = current
        notification.last_error = None
        notification.next_attempt_at = None

    db.flush()

    return notification


def dispatch_due(
    db: Session,
    *,
    senders: dict[str, Sender] | None = None,
    now: datetime | None = None,
) -> list[Notification]:
    """Deliver all queued notifications and any failed ones whose retry window is due."""
    current = now or datetime.now(UTC)
    due_filter = or_(
        Notification.status == "QUEUED",
        and_(
            Notification.status == "FAILED",
            Notification.next_attempt_at.is_not(None),
            Notification.next_attempt_at <= current,
        ),
    )
    rows = db.scalars(
        select(Notification).where(due_filter).order_by(Notification.created_at, Notification.id)
    ).all()
    provider_map = senders or {}

    return [deliver(db, row, sender=provider_map.get(row.channel), now=current) for row in rows]


def list_for_holder(db: Session, account_holder_id: UUID) -> Sequence[Notification]:
    """Notifications for one account holder, newest first."""
    return db.scalars(
        select(Notification)
        .where(Notification.account_holder_id == account_holder_id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
    ).all()


def handle_payment_event(db: Session, event: events.DomainEvent) -> None:
    """Queue SMS and push rows in response to a payment.completed or payment.failed event."""
    if event.event_type not in {events.PAYMENT_COMPLETED, events.PAYMENT_FAILED}:
        return

    payment_id = UUID(str(event.payload["payment_id"]))
    payment = db.get(Payment, payment_id)

    if payment is None:
        logger.warning("notification_event_missing_payment payment_id=%s", payment_id)

        return

    status = "COMPLETED" if event.event_type == events.PAYMENT_COMPLETED else "FAILED"
    reason = event.payload.get("reason")
    queue_payment_result(db, payment, status, reason=reason)


def register_handlers() -> None:
    """Subscribe this module to payment outcome events."""
    events.subscribe(events.PAYMENT_COMPLETED, handle_payment_event)
    events.subscribe(events.PAYMENT_FAILED, handle_payment_event)


register_handlers()
