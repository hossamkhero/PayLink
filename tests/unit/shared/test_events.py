"""Unit and integration tests for the domain event bus and worker batch processing."""

from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import redis
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from paylink.notifications import service as notifications
from paylink.notifications import worker as notification_worker
from paylink.notifications.models import Notification
from paylink.reconciliation import service as reconciliation
from paylink.reconciliation import worker as reconciliation_worker
from paylink.reconciliation.models import Discrepancy, ReconciliationRun
from paylink.shared import events
from paylink.shared.config import get_settings


class _FakeRedis:
    """Minimal in-memory stand-in for the Redis Streams commands used by RedisEventBus."""

    def __init__(self) -> None:
        self.streams: dict[str, list[tuple[str, dict[str, str]]]] = {}
        self.groups: set[tuple[str, str]] = set()
        self.cursors: dict[tuple[str, str], int] = {}
        self.acked: list[tuple[str, str, str]] = []
        self._seq = 0

    def xadd(self, stream: str, fields: dict[str, str]) -> str:
        self._seq += 1
        msg_id = f"{self._seq}-0"
        self.streams.setdefault(stream, []).append((msg_id, dict(fields)))

        return msg_id

    def xgroup_create(self, stream: str, group: str, id: str = "0", mkstream: bool = False) -> None:
        if (stream, group) in self.groups:
            raise redis.exceptions.ResponseError("BUSYGROUP Consumer Group name already exists")

        if mkstream:
            self.streams.setdefault(stream, [])

        self.groups.add((stream, group))
        self.cursors[(stream, group)] = 0

    def xreadgroup(
        self,
        *,
        groupname: str,
        consumername: str,
        streams: dict[str, str],
        count: int = 10,
        block: int = 1000,
    ) -> list[tuple[str, list[tuple[str, dict[str, str]]]]]:
        del consumername, block
        out: list[tuple[str, list[tuple[str, dict[str, str]]]]] = []

        for stream in streams:
            items = self.streams.get(stream, [])
            cursor = self.cursors.get((stream, groupname), 0)
            batch = items[cursor : cursor + count]
            self.cursors[(stream, groupname)] = cursor + len(batch)

            if batch:
                out.append((stream, batch))

        return out

    def xack(self, stream: str, group: str, message_id: str) -> int:
        self.acked.append((stream, group, message_id))

        return 1


def test_domain_event_round_trip() -> None:
    original = events.DomainEvent(
        event_type=events.PAYMENT_COMPLETED,
        payload={"payment_id": "abc", "amount": Decimal("10.50")},
    )
    restored = events.DomainEvent.from_fields(original.to_fields())

    assert restored.event_id == original.event_id
    assert restored.event_type == events.PAYMENT_COMPLETED
    assert restored.payload == {"payment_id": "abc", "amount": "10.50"}


def test_redis_event_bus_ensure_group_is_idempotent() -> None:
    fake = _FakeRedis()
    bus = events.RedisEventBus(fake, stream="paylink:test")

    bus.ensure_group("notifications")
    bus.ensure_group("notifications")

    assert ("paylink:test", "notifications") in fake.groups


def test_redis_event_bus_publishes_only_after_commit(engine: Engine) -> None:
    fake = _FakeRedis()
    bus = events.RedisEventBus(fake, stream="paylink:test")
    factory = sessionmaker(engine, expire_on_commit=False)

    with factory() as session:
        session.begin()
        bus.publish(session, events.DomainEvent(events.PAYMENT_COMPLETED, {"id": "rolled-back"}))
        session.rollback()

    assert fake.streams == {}

    with factory() as session:
        session.begin()
        bus.publish(session, events.DomainEvent(events.PAYMENT_COMPLETED, {"id": "committed"}))
        assert fake.streams == {}
        session.commit()

    assert len(fake.streams["paylink:test"]) == 1


def test_notification_queue_is_idempotent_for_duplicate_events(
    db: Session, sara, make_payment
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    event = events.DomainEvent(events.PAYMENT_COMPLETED, {"payment_id": str(payment.id)})

    notifications.handle_payment_event(db, event)
    notifications.handle_payment_event(db, event)

    rows = db.scalars(select(Notification).where(Notification.payment_id == payment.id)).all()

    assert sorted(row.channel for row in rows) == ["PUSH", "SMS"]


def test_notification_worker_processes_and_acks_events(
    db: Session, sara, make_payment, monkeypatch: Any
) -> None:
    payment = make_payment(sara, status="COMPLETED")
    fake = _FakeRedis()
    bus = events.RedisEventBus(fake, stream="paylink:test")
    bus.ensure_group(notification_worker.CONSUMER_GROUP)
    msg_id = bus.publish_now(
        events.DomainEvent(events.PAYMENT_COMPLETED, {"payment_id": str(payment.id)})
    )
    ignored_id = bus.publish_now(events.DomainEvent(events.RECONCILIATION_COMPLETED, {}))

    class _ReuseSession:
        @contextmanager
        def begin(self) -> Any:
            with db.begin_nested():
                yield db

    monkeypatch.setattr(notifications, "default_sender", lambda _n: None)
    processed = notification_worker.process_once(bus, _ReuseSession(), consumer="w-1", block_ms=10)

    assert processed == 1
    assert ("paylink:test", notification_worker.CONSUMER_GROUP, msg_id) in fake.acked
    assert ("paylink:test", notification_worker.CONSUMER_GROUP, ignored_id) in fake.acked

    rows = db.scalars(select(Notification).where(Notification.payment_id == payment.id)).all()

    assert sorted(row.status for row in rows) == ["SENT", "SENT"]


def test_reconciliation_worker_executes_pending_run_via_broker(
    db: Session, sara, make_biller, make_payment
) -> None:
    payment = make_payment(sara, status="FAILED")
    payment.biller_reference = "EC-ASYNC-1"
    db.flush()

    fake = _FakeRedis()
    bus = events.RedisEventBus(fake, stream="paylink:test")
    bus.ensure_group(reconciliation_worker.CONSUMER_GROUP)

    biller = make_biller("ElectroCo")
    run = ReconciliationRun(
        biller_id=biller.id,
        settlement_date=datetime.now(UTC).date(),
        file_name="async.csv",
        status="PENDING",
    )
    db.add(run)
    db.flush()

    msg_id = bus.publish_now(
        events.DomainEvent(
            events.RECONCILIATION_REQUESTED,
            {
                "run_id": str(run.id),
                "biller_id": str(biller.id),
                "settlement_date": run.settlement_date.isoformat(),
                "file_name": "async.csv",
                "rows": [
                    {
                        "biller_reference": "ORPHAN-1",
                        "amount": "100.00",
                        "settlement_status": "RECEIVED",
                    }
                ],
            },
        )
    )

    class _ReuseSession:
        @contextmanager
        def begin(self) -> Any:
            with db.begin_nested():
                yield db

    processed = reconciliation_worker.process_once(
        bus, _ReuseSession(), consumer="r-1", block_ms=10
    )

    assert processed == 1
    assert ("paylink:test", reconciliation_worker.CONSUMER_GROUP, msg_id) in fake.acked

    db.refresh(run)
    assert run.status == "COMPLETED"
    discrepancies = db.scalars(select(Discrepancy).where(Discrepancy.run_id == run.id)).all()
    assert len(discrepancies) == 1
    assert discrepancies[0].discrepancy_type == "ORPHAN_SETTLEMENT"


def test_async_reconciliation_endpoint_emits_events(admin_client, make_biller) -> None:
    bus = events.InMemoryEventBus()
    events.set_event_bus(bus)

    try:
        biller = make_biller("ElectroCo")
        response = admin_client.post(
            "/admin/reconciliation/runs/async",
            json={
                "biller_id": str(biller.id),
                "settlement_date": datetime.now(UTC).date().isoformat(),
                "file_name": "nightly.csv",
                "rows": [
                    {
                        "biller_reference": "MISSING-99",
                        "amount": "50.00",
                        "settlement_status": "RECEIVED",
                    }
                ],
            },
        )
        assert response.status_code == 202, response.text
        assert response.json()["status"] == "COMPLETED"

        types = [e.event_type for e in bus.published]
        assert events.RECONCILIATION_REQUESTED in types
        assert events.DISCREPANCY_FLAGGED in types
        assert events.RECONCILIATION_COMPLETED in types
    finally:
        events.reset_event_bus()


def test_get_event_bus_selects_in_memory_without_redis_url() -> None:
    events.reset_event_bus()
    get_settings.cache_clear()
    bus = events.get_event_bus()

    assert isinstance(bus, events.InMemoryEventBus)


def test_reconciliation_handler_ignores_already_completed_run(db: Session, make_biller) -> None:
    biller = make_biller("ElectroCo")
    report = reconciliation.run_reconciliation(
        db, biller.id, datetime.now(UTC).date(), "done.csv", []
    )
    event = events.DomainEvent(
        events.RECONCILIATION_REQUESTED,
        {
            "run_id": str(report.run.id),
            "rows": [
                {"biller_reference": "LATE", "amount": "10.00", "settlement_status": "RECEIVED"}
            ],
        },
    )
    reconciliation.handle_reconciliation_requested(db, event)

    assert len(reconciliation.get_report(db, report.run.id).rows) == 0
