# Architecture Quality Analysis

This page evaluates PayLink's evolved architecture — a **modular monolith (`app`) paired with Redis Streams and dedicated `notification-worker` and `reconciliation-worker` containers** (see ADRs 0001–0003) — against three core quality attributes: **performance**, **availability**, and **modifiability**.

```mermaid
flowchart LR
    Client["Mobile App / Agent / Admin"] -->|HTTPS REST| App["PayLink API (FastAPI)"]
    App -->|ACID SQL| PG[("PostgreSQL 16")]
    App -->|REST v2 / SOAP / Async| Mocks["Biller Servers\n(ElectroCo, AquaCo, TopUpNet)"]
    Mocks -->|Callback| App
    App -->|Post-commit XADD| Redis[("Redis 7 Streams\npaylink:events")]
    Redis -->|XREADGROUP notifications| NW["notification-worker"]
    Redis -->|XREADGROUP reconciliation| RW["reconciliation-worker"]
    NW --> PG
    RW --> PG
```

## 1. Performance

- **Target (NFR-2):** 100 payments/sec sustained for 60 s against mock billers (p95 < 500 ms).
- **Strengths:**
  - Offloading SMS/push delivery (including 3-attempt retries) and settlement-file reconciliation to separate worker processes keeps them completely off the `POST /payments` critical path.
  - Row-level locking (`FOR NO KEY UPDATE`) is scoped to a single `account_holder` / `wallet`, so concurrent payments from *different* customers do not block each other.
  - Redis Streams pushes are single `XADD` calls (~0.2 ms locally) executed after DB commit.
- **Bottlenecks & Risks:**
  - **Synchronous biller I/O:** `app` calls live billers via blocking `httpx.request` during `POST /payments`. A slow biller (AquaCo takes 2–4 s; timeout is 10 s) occupies a FastAPI thread-pool worker for the duration of the call.
  - **Ledger sum aggregation:** Computing balance via `SUM(available_delta)` over `ledger_entry` is fast for thousands of rows per wallet with an index on `wallet_id`, but high-volume wallets (e.g., `FEE_INCOME` or busy agents) will eventually need periodic balance checkpoints.
  - **Single-account contention:** Two payments from the *same* wallet serialize by design to guarantee zero negative balances (NFR-1 / HC4).
- **Mitigation Path:** Run `uvicorn` with multiple workers behind a reverse proxy, add `async` HTTP calls (`httpx.AsyncClient`) or a biller-call queue for high concurrency, and add ledger balance snapshots for system wallets.

## 2. Availability & Resilience

- **Target (NFR-3):** A biller outage does not reduce success rate for other billers by more than 1%.
- **Strengths:**
  - **Biller fault isolation:** Each biller call is bounded by a 10 s timeout (`biller_timeout_seconds`). Timeouts and HTTP 5xx responses park only *that* payment in `UNKNOWN` (keeping the hold safe) without affecting other billers or raising unhandled 500s.
  - **Notification fault isolation:** If the SMS provider is down, `POST /payments` still completes and push notifications still succeed; SMS retries independently (1, 5, 15 min) up to 3 times before being marked `UNDELIVERED` (HC5).
  - **Broker durability:** Redis runs with append-only file persistence (`--appendonly yes`). If `notification-worker` or `reconciliation-worker` crashes, unacknowledged messages remain in the Redis consumer group and are reprocessed safely because both handlers are idempotent.
  - **Graceful health checks & rollback:** Docker health checks gate startup order (`db` + `redis` → `app` → workers), and `scripts/deploy.sh` automatically rolls back to `paylink:previous` if `/health` fails.
- **Single Points of Failure & Risks:**
  - Single PostgreSQL instance, single Redis instance, and single `app` container in the local `docker compose` stack.
  - A tiny crash window exists between Postgres `COMMIT` and Redis `XADD` (no outbox relay yet).
  - No circuit breaker yet: if a single biller stalls at 10 s for every request, sustained traffic to that biller can still saturate `app` threads.
- **Mitigation Path:** In production, use managed multi-AZ Postgres + Redis, run ≥ 2 `app` replicas, add a per-biller circuit breaker/bulkhead, and move event emission to a transactional outbox table.

## 3. Modifiability

- **Target (NFR-4):** Adding a new biller touches only `src/paylink/integrations/<biller>/` and configuration.
- **Strengths:**
  - **Pluggable billers (Adapter + Factory):** `integrations/registry.py` auto-discovers packages via `pkgutil` and `@register("<key>")`. Adding NetCo (`2cc3b95`, verified by HC8) and isolating ElectroCo API v2 (piasters, renamed fields, HMAC-SHA256 signing) require zero edits to `payments`, `accounts`, `fees`, or `fraud`.
  - **Runtime-configurable rules (FR-24):** Limits (`limit_policy`), fee rules (`fee_rule`, `fee_tier`), and promotions (`promotion`) live in Postgres and can be updated via admin endpoints without redeploying. Business constants live in `shared/config.py` (`PAYLINK_*` env vars).
  - **Extensible rules (Strategy & Chain of Responsibility):** Adding a new fee model is one function + one entry in `CALCULATORS`; adding a fraud check is one function + one entry in `RULES`.
  - **Strict module boundaries:** Every module follows the same `api.py` / `service.py` / `models.py` / `repo.py` layout, making the 20-minute live change during individual discussion predictable.
- **Trade-offs:**
  - Shared Postgres database requires discipline (enforced in PR review) to avoid cross-module table writes.
  - Domain event payloads are versionless JSON today; future breaking payload changes should introduce explicit version fields (e.g., `payment.completed.v2`).
