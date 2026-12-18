# ADR-0001: Modular Monolith with Event-Driven Workers

- **Status:** Accepted
- **Date:** 2026-12-18
- **Deciders:** PayLink Engineering Team

## Context

PayLink handles customer wallets, ledger entries, bill inquiries, payment state transitions, third-party biller integrations, fraud checks, fee calculation, notifications, and nightly reconciliation (brief §3.1). Our primary invariant is correctness with money: zero double charges, zero negative balances, and atomic ledger + audit writes inside a single database transaction.

In Phase 1 we designed a layered modular monolith. In Phase 2 (brief §3.4 & §4.4) we must first build the modular monolith, then evolve at least **Notifications** and **Reconciliation** to an event-driven or service-based style running in `docker compose`.

## Options Considered

### Option 1: Modular Monolith + Event-Driven Workers for Notifications & Reconciliation (Chosen)
- Keep the 6 transactional modules (`accounts`, `catalog`, `fees`, `fraud`, `payments`, `integrations`) inside one FastAPI process (`app`) with strict package boundaries (`docs/STRUCTURE.md`).
- Evolve `notifications` and `reconciliation` to consume domain events from a Redis Streams broker (`paylink:events`) in dedicated containers (`notification-worker`, `reconciliation-worker`), sharing the same Docker image (`paylink:latest`).
- **Pros:** ACID transactions across wallet holds, idempotency records, payment transitions, and audit logs; zero distributed-transaction (2PC/Saga) complexity on the money path; slow or failing SMS providers and large settlement files are completely decoupled from `POST /payments` latency; simple 1-image build and rollback.
- **Cons:** Core API and biller calls still scale together; a crash in `app` affects all synchronous endpoints until the container restarts.

### Option 2: Keep a Pure Monolith (No Broker or Workers)
- `payments` calls `notifications` directly; retries and reconciliation run only via manual HTTP triggers or in-process background threads.
- **Pros:** Fewest containers and moving parts; trivial local debugging.
- **Cons:** Violates Phase 2 architecture evolution requirement; in-process tasks are lost on container restart; heavy reconciliation files contend for API worker threads and DB connections.

### Option 3: Full Microservices (One Service + DB per Module)
- Split all 8 modules into 8 independent FastAPI services communicating over HTTP/gRPC and a broker.
- **Pros:** Independent deployment and scaling per bounded context.
- **Cons:** Requires distributed Sagas/compensation for hold → fraud → payment → audit (high bug risk under a 3-week deadline); 8 Dockerfiles, 8 CI pipelines, and significantly higher operational overhead for a 4-person team.

## Decision

Adopt **Option 1**: retain the modular monolith for the synchronous money path (`app`), and run `notification-worker` and `reconciliation-worker` as independent event-driven worker containers consuming Redis Streams (`redis:7-alpine`).

## Consequences

- `payments/service.py` no longer calls `notifications/service.py` directly; it emits `payment.completed` and `payment.failed` domain events.
- `reconciliation` supports both synchronous runs (`POST /admin/reconciliation/runs`) and asynchronous event-driven runs (`POST /admin/reconciliation/runs/async`), publishing `reconciliation.completed` and `discrepancy.flagged`.
- Adding a future standalone service (e.g., extracting `integrations` or `reconciliation` into its own DB) is straightforward because cross-module contracts already go through `service.py` and `DomainEvent`.
