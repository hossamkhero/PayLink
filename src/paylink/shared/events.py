"""Domain event bus (Observer pattern) backed by Redis Streams or in-memory dispatch.

When PAYLINK_REDIS_URL is set (docker compose), events are buffered on the SQLAlchemy session and
published to a Redis Stream only after the database transaction commits, so workers never observe
rolled-back state. When unset (unit and integration tests), events are dispatched synchronously to
registered in-process subscribers inside the same session.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

import redis
from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session

from paylink.shared.config import get_settings

logger = logging.getLogger(__name__)

PAYMENT_COMPLETED = "payment.completed"
PAYMENT_FAILED = "payment.failed"
RECONCILIATION_REQUESTED = "reconciliation.requested"
RECONCILIATION_COMPLETED = "reconciliation.completed"
DISCREPANCY_FLAGGED = "discrepancy.flagged"

_PENDING_KEY = "_paylink_pending_events"
_LISTENER_KEY = "_paylink_events_listener_attached"


@dataclass(frozen=True)
class DomainEvent:
    """Immutable domain event emitted by a module when a meaningful state change happens."""

    event_type: str
    payload: dict[str, Any]
    event_id: str = field(default_factory=lambda: uuid4().hex)
    occurred_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_fields(self) -> dict[str, str]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "occurred_at": self.occurred_at,
            "payload": json.dumps(self.payload, default=str),
        }

    @classmethod
    def from_fields(cls, fields: dict[str, str]) -> DomainEvent:
        return cls(
            event_id=fields["event_id"],
            event_type=fields["event_type"],
            occurred_at=fields["occurred_at"],
            payload=json.loads(fields["payload"]),
        )


EventHandler = Callable[[Session, DomainEvent], None]


class EventBus(Protocol):
    """Minimal publisher contract shared by the in-memory and Redis-backed buses."""

    def publish(self, db: Session, event: DomainEvent) -> None: ...


_handlers: dict[str, list[EventHandler]] = defaultdict(list)
_handlers_loaded = False
_bus: EventBus | None = None


def subscribe(event_type: str, handler: EventHandler) -> None:
    """Register a handler for an event type without duplicating an existing registration."""
    if handler not in _handlers[event_type]:
        _handlers[event_type].append(handler)


def handlers_for(event_type: str) -> tuple[EventHandler, ...]:
    ensure_handlers_loaded()

    return tuple(_handlers.get(event_type, ()))


def ensure_handlers_loaded() -> None:
    """Import subscriber modules once so their handlers are registered before the first event."""
    global _handlers_loaded

    if _handlers_loaded:
        return

    _handlers_loaded = True

    import paylink.notifications.service  # noqa: F401
    import paylink.reconciliation.service  # noqa: F401


def dispatch_in_process(db: Session, event: DomainEvent) -> None:
    """Invoke every registered handler for an event inside the caller's session."""
    for handler in handlers_for(event.event_type):
        handler(db, event)


class InMemoryEventBus:
    """Synchronous in-process bus used when no Redis broker URL is configured."""

    def __init__(self) -> None:
        self.published: list[DomainEvent] = []

    def publish(self, db: Session, event: DomainEvent) -> None:
        self.published.append(event)
        dispatch_in_process(db, event)


class RedisEventBus:
    """Redis Streams event bus with consumer-group helpers and post-commit publishing."""

    def __init__(self, client: Any, stream: str | None = None) -> None:
        self.client = client
        self.stream = stream or get_settings().event_stream

    @classmethod
    def from_url(cls, url: str, stream: str | None = None) -> RedisEventBus:
        client = redis.Redis.from_url(url, decode_responses=True)

        return cls(client=client, stream=stream)

    def publish_now(self, event: DomainEvent) -> str:
        message_id = self.client.xadd(self.stream, event.to_fields())

        return str(message_id)

    def publish(self, db: Session, event: DomainEvent) -> None:
        pending: list[tuple[RedisEventBus, DomainEvent]] = db.info.setdefault(_PENDING_KEY, [])
        pending.append((self, event))
        _attach_session_hooks(db)

    def ensure_group(self, group: str) -> None:
        """Create the consumer group if it does not exist yet (MKSTREAM creates the stream too)."""
        try:
            self.client.xgroup_create(self.stream, group, id="0", mkstream=True)
        except redis.exceptions.ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    def read_group(
        self, group: str, consumer: str, *, count: int = 10, block_ms: int = 1000
    ) -> list[tuple[str, DomainEvent]]:
        """Read pending new messages for a consumer group."""
        response = self.client.xreadgroup(
            groupname=group,
            consumername=consumer,
            streams={self.stream: ">"},
            count=count,
            block=block_ms,
        )

        if not response:
            return []

        messages: list[tuple[str, DomainEvent]] = []

        for _stream_name, entries in response:
            for message_id, fields in entries:
                messages.append((str(message_id), DomainEvent.from_fields(fields)))

        return messages

    def ack(self, group: str, message_id: str) -> None:
        self.client.xack(self.stream, group, message_id)


def _attach_session_hooks(db: Session) -> None:
    if db.info.get(_LISTENER_KEY):
        return

    db.info[_LISTENER_KEY] = True

    @sa_event.listens_for(db, "after_commit")
    def _flush_events(session: Session) -> None:
        pending: list[tuple[RedisEventBus, DomainEvent]] = session.info.pop(_PENDING_KEY, [])

        for bus, domain_event in pending:
            try:
                bus.publish_now(domain_event)
            except Exception:
                logger.exception(
                    "event_publish_failed event_type=%s event_id=%s",
                    domain_event.event_type,
                    domain_event.event_id,
                )

    @sa_event.listens_for(db, "after_rollback")
    def _drop_events(session: Session) -> None:
        session.info.pop(_PENDING_KEY, None)


def get_event_bus() -> EventBus:
    """Return the active event bus, constructing it lazily from settings."""
    global _bus

    if _bus is not None:
        return _bus

    settings = get_settings()

    if settings.redis_url:
        _bus = RedisEventBus.from_url(settings.redis_url, stream=settings.event_stream)
    else:
        _bus = InMemoryEventBus()

    return _bus


def set_event_bus(bus: EventBus | None) -> None:
    """Override the active event bus (primarily for tests)."""
    global _bus

    _bus = bus


def reset_event_bus() -> None:
    """Clear the cached event bus so the next call rebuilds it from current settings."""
    global _bus

    _bus = None


def publish(db: Session, event_type: str, payload: dict[str, Any]) -> DomainEvent:
    """Create and emit a domain event through the active event bus."""
    domain_event = DomainEvent(event_type=event_type, payload=payload)
    get_event_bus().publish(db, domain_event)

    return domain_event
