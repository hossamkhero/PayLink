# ADR-0002: Module Communication — Direct `service.py` + Redis Streams Event Bus

- **Status:** Accepted
- **Date:** 2026-12-18
- **Deciders:** PayLink Engineering Team

## Context

Within PayLink, some interactions must be **synchronous and atomic** (checking fraud rules, locking the account, placing a ledger hold, recording an idempotency key, and writing the audit log). Other interactions are **asynchronous and eventually consistent** (sending SMS/push notifications with 3 retries, executing settlement-file reconciliation, and broadcasting discrepancy alerts).

Additionally, our test suite runs 250+ unit/integration tests against PostgreSQL without requiring a live broker container, while `docker compose` runs the full production-like stack.

## Options Considered

### Option 1: Synchronous `service.py` for Core + Redis Streams `EventBus` for Async (Chosen)
- Core modules invoke each other strictly through their public `service.py` functions (`docs/STRUCTURE.md`), sharing the request's SQLAlchemy `Session`.
- Async boundaries go through `src/paylink/shared/events.py` (Observer / Event Bus pattern):
  - **`RedisEventBus`** (active when `PAYLINK_REDIS_URL` is set, e.g., `docker compose`): buffers events on the SQLAlchemy session and writes to Redis Stream `paylink:events` (`XADD`) only in the `after_commit` hook (discarding them on rollback). Workers read via consumer groups (`XREADGROUP` + `XACK`) for at-least-once delivery.
  - **`InMemoryEventBus`** (active when `PAYLINK_REDIS_URL` is unset, e.g., unit/integration tests): records emitted events and dispatches synchronously to registered handlers inside the same session.
- **Pros:** Lightweight (`redis:7-alpine`, ~40 MB image, instant start, AOF persistence); consumer groups give durability and horizontal worker scaling; post-commit publishing prevents workers from seeing rolled-back payments; handlers are idempotent (duplicate events never duplicate SMS/push rows or re-run completed reconciliation runs); tests remain fast with no Redis dependency.
- **Cons:** Small risk of a lost event if the `app` container crashes *between* Postgres `COMMIT` and Redis `XADD` (a full transactional outbox table eliminates that window at extra complexity).

### Option 2: RabbitMQ or Apache Kafka
- Use AMQP queues (RabbitMQ) or partitioned logs (Kafka) as the broker.
- **Pros:** Rich routing (RabbitMQ dead-letter exchanges) or massive throughput/retention (Kafka).
- **Cons:** Heavy memory footprint for local developer laptops and student CI runners; slower startup and more complex configuration for only 5 domain event types.

### Option 3: PostgreSQL Polling Table Only (No Broker)
- Store events in a Postgres table and have workers `SELECT ... FOR UPDATE SKIP LOCKED` on a timer.
- **Pros:** True single-transaction outbox durability with zero extra infrastructure.
- **Cons:** Adds constant polling load to the primary transactional database; harder to demonstrate a dedicated message broker in `docker compose` (brief §4.4).

## Decision

Adopt **Option 1**: synchronous `service.py` calls for the transactional money path, and the dual-backend `EventBus` (`RedisEventBus` via Redis Streams in `docker compose`, `InMemoryEventBus` in tests) for `payment.completed`, `payment.failed`, `reconciliation.requested`, `reconciliation.completed`, and `discrepancy.flagged`.

## Consequences

- Every subscriber must be **idempotent** because Redis Streams consumer groups provide at-least-once delivery:
  - `notifications.queue_payment_result` skips channels already queued for a `payment_id`.
  - `reconciliation.handle_reconciliation_requested` skips runs already in `COMPLETED`.
- If PayLink later requires strict zero-loss delivery across process crashes, `RedisEventBus.publish` can be swapped for a Postgres outbox relay without changing callers in `payments` or `reconciliation`.
