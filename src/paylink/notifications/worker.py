"""Standalone notification worker consuming payment events from Redis Streams."""

from __future__ import annotations

import logging
import os
import signal
import time

from sqlalchemy.orm import Session, sessionmaker

from paylink.notifications import service
from paylink.shared import events
from paylink.shared.config import get_settings
from paylink.shared.db import get_sessionmaker

logger = logging.getLogger(__name__)

CONSUMER_GROUP = "notifications"
HANDLED_EVENTS = {events.PAYMENT_COMPLETED, events.PAYMENT_FAILED}


def process_once(
    bus: events.RedisEventBus,
    session_factory: sessionmaker[Session],
    *,
    consumer: str,
    group: str = CONSUMER_GROUP,
    block_ms: int = 1000,
) -> int:
    """Consume one batch of events, queue notifications, and dispatch due deliveries."""
    messages = bus.read_group(group, consumer, count=20, block_ms=block_ms)
    processed = 0

    for message_id, domain_event in messages:
        if domain_event.event_type not in HANDLED_EVENTS:
            bus.ack(group, message_id)
            continue

        try:
            with session_factory.begin() as db:
                service.handle_payment_event(db, domain_event)
        except Exception:
            logger.exception(
                "notification_worker_event_failed message_id=%s event_type=%s",
                message_id,
                domain_event.event_type,
            )
            continue

        bus.ack(group, message_id)
        processed += 1

    with session_factory.begin() as db:
        service.dispatch_due(db)

    return processed


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()

    if not settings.redis_url:
        raise RuntimeError("PAYLINK_REDIS_URL must be set to run the notification worker.")

    bus = events.RedisEventBus.from_url(settings.redis_url, stream=settings.event_stream)
    bus.ensure_group(CONSUMER_GROUP)
    session_factory = get_sessionmaker()
    consumer = os.environ.get("HOSTNAME", "notifications-1")
    block_ms = max(100, int(settings.worker_poll_seconds * 1000))
    running = True

    def _stop(_signum: int, _frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    logger.info("notification_worker_started stream=%s consumer=%s", bus.stream, consumer)

    while running:
        try:
            process_once(bus, session_factory, consumer=consumer, block_ms=block_ms)
        except Exception:
            logger.exception("notification_worker_loop_error")
            time.sleep(settings.worker_poll_seconds)

    logger.info("notification_worker_stopped consumer=%s", consumer)


if __name__ == "__main__":
    main()
