"""Background worker that automatically re-queries due UNKNOWN payments (FR-13, BR-10)."""

from __future__ import annotations

import logging
import signal
import time

from sqlalchemy.orm import Session, sessionmaker

from paylink.payments import service
from paylink.shared.config import get_settings
from paylink.shared.db import get_sessionmaker

logger = logging.getLogger(__name__)


def process_once(session_factory: sessionmaker[Session]) -> int:
    """Retry every UNKNOWN payment whose scheduled retry time (+1/+5/+15 min) has arrived."""
    with session_factory.begin() as db:
        retried = service.retry_due_unknown(db)

        return len(retried)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    session_factory = get_sessionmaker()
    interval = max(1.0, settings.retry_poll_seconds)
    running = True

    def _stop(_signum: int, _frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    logger.info("payment_retry_worker_started poll_seconds=%s", interval)

    while running:
        try:
            count = process_once(session_factory)

            if count:
                logger.info("payment_retry_worker_retried count=%s", count)
        except Exception:
            logger.exception("payment_retry_worker_loop_error")

        time.sleep(interval)

    logger.info("payment_retry_worker_stopped")


if __name__ == "__main__":
    main()
