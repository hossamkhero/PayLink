// PayLink — Phase 2 Final Report (clean document style, max 15 pages)
#set document(
  title: "PayLink — Phase 2 Final Report",
  author: "Hossam Abdelmenem, Mohamed Khaled, Youssef Mahmoud, Amira Fawaz",
)

#set page(
  paper: "a4",
  margin: (top: 20mm, bottom: 18mm, left: 20mm, right: 20mm),
  header: context {
    if counter(page).get().first() > 1 [
      #set text(size: 8pt, fill: luma(110))
      #grid(
        columns: (1fr, 1fr),
        align(left)[PayLink — Phase 2 Final Report],
        align(right)[Bill-Payment and Wallet Backend],
      )
      #v(-4pt)
      #line(length: 100%, stroke: 0.4pt + luma(190))
    ]
  },
  footer: context {
    if counter(page).get().first() > 1 [
      #line(length: 100%, stroke: 0.4pt + luma(190))
      #v(-3pt)
      #set text(size: 8pt, fill: luma(110))
      #grid(
        columns: (1fr, 1fr),
        align(left)[github.com/hossamkhero/PayLink (tag: final)],
        align(right)[Page #counter(page).display() of #counter(page).final().first()],
      )
    ]
  },
)

#set text(font: ("Liberation Sans", "DejaVu Sans"), size: 9.6pt, fill: luma(25), lang: "en")
#set par(leading: 0.62em, spacing: 0.95em, justify: false)
#set list(spacing: 0.48em)
#set enum(spacing: 0.48em)

#show heading.where(level: 1): it => {
  v(14pt, weak: true)
  block(below: 6pt, sticky: true)[
    #text(size: 13.5pt, weight: "bold", fill: luma(15), it.body)
    #v(-4pt)
    #line(length: 100%, stroke: 0.6pt + luma(160))
  ]
}

#show heading.where(level: 2): it => {
  v(10pt, weak: true)
  block(below: 4pt, sticky: true)[
    #text(size: 10.5pt, weight: "bold", fill: luma(30), it.body)
  ]
}

#show heading.where(level: 3): it => {
  v(5pt, weak: true)
  block(below: 2pt, sticky: true)[
    #text(size: 9.2pt, weight: "bold", fill: luma(50), it.body)
  ]
}

#show raw.where(block: true): it => {
  block(
    width: 100%,
    fill: luma(246),
    stroke: (left: 1.5pt + luma(180), rest: 0.35pt + luma(220)),
    inset: (x: 7pt, y: 5pt),
    breakable: false,
  )[
    #set text(font: ("DejaVu Sans Mono", "Liberation Mono"), size: 7.2pt, fill: luma(25))
    #set par(leading: 0.42em)
    #it
  ]
}

#show raw.where(block: false): it => {
  set text(font: ("DejaVu Sans Mono", "Liberation Mono"), size: 7.8pt)
  it
}

#set table(
  stroke: (_, y) => (
    top: if y == 0 { 0.8pt + luma(60) } else { 0.35pt + luma(200) },
    bottom: if y == 0 { 0.6pt + luma(60) } else { 0.35pt + luma(200) },
    left: none,
    right: none,
  ),
  inset: (x: 5pt, y: 3.6pt),
  fill: (_, y) => if y == 0 { luma(242) } else { none },
)
#show table.cell.where(y: 0): set text(weight: "bold", size: 8.4pt)
#show table.cell: set text(size: 8.2pt)

#show table: it => block(above: 6pt, below: 6pt, it)

// ============================================================================
// TITLE & METADATA
#show table: it => block(above: 6pt, below: 6pt, it)

// ============================================================================
#v(6pt)
#text(size: 20pt, weight: "bold")[PayLink — Phase 2 Final Report] \
#text(size: 11pt, fill: luma(80))[Bill-Payment and Digital Wallet Backend]
#v(4pt)
#line(length: 100%, stroke: 0.8pt + luma(40))
#v(4pt)

- *Repository:* `https://github.com/hossamkhero/PayLink` (submission tag: `final` on `master`)
- *Submission date:* Friday, 18 December 2026 (individual lab discussion from Saturday, 19 December 2026)
- *Tech stack:* Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2, Alembic, Redis 7 Streams, Docker Compose, GitHub Actions
- *Summary numbers:* 26 database tables, 41 OpenAPI endpoints (`GET /docs`), 269 tests passing (0 failed), 90.85% line coverage, 8/8 hard cases passing, 6 design patterns, 9 Docker Compose services.

== Team Members and Role Rotation
#table(
  columns: (1.35fr, 0.75fr, 2.3fr),
  [Name], [Student ID], [Primary Phase 2 Work],
  [Hossam Abdelmenem], [20240162], [`notifications/`, `reconciliation/`, `accounts/` endpoints, CI/CD, Redis event bus, workers],
  [Mohamed Khaled], [20240494], [`payments/`, `fraud/`, HC1–HC4, HC6, module contracts, demo runbook],
  [Youssef Mahmoud], [20240713], [`integrations/` (ElectroCo, AquaCo, TopUpNet adapters), `mocks/` (3 mock servers)],
  [Amira Fawaz], [—], [`catalog/`, `fees/` (fee rules, tiers, promotions, agent commission)],
)

#table(
  columns: (1.3fr, 1.1fr, 1.1fr),
  [Role (Brief §7)], [Phase 1 Lead], [Phase 2 Lead],
  [Requirements & Product Lead], [Mohamed Khaled], [Mohamed Khaled],
  [Quality & DevOps Lead], [Hossam Abdelmenem], [Hossam Abdelmenem],
  [Architecture Lead], [Amira Fawaz & Youssef Mahmoud], [Hossam Abdelmenem & Mohamed Khaled],
)
#text(size: 7.8pt, fill: luma(95))[Note: Architecture leadership rotated from Amira Fawaz and Youssef Mahmoud in Phase 1 to Hossam Abdelmenem and Mohamed Khaled in Phase 2. Amira Fawaz does not have a student ID recorded.]

= 1. Executive Summary and System Overview
PayLink is a bill-payment and digital wallet backend modelled on Egyptian services such as Fawry and Vodafone Cash. Customers hold EGP in a digital wallet, fund it via simulated card top-up or agent cash-in, run live bill inquiries, and pay utility bills (electricity, water, mobile top-up, and internet). PayLink charges a configurable service fee on each completed payment and credits 40% of that fee to the agent's wallet when an agent submits a payment on a customer's behalf.

The core engineering requirement is correctness with money. Every balance change writes a balanced double-entry posting to `ledger_entry` alongside a 1-to-1 `MONEY` row in `audit_log` inside the same database transaction. Wallet `available` and `held` balances are never stored as mutable columns; they are always computed by summing ledger entries. All 19 `Must` and all 7 `Should` requirements (FR-1 through FR-26) are implemented. Only the two optional `Could` items (FR-27 customer refund of a completed payment and FR-28 admin daily totals dashboard) are deferred.

In Phase 2 we first built the 8-module monolith, then evolved Notifications and Reconciliation onto a Redis 7 Streams event bus (`paylink:events`) consumed by dedicated worker containers (`notification-worker` and `reconciliation-worker`). We also added `payment-retry-worker` to automatically re-query stuck `UNKNOWN` payments on the +1/+5/+15 minute schedule (FR-13).

== 1.1 Modules and Boundaries (`src/paylink/`)
Every module uses the same four-file layout: `api.py` (request validation and auth), `service.py` (public interface), `models.py` (owned SQLAlchemy tables), and `repo.py` (queries). A module may call another only through its `service.py`; cross-module table writes are forbidden (`docs/STRUCTURE.md`).

#table(
  columns: (0.9fr, 2.2fr, 1.3fr),
  [Module], [Responsibility], [Owned Tables],
  [`accounts/`], [Auth, customer signup, KYC verification, wallets, double-entry ledger, holds, top-ups, blocks, limit policies], [`account_holder`, `staff_user`, `session`, `verification_request`, `limit_policy`, `account_block`, `wallet`, `ledger_entry`, `topup`],
  [`catalog/`], [Billers, services, required input fields, active/disabled status, admin CRUD], [`biller`, `biller_service`],
  [`fees/`], [Fee calculation (fixed, percentage, tiered, promotions), agent commission (40%), runtime config API], [`fee_rule`, `fee_tier`, `promotion`],
  [`fraud/`], [Ordered 5-rule chain: block, velocity (>5/60 s → 10 min), single limit, min 5 EGP, daily limit (Cairo TZ)], [*(reads `accounts` / `payments`)*],
  [`payments/`], [Frozen 10-min inquiry, idempotent payment, 8-state machine, hold/send/settle, support trace, retry worker], [`inquiry`, `payment`, `idempotency_record`, `payment_state_history`, `payment_transition_rule`],
  [`integrations/`], [Adapter boundary, self-registering factory, call logging, TopUpNet callback ingestion and dedupe], [`biller_call_log`, `biller_callback_log`],
  [`notifications/`], [SMS and push templates, idempotent queueing, retry up to 3 attempts (1/5/15 min), Redis worker], [`notification`],
  [`reconciliation/`], [Sync JSON, async Redis, and raw CSV settlement matching; discrepancy report and resolution; Redis worker], [`reconciliation_run`, `settlement_row`, `discrepancy`],
)

The `shared/` package holds `config.py` (`PAYLINK_*` settings), `db.py` (engine, session, `Base`), `money.py` (`Decimal` helpers), `auth.py` (scrypt passwords, cookie sessions, `require_role`), `audit.py` (`record_money`, `record_admin`), `errors.py`, `models.py` (`audit_log`), and `events.py` (event bus).

== 1.2 Functional Requirements Coverage (FR-1 to FR-28)
#table(
  columns: (0.45fr, 0.45fr, 1.45fr, 0.45fr, 0.45fr, 1.45fr),
  [ID], [Prio], [Status / Implementation], [ID], [Prio], [Status / Implementation],
  [FR-1], [Must], [Done — `POST /auth/register` (`BASIC`)], [FR-15], [Must], [Done — ElectroCo, AquaCo, TopUpNet + NetCo],
  [FR-2], [Should], [Done — KYC submit + admin approve], [FR-16], [Must], [Done — fixed, %, tiered + promotions],
  [FR-3], [Must], [Done — `GET /wallet` + ledger history], [FR-17], [Should], [Done — `POST /agent/inquiries` & `/payments`],
  [FR-4], [Must], [Done — `/wallet/topup` & `/agent/topups`], [FR-18], [Must], [Done — single, min & daily limit → `REJECTED`],
  [FR-5], [Must], [Done — ledger-derived balances (`SUM`)], [FR-19], [Should], [Done — >5/60 s → 10-min block + audit],
  [FR-6], [Must], [Done — admin biller & service CRUD], [FR-20], [Must], [Done — `GET /payments/{ref}/trace`],
  [FR-7], [Must], [Done — `GET /billers` + `required_fields`], [FR-21], [Should], [Done — `POST /admin/accounts/{id}/block|unblock`],
  [FR-8], [Must], [Done — `POST /inquiries` (10-min quote)], [FR-22], [Must], [Done — SMS + push on complete & failure],
  [FR-9], [Must], [Done — `POST /payments` (hold → call → settle)], [FR-23], [Should], [Done — up to 3 attempts → `UNDELIVERED`],
  [FR-10], [Must], [Done — `Idempotency-Key` dedupe], [FR-24], [Should], [Done — admin `PUT` fee rules, promos & limits],
  [FR-11], [Must], [Done — 9-transition state machine], [FR-25], [Must], [Done — `audit_log` (1:1 `MONEY` + `ADMIN`)],
  [FR-12], [Must], [Done — hold before call; release on fail], [FR-26], [Should], [Done — sync JSON, async Redis & raw CSV],
  [FR-13], [Must], [Done — 10 s timeout → `UNKNOWN`; worker], [FR-27], [Could], [Deferred — refund of completed payment],
  [FR-14], [Must], [Done — `POST /callbacks/topupnet` + dedupe], [FR-28], [Could], [Deferred — admin daily totals dashboard],
)

== 1.3 Payment Life Cycle (Brief §2.5)
A payment is always in one of 8 states, and only 9 transitions are allowed (enforced both in `payments/states.py` and in PostgreSQL via a foreign key from `payment_state_history.(from_state, to_state)` to `payment_transition_rule`). `COMPLETED`, `REJECTED`, and `REFUNDED` are final. `UNKNOWN` is never auto-refunded; funds stay held until a callback, retry, or reconciliation confirms the biller's outcome.

- `INITIATED` → `FUNDS_HELD` (fraud checks pass & sufficient funds) or `REJECTED` (fraud fails or insufficient funds)
- `FUNDS_HELD` → `SENT_TO_BILLER` (request sent)
- `SENT_TO_BILLER` → `COMPLETED` (confirmed), `FAILED` (refused), or `UNKNOWN` (timeout / transport error)
- `UNKNOWN` → `COMPLETED` (late confirmation) or `FAILED` (late refusal / missing in settlement file)
- `FAILED` → `REFUNDED` (hold released back to `available`)

= 2. Architecture Decision Records (`docs/adr/`)
Full ADRs are stored in `docs/adr/`. Each decision below compares our chosen option against at least two alternatives.

== 2.1 ADR-0001: Architecture Style — Modular Monolith + Event-Driven Workers
We kept the 6 transactional modules (`accounts`, `catalog`, `fees`, `fraud`, `payments`, `integrations`) inside one FastAPI process (`app`) and extracted `notification-worker`, `reconciliation-worker`, and `payment-retry-worker` as standalone containers sharing the `paylink:latest` image.

#table(
  columns: (1.1fr, 1.45fr, 1.45fr, 0.5fr),
  [Option], [Pros], [Cons], [Result],
  [Modular monolith + workers], [ACID transactions across hold, idempotency, payment and audit (no Sagas); slow SMS and CSV recon off HTTP path; single image & rollback], [Core API modules scale together; `app` crash pauses sync routes until restart], [*Chosen*],
  [Pure monolith (no broker)], [Fewest containers; simplest debugging], [Does not meet Phase 2 evolution requirement; in-process jobs lost on restart; recon contends with API], [Rejected],
  [Full microservices (8 DBs)], [Independent deploys and scaling per module], [Needs distributed Sagas for hold→pay→audit; 8 Dockerfiles/pipelines — excessive risk in 3 weeks], [Rejected],
)

== 2.2 ADR-0002: Module Communication — `service.py` + Redis Streams Event Bus
Core modules call each other synchronously through `service.py` inside the same SQLAlchemy `Session`. Async boundaries go through `src/paylink/shared/events.py`, which provides two backends behind one `EventBus` protocol: `RedisEventBus` (when `PAYLINK_REDIS_URL` is set, buffering events in `db.info` and publishing via `XADD` only inside SQLAlchemy's `after_commit` hook, dropping them on `after_rollback`) and `InMemoryEventBus` (when unset, dispatching synchronously inside the same session so all 269 pytest tests run without needing Redis).

#table(
  columns: (1.1fr, 1.45fr, 1.45fr, 0.5fr),
  [Option], [Pros], [Cons], [Result],
  [`service.py` + Redis Streams], [Lightweight (`redis:7-alpine`, AOF); consumer groups (`XREADGROUP`/`XACK`) give durability & scaling; post-commit avoids phantom events; zero-Redis tests], [Small crash window between Postgres `COMMIT` and Redis `XADD`; handlers must be idempotent], [*Chosen*],
  [RabbitMQ or Kafka], [Rich AMQP dead-letter routing or huge log retention], [Heavy RAM and slower startup on laptops/CI for only 5 domain event types], [Rejected],
  [Postgres polling table only], [Single-transaction outbox durability; no extra service], [Constant polling load on primary DB; no dedicated message broker in Compose], [Rejected],
)

Because Redis Streams consumer groups provide at-least-once delivery, both consumers are idempotent: `notifications.queue_payment_result` skips channels already queued for a `payment_id`, and `reconciliation.handle_reconciliation_requested` skips runs already in `COMPLETED`.

== 2.3 ADR-0003: Data Ownership and Append-Only Ledger
All 26 tables live in one PostgreSQL 16 database managed by 8 Alembic migrations. Each module owns its `models.py`/`repo.py`; others may join/read via FK but never write another module's tables. Balances are computed via `SUM(available_delta)` and `SUM(held_delta)` over `ledger_entry`, serialized with `SELECT ... FOR NO KEY UPDATE` on `account_holder` and `FOR UPDATE` on `wallet` (for `PEOPLE_WALLETS` only — `FEE_INCOME` and `BILLER_PAYABLE` are not locked on credit).

#table(
  columns: (1.1fr, 1.45fr, 1.45fr, 0.5fr),
  [Option], [Pros], [Cons], [Result],
  [Single Postgres + append-only ledger], [Real FKs & partial unique indexes; atomic double-entry + audit; simple backups & migrations], [Shared I/O & connection pool; write boundaries enforced by convention and PR review], [*Chosen*],
  [DB-per-service (no FKs)], [Physical isolation; independent scaling], [Breaks ACID across payment, ledger, idempotency & audit; harder support trace & recon joins], [Rejected],
  [Mutable `balance` column], [O(1) balance reads without summing], [Violates brief §2.3 & FR-5; loses self-auditing integrity if an update bug occurs], [Rejected],
)

= 3. Architecture Quality Analysis
This section evaluates our evolved architecture (`app` + Redis Streams + 3 workers) on performance, availability, and modifiability (`docs/architecture-quality-analysis.md`).

== 3.1 Performance (NFR-2: 100 payments/sec for 60 s, p95 < 500 ms)
- *Strengths:* SMS/push retries and async reconciliation run off the `POST /payments` critical path. Row locks apply per `account_holder` and only on `PEOPLE_WALLETS`, so different customers do not block each other. Redis `XADD` takes under 1 ms locally after DB commit.
- *Bottlenecks:* `app` currently invokes billers with blocking `httpx.request` (new TCP connection per call) while holding an open PostgreSQL transaction (`db: DB`). Under 100 pps load on a single laptop, this saturates connections and threads (documented in Section 8.3; increasing the pool from `5+10` to `20+30` dropped errors from 9.63% to 0.00%). At millions of entries per wallet, `SUM(ledger_entry)` on busy system/agent wallets will also benefit from periodic balance checkpoints.
- *Mitigation path:* Switch biller calls to `httpx.AsyncClient` with keep-alive pooling, split the transaction around external HTTP calls (hold in tx 1, call biller, settle in tx 2), run multiple `app` replicas behind a load balancer, and add balance snapshots for system wallets.

== 3.2 Availability and Resilience (NFR-3: outage of one biller ≤ 1% impact on others)
- *Strengths:* Every live biller call has a 10 s timeout; timeouts and HTTP 5xx errors park only that payment in `UNKNOWN` (keeping the hold safe) without failing healthy billers. An SMS provider outage never blocks `POST /payments` or `PUSH` delivery (HC5). Redis runs with `--appendonly yes` (AOF), and unacknowledged messages remain pending if a worker crashes. Even if Redis itself is temporarily unreachable, `events.py` logs and swallows the `after_commit` publish error so `POST /payments` still returns `201 COMPLETED`. Docker health checks order startup (`db`/`redis` → `app` → workers), and `scripts/deploy.sh` automatically rolls back to `paylink:previous` if `/health` fails.
- *Risks:* Single PostgreSQL, Redis, and `app` instance locally; narrow crash window between Postgres `COMMIT` and Redis `XADD`; no per-biller circuit breaker yet.
- *Mitigation path:* Multi-AZ managed Postgres/Redis, at least two `app` replicas, per-biller circuit breakers/bulkheads, and a transactional outbox table.

== 3.3 Modifiability (NFR-4: new biller touches only `integrations/<new>/` + config)
- *Strengths:* `integrations/registry.py` auto-discovers adapters with `pkgutil` and `@register("<key>")`. Adding NetCo (`2cc3b95`) required 4 new files and zero edits to existing files. ElectroCo API v2 stays isolated inside `integrations/electroco/`. Limits, fee rules, and promotions are editable at runtime via admin endpoints (FR-24), and static rules live in `shared/config.py` (`PAYLINK_*`).
- *Trade-offs:* Shared Postgres requires PR discipline for write ownership, and domain event JSON payloads are currently unversioned (future breaking changes should add versioned names such as `payment.completed.v2`).

= 4. Data Model and Schema Normalization
PayLink uses *26 PostgreSQL tables* across 8 Alembic migrations (`0001_initial_schema.py` to `0008_seed_netco.py`; source diagram in `docs/design/erd.mmd`). All monetary amounts are `NUMERIC(12,2)` EGP; rates are `NUMERIC(5,4)`.

== 4.1 Notable Database-Level Constraints
- `account_holder` has `UNIQUE(id, type)` and `CHECK(type IN ('CUSTOMER', 'AGENT'))`. `wallet`, `topup`, and `payment` reference `(id, type)` with composite foreign keys so Postgres rejects an agent stored as a payer or a customer stored as an agent.
- `wallet` enforces `CHECK(account_holder_id IS NULL OR biller_id IS NULL)` and a partial unique index `UNIQUE(wallet_type) WHERE account_holder_id IS NULL AND biller_id IS NULL` (one `FEE_INCOME` and one `TOPUP_CLEARING`).
- `payment` has a partial unique index `UNIQUE(inquiry_id) WHERE status <> 'REJECTED'`, so an inquiry can be paid once while rejected attempts do not block retrying.
- `biller_callback_log` has a partial unique index `UNIQUE(biller_id, dedupe_key) WHERE processing_result = 'APPLIED'`, preventing concurrent duplicate callbacks from both being applied (HC6).
- `payment_state_history` has `UNIQUE(payment_id, sequence)` and a composite FK `(from_state, to_state) -> payment_transition_rule`.

== 4.2 Normalization Level: 3NF (Mostly BCNF)
Overall, the database is at *Third Normal Form (3NF)* — and reaches *BCNF* on nearly all tables — with *deliberate, controlled denormalizations* chosen for financial correctness and PostgreSQL constraint enforcement.

- *1NF (mostly yes; strict-textbook caveat on `JSONB`):* Every table has a primary key (24 single-column, 2 composite) and no repeating numbered columns (`phone1`, `phone2`). Under strict classical 1NF, 7 columns storing `JSONB` objects/arrays violate atomicity (`biller.config`, `biller_service.required_fields`, `inquiry/payment.input_fields`, `inquiry/payment.fee_snapshot`, `biller_callback_log.payload`, and `audit_log.before_state/after_state/details`). A strict textbook check flags `required_fields` (e.g. `["meterNumber"]`) first; under modern PostgreSQL design, opaque semi-structured payloads that are never joined on internally are accepted.
- *2NF (passes cleanly):* 24 of 26 tables have a single-column PK, so partial dependencies are impossible. Both composite-PK tables pass: `idempotency_record(account_holder_id, idempotency_key) -> payment_id, created_at` depends on the whole key (keys are scoped per user), and `payment_transition_rule(from_state, to_state)` is all-key. Composite candidate keys (`biller_service(biller_id, code)` and `payment_state_history(payment_id, sequence)`) also have no partial dependencies.
- *3NF (core is 3NF, with intentional exceptions):* Classic 3NF splits are applied cleanly: `limit_policy` is factored out of `account_holder` (eliminating `verification_level -> single_limit, daily_limit`), `fee_tier` is factored out of `fee_rule`, and `wallet` omits stored `available`/`held` columns. The intentional exceptions are listed below.
- *BCNF and 4NF:* Outside the 3NF transitive dependencies below, every determinant is a candidate key (BCNF). Because `audit_log.ledger_entry_id` is `UNIQUE`, its copy of ledger fields is cross-table redundancy rather than a single-table BCNF violation. There are no multi-valued dependency cross-products in any table (4NF).

== 4.3 Intentional Denormalizations and Why They Exist
1. *Derived arithmetic columns:* `inquiry.total = amount_due + service_fee`, `payment.total = amount + service_fee`, and `payment.commission_amount = round(service_fee * commission_rate)`. Kept to freeze exact audited amounts and make daily-limit `SUM(payment.total)` queries fast without rounding drift.
2. *Frozen point-in-time snapshots (temporal modeling):* `payment` copies `amount`, `service_fee`, `total`, `input_fields`, `fee_rule_id`, `fee_snapshot`, and `commission_rate` from `inquiry`, `fee_rule`, and `account_holder`. If an admin edits a fee rule or an agent's commission rate later, historical payments must preserve what was actually charged.
3. *Type-pinning columns (transitive dependencies):* `payment.payer_type`, `payment.agent_type`, `topup.customer_type`, `topup.agent_type`, and `wallet.holder_type` are determined by their paired `account_holder_id` or `agent_id`. Because PostgreSQL `CHECK` constraints cannot run subqueries, these redundant columns allow composite FKs `(id, type) -> account_holder(id, type)` plus `CHECK (payer_type = 'CUSTOMER')` to enforce role safety inside the DB.
4. *Shortcut FKs and 1:1 audit copy:* `payment.wallet_id` (1:1 with `account_holder_id`) and `notification.account_holder_id` (reachable via `payment_id`) avoid extra joins on hot queries. For `MONEY` rows, `audit_log` copies `action`, `reason_code`, `correlation_id`, `entity_id` (`wallet_id`), and `details` from `ledger_entry` so `MONEY` and `ADMIN` events sit in one unified, immutable audit timeline (`GET /admin/audit-logs`, BR-19).
5. *Single-Table Inheritance (not an NF violation):* `account_holder` (`CUSTOMER` vs `AGENT`), `fee_rule` (`FIXED`/`PERCENTAGE`/`TIERED`), `wallet` (holder/biller/system), and `audit_log` (`MONEY`/`ADMIN`) use nullable subtype columns guarded by `CHECK` constraints rather than splitting into separate subtype tables.

= 5. Design Pattern Catalogue
PayLink applies *six* design patterns — the five required by brief §3.4 and §4.3 plus *Observer / Event Bus* from Phase 2 evolution (full details in `docs/design-patterns.md`). In Python 3.12, functions are first-class objects, so *State*, *Strategy*, and *Chain of Responsibility* are implemented using immutable dicts and typed callables rather than single-method GoF wrapper classes, preserving the exact behavioral contracts with less boilerplate.

#table(
  columns: (0.3fr, 1.3fr, 0.7fr, 1.85fr, 1fr),
  [\#], [Pattern], [Category], [Repository Location], [Requirement / HC],
  [1], [Adapter], [Structural], [`src/paylink/integrations/{base.py, electroco/, aquaco/, topupnet/, netco/}`], [FR-15, v2, NFR-4, HC8],
  [2], [Factory (Self-Registering)], [Creational], [`src/paylink/integrations/registry.py`], [FR-15, NFR-4, HC8],
  [3], [State (Transition Table)], [Behavioral], [`src/paylink/payments/states.py`], [FR-11, brief §2.5],
  [4], [Strategy], [Behavioral], [`src/paylink/fees/service.py`], [FR-16, BR-3–BR-6],
  [5], [Chain of Responsibility], [Behavioral], [`src/paylink/fraud/service.py`], [FR-18/19, BR-1/2/8],
  [6], [Observer / Event Bus _(extra)_], [Behavioral], [`src/paylink/shared/events.py`, `notifications/worker.py`, `reconciliation/worker.py`], [Phase 2, FR-22/26, HC5],
)

== 5.1 Adapter (`src/paylink/integrations/`)
*Problem:* Four billers speak different protocols, field schemas, units, and errors (ElectroCo: signed REST v2 in piasters; AquaCo: SOAP/XML; TopUpNet: async REST + callbacks; NetCo: REST JSON). Calling them directly from `payments/service.py` would scatter protocol logic and force edits to `payments/` whenever a biller changes.

*Before:* An `if/elif` block inside `payments` constructing JSON payloads, XML envelopes, and `int(amount_egp * 100)` directly.
*AI prompt & answer:* Asked for a `BillerAdapter` ABC (`inquire`, `pay`, `check_status`) returning frozen result dataclasses (`BillerAccepted`, `BillerRefused`, `BillerTimedOut`, `BillerPending`, `BillerError`). The AI's first draft placed `httpx` in dev dependencies, returned raw `dict` on inquiry, and converted piasters with `float(amount) * 100`.
*Critique:* `float * 100` violates BR-12 (exact decimal money) and risks rounding bugs; dev-only `httpx` breaks the production Docker image (`uv sync --no-dev`, fixed in `52e9c93`); raw `dict` leaked wire fields back into `payments`. Replaced with exact `Decimal` (`ROUND_HALF_UP`) and typed `BillerResult` dataclasses:

```python
@dataclass(frozen=True, kw_only=True)
class PayRequest:
    reference: str
    amount: Money  # always DECIMAL(12,2) EGP
    input_fields: dict[str, str]
    callback_url: str | None = None
```

== 5.2 Self-Registering Factory (`src/paylink/integrations/registry.py`)
*Problem:* `payments` needs to construct the right adapter from a catalog row's `adapter_key`. A central `if/elif` switch would still require editing an existing file whenever a new biller is added (violating NFR-4 / HC8).

*Before:* `build_adapter()` with `if key == "electroco": return ElectroCoAdapter(...)` branches.
*AI prompt & answer:* Asked for `@register(key)` and automatic package discovery via `pkgutil.iter_modules`. The initial snippet silently overwrote duplicate keys and required callers to invoke `load_adapters()` manually.
*Critique:* Silent overwrite hides accidental collisions; manual loading breaks isolated unit tests. Added a `ValueError` guard for duplicate keys and called `load_adapters()` inside `build_adapter()`:

```python
def register(key: str):
    def add(adapter: type[BillerAdapter]):
        if key in ADAPTERS and ADAPTERS[key] is not adapter:
            raise ValueError(f"two adapters registered as {key!r}")
        ADAPTERS[key] = adapter
        return adapter
    return add
```

== 5.3 State via Explicit Transition Table (`src/paylink/payments/states.py`)
*Problem:* Only 9 transitions among 8 payment states are legal (brief §2.5). Mutating `payment.status` directly risks illegal transitions such as refunding an `UNKNOWN` or `COMPLETED` payment.

*Before:* Direct assignments like `payment.status = "REFUNDED"` without checking prior state.
*AI prompt & answer:* Asked for the brief §2.5 state machine with Python 3.12 `StrEnum` and a 422 `IllegalTransition` error. The AI generated 8 full GoF `PaymentState` subclasses (~180 lines of boilerplate).
*Critique:* States carry no per-state instance fields, so 8 classes obscured the 9-row table from the brief. Replaced with an immutable `TRANSITIONS` dict plus a single `next_status()` gatekeeper, cross-checked 1-to-1 against the seeded `payment_transition_rule` table:

```python
TRANSITIONS = {
    PaymentStatus.INITIATED: {PaymentEvent.FUNDS_HELD: PaymentStatus.FUNDS_HELD, PaymentEvent.REJECTED: PaymentStatus.REJECTED},
    PaymentStatus.FUNDS_HELD: {PaymentEvent.SENT_TO_BILLER: PaymentStatus.SENT_TO_BILLER},
    PaymentStatus.SENT_TO_BILLER: {PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED, PaymentEvent.REFUSED: PaymentStatus.FAILED, PaymentEvent.TIMED_OUT: PaymentStatus.UNKNOWN},
    PaymentStatus.UNKNOWN: {PaymentEvent.CONFIRMED: PaymentStatus.COMPLETED, PaymentEvent.REFUSED: PaymentStatus.FAILED},
    PaymentStatus.FAILED: {PaymentEvent.HOLD_RELEASED: PaymentStatus.REFUNDED},
}
```

== 5.4 Strategy (`src/paylink/fees/service.py`)
*Problem:* Services use fixed, percentage-with-minimum, or tiered pricing plus optional promotions (BR-3–BR-6). Hardcoding an `if/elif` by category inside `quote()` couples dispatch to promotion and snapshot logic.

*Before:* Inline conditionals checking `service.category` with hardcoded numbers (`2.50`, `0.015`, `2.00`/`4.00`).
*AI prompt & answer:* Asked for a Strategy-based `quote()` returning a frozen `FeeQuote` with a JSON snapshot. Produced `fixed_fee`, `percentage_fee`, and `tiered_fee` stored in `CALCULATORS`.
*Critique:* Two bugs were caught in review: (1) missing `fixed_amount` or `percentage` crashed `quote()` with `TypeError` (500) — now raises `422 FEE_RULE_INCOMPLETE` (`3ac0023`); (2) an active promotion overwrote the rule's fee even when `fee_override` was *higher* — now applied only when strictly cheaper (`275ff1a`):

```python
CALCULATORS = {"FIXED": fixed_fee, "PERCENTAGE": percentage_fee, "TIERED": tiered_fee}
```

== 5.5 Chain of Responsibility (`src/paylink/fraud/service.py`)
*Problem:* Every submitted payment must pass 5 ordered checks: active block, velocity (>5/60 s → 10-min block), single limit, minimum amount (5 EGP), and daily limit (5k/30k, Cairo TZ). The first failing rule wins.

*Before:* A single monolithic validator mixing block queries, velocity inserts, and limit arithmetic.
*AI prompt & answer:* Asked for an ordered chain `(Session, Payment) -> str | None` with row-level locking to block concurrent daily-limit bypasses. Early drafts called `SELECT ... FOR UPDATE` *after* inserting `Payment` and omitted the `ADMIN` audit row when velocity auto-blocked an account.
*Critique:* Inserting `Payment` first acquires a `FOR KEY SHARE` FK lock on `account_holder`; upgrading to `FOR UPDATE` under concurrency deadlocks. Fixed by locking *before* insert with `with_for_update(key_share=True)` (`FOR NO KEY UPDATE`), and added the `BLOCK_ACCOUNT`/`VELOCITY` `ADMIN` audit row (`1764360`):

```python
RULES: tuple[Rule, ...] = (blocked, velocity, single_limit, minimum_amount, daily_limit)
```

== 5.6 Observer / Event Bus (`src/paylink/shared/events.py`) — _Phase 2 Evolution_
*Problem:* `payments/service.py` previously called `notifications.queue_payment_result()` directly inside `complete()` and `refund()`, tightly coupling payment settlement to notifications and keeping reconciliation synchronous.

*Before:* Direct `notifications.queue_payment_result(db, payment, "COMPLETED")` calls in `payments/service.py`.
*AI prompt & answer:* Asked to decouple `payments` from `notifications` and support async `reconciliation` via Redis Streams (`InMemoryEventBus` when `PAYLINK_REDIS_URL` is unset). The initial draft called `client.xadd(...)` directly inside `publish()`.
*Critique:* Calling `xadd()` before `session.commit()` lets workers consume `payment.completed` for a rolled-back transaction. Fixed by buffering events on `db.info` and flushing only inside SQLAlchemy's `after_commit` hook (discarding on `after_rollback`), and making both consumers idempotent for at-least-once delivery.

```python
events.publish(db, events.PAYMENT_COMPLETED, {"payment_id": str(payment.id), "reference": payment.reference})
```

The five domain events published on `paylink:events` are `payment.completed`, `payment.failed` (consumed by `notification-worker`), `reconciliation.requested` (consumed by `reconciliation-worker`), `reconciliation.completed`, and `discrepancy.flagged`.

= 6. Change Request: ElectroCo API v2 and Modifiability
Brief §2.4 specifies that ElectroCo announces API v2: field names change, amounts move from pounds to piasters, and every request must be signed — absorbed solely inside the ElectroCo integration.

#table(
  columns: (1fr, 1.45fr, 2.1fr),
  [Aspect], [PayLink Domain (Unchanged)], [ElectroCo API v2 Wire Format (Adapter Only)],
  [Endpoints], [`BillerAdapter` (`inquire`, `pay`, `check_status`)], [`/v2/bills/{meter_id}`, `/v2/payments`, `/v2/payments/{reference_id}`],
  [Customer input key], [`meterNumber`], [`meter_id`],
  [Payment reference], [`PayRequest.reference`], [`reference_id`],
  [Money unit], [`NUMERIC(12,2)` EGP (`Money`)], [Integer `amount_piasters` (exact `Decimal` × 100, `ROUND_HALF_UP`)],
  [Authentication], [None in core modules], [`X-ElectroCo-Key` + `X-ElectroCo-Signature` (`HMAC-SHA256` over `METHOD\nPATH\nBODY`)],
)

*Transparency note on git history:* ElectroCo was implemented directly against the v2 specification in commit `02ca095` (*"feat(integrations): implement three biller adapters and local mocks (AI-assisted)"*) and hardened in `52e9c93`, rather than starting from an earlier v1 commit. Even so, the entire v2 contract is strictly confined to:
- `src/paylink/integrations/electroco/adapter.py` (translation, piaster conversion, HMAC-SHA256 signing)
- `mocks/electroco/app.py` and `mocks/electroco/Dockerfile` (mock server enforcing v2)
- `docs/integrations.md` and `docs/electroco-v2-change.md` (documentation)
- `tests/unit/integrations/test_adapters.py` and `tests/unit/integrations/test_electroco_v2_isolation.py`

*Modules untouched (0 files containing v2 logic):* `accounts/`, `catalog/`, `fees/`, `fraud/`, `payments/`, `notifications/`, `reconciliation/`, `shared/`, `migrations/`, and sibling adapters `aquaco/`, `topupnet/`, `netco/`, `registry.py`, and `base.py`. An automated CI test (`test_electroco_v2_isolation.py`) scans every `.py` file under `src/paylink/` outside `integrations/electroco/` and asserts zero occurrences of `amount_piasters`, `X-ElectroCo-Signature`, `X-ElectroCo-Key`, and `/v2/bills`.

*Related modifiability proof (NetCo, HC8):* Commit `2cc3b95` added a fourth biller (NetCo, internet, tiered BR-5 fees) in *4 new files* with *0 existing files modified*: `migrations/versions/0008_seed_netco.py`, `src/paylink/integrations/netco/__init__.py`, `src/paylink/integrations/netco/adapter.py`, and `tests/hard/hc8_add_biller.py`.

= 7. Testing, TDD Evidence, and Hard Cases

== 7.1 TDD Commit Evidence (Brief §4.2)
The brief requires `red → green → cleanup` commit history for at least 3 features. Our history includes 3 full `red → green → cleanup` triples plus 4 additional `red → green` cycles:

#table(
  columns: (0.95fr, 1.25fr, 1.25fr, 1.15fr),
  [Feature], [Red (failing test first)], [Green (implementation)], [Cleanup / Docs],
  [FR-12 Hold & release], [`24372b2`], [`333018a`], [`4aad303` (cleanup)],
  [FR-18 Over-limit rejection], [`c21b4f4`], [`210b8be`], [`72db4e1` (cleanup)],
  [FR-8 Bill inquiry], [`871edc3`], [`d9285ad`], [`7009bf1` (cleanup)],
  [FR-5 Ledger balance], [`a07528e`], [`2d8718e`], [—],
  [FR-9 Send to biller], [`e5ea160`], [`0a3c594`], [`e9e8db8` (docs)],
  [FR-14 Callbacks], [`3bf2991`], [`512c1ef`], [`ce69acf` (docs)],
  [FR-23 Notification retry], [`4e1b6b5`], [`80c3657`], [—],
)

== 7.2 Eight Hard Cases (Brief §2.7) — All Passing
#table(
  columns: (0.3fr, 1.45fr, 1.5fr, 1.05fr, 0.4fr),
  [\#], [Scenario], [Test File], [Verified Outcome], [Status],
  [HC1], [Duplicate submission (same key)], [`tests/hard/hc1_idempotency.py`], [1 payment, 1 charge (4 tests)], [PASS],
  [HC2], [ElectroCo 12 s timeout], [`tests/hard/hc2_timeout_unknown.py`], [`UNKNOWN`, hold kept], [PASS],
  [HC3], [AquaCo refuses with error], [`tests/hard/hc3_aquaco_refusal.py`], [`FAILED→REFUNDED`, SMS sent], [PASS],
  [HC4], [2 concurrent payments, 1× funds], [`tests/hard/hc4_concurrency.py`], [1 succeeds, 1 `REJECTED`, ≥ 0], [PASS],
  [HC5], [SMS provider down on complete], [`tests/hard/hc5_sms_outage.py`], [`COMPLETED`, push `SENT`, SMS `UNDELIVERED`], [PASS],
  [HC6], [Duplicate TopUpNet callback], [`tests/hard/hc6_dup_callback.py`], [Completes once, 2nd ignored], [PASS],
  [HC7], [Settlement lists `Failed` as paid], [`tests/hard/hc7_reconciliation.py`], [`OPEN` `STATUS_MISMATCH`], [PASS],
  [HC8], [Add new biller (NetCo)], [`tests/hard/hc8_add_biller.py`], [Auto-discovered, tiered fee], [PASS],
)

== 7.3 Test Suite and Coverage (`--cov-fail-under=70`)
Run on 2026-12-18 against PostgreSQL 16.15 (Python 3.13.17; CI runs Python 3.12 against `postgres:16-alpine`). Result: *269 passed, 0 failed* in 30.78 s, *90.85% total line coverage* (2,983 statements, 273 missed). `ruff check .` and `ruff format --check .` passed across all 149 files.

- Core domain coverage: `accounts/service.py` 94%, `accounts/api.py` 100%, `catalog/` 100%, `fees/service.py` 90%, `fees/api.py` 98%, `fraud/service.py` 98%, `fraud/api.py` 100%, `payments/service.py` 97%, `payments/states.py` 100%, `payments/api.py` 99%, `notifications/service.py` 94%, `reconciliation/service.py` 94%, `reconciliation/api.py` 100%, `integrations/service.py` 92%, `integrations/registry.py` 100%, `shared/events.py` 93%.
- Lower-coverage files are only the `main()` infinite `while running:` loops of the three CLI workers (43%–54%) and HTTP error branches inside the thin adapters (54%–69%).

= 8. Non-Functional Requirements and Live Benchmark

== 8.1 NFR-1 to NFR-6 Summary (`docs/nfr-results.md`)
#table(
  columns: (0.45fr, 0.72fr, 1.3fr, 1.6fr, 0.55fr),
  [ID], [Quality], [Target], [Evidence / Measured Result], [Status],
  [NFR-1], [Correctness], [0 double charges, 0 negative balances], [`hc1_idempotency.py` + `hc4_concurrency.py`], [PASS],
  [NFR-2], [Performance], [100 pps for 60 s, p95 < 500 ms], [`k6` 2.0.0: 28.2 full payments/s (57.9 HTTP req/s), 0.00% errors (1,960/1,960), p95 8.6 s on single laptop], [PARTIAL],
  [NFR-3], [Resilience], [Biller outage ≤ 1% impact on others], [`test_nfr.py`: ElectroCo 500 & timeout → AquaCo 100% `COMPLETED`], [PASS],
  [NFR-4], [Modifiability], [New biller = `integrations/<new>/` + cfg], [NetCo `2cc3b95` (4 new files, 0 edited) + `hc8` + v2 test], [PASS],
  [NFR-5], [Auditability], [100% money movements audited], [`test_nfr.py`: `count(ledger_entry) == count(audit_log WHERE audit_type='MONEY')`], [PASS],
  [NFR-6], [Testability], [≥ 70% line coverage in CI], [90.85% total (90%–100% on domain logic); CI gate], [PASS],
)

== 8.2 Live End-to-End Smoke Test (2026-12-18)
Executed natively via Nix against real PostgreSQL 16.15, real Redis 8.8.4 (AOF), FastAPI `app`, ElectroCo v2 mock, `notification-worker`, `reconciliation-worker`, and `payment-retry-worker`:

```text
Health check passed on attempt 3: {"status":"ok"}
E2E payment COMPLETED: id=55358769-c396-4ef4-bd2a-e7bc52640248 biller_ref=EC-TX-PL-A0E9094A2B
E2E notifications delivered via Redis Streams worker: ['SENT', 'SENT']
E2E async recon queued: id=862261cb-2a55-400f-ba88-1cb8686c2aa5 initial_status=PENDING
E2E async recon COMPLETED via Redis worker: rows=1 discrepancies=0
```

== 8.3 NFR-2 `k6` Load Test (`scripts/load_test.js`)
Target: 100 full `inquiry + payment` iterations/sec (200 HTTP req/s) for 60 s, p95 < 500 ms, error rate < 1%. The velocity limit was raised on the load DB so requests were not intentionally blocked after 5/min.

#table(
  columns: (0.85fr, 1.6fr, 0.7fr, 0.85fr, 0.75fr, 0.55fr, 0.55fr),
  [Run], [Setup], [HTTP req/s], [Payments/s], [Checks], [Errors], [p95],
  [Baseline], [4 app workers, 40 accounts, default pool (`5+10`)], [14.5 /s], [7.5 /s (437)], [91.78%], [9.63%], [56.71 s],
  [After tuning], [6 app workers, 100 accounts, `pool_size=20, max_overflow=30`], [57.9 /s], [28.2 /s (1,960)], [100.00% (5,980/5,980)], [0.00%], [8.60 s],
)

*Why a single laptop saturates at ~28 payments/s:* Each iteration runs two sequential API calls (`POST /inquiries` + `POST /payments`), each making a blocking `httpx.request` (new TCP connection per call) to ElectroCo while holding an open PostgreSQL transaction, and all 6 `app` workers, 4 mock workers, Postgres, and `k6` share one laptop CPU. Moving to `httpx.AsyncClient` with keep-alive pooling, splitting the DB transaction around the external biller HTTP call, and scaling horizontally addresses the gap to 100 pps. A Python alternative without `k6` is in `scripts/benchmark.py`.

= 9. CI/CD Pipeline and Local Deployment
Full runbook: `docs/deployment.md`. Workflow: `.github/workflows/ci.yml` (pinned to `UV_VERSION: "0.11.21"` and `PYTHON_VERSION: "3.12"`).

1. *Lint (`ubuntu-latest`):* `uv sync --frozen`, `ruff check .`, `ruff format --check .`.
2. *Test (`ubuntu-latest` + `postgres:16-alpine`):* `pytest --cov=paylink --cov-fail-under=70 --cov-report=term-missing --cov-report=xml`, uploading `coverage.xml` as an artifact.
3. *Build (`ubuntu-latest`, BuildKit, needs `lint` + `test`):* builds Docker images for `app` and all 3 mock billers (`electroco`, `aquaco`, `topupnet`) with `push: false`.
4. *Local Deploy (`self-hosted`, needs `lint`, `test`, `build`):* runs `bash scripts/deploy.sh` on push to `master` when repository variable `ENABLE_LOCAL_DEPLOY` is `"true"`, or via manual `workflow_dispatch` with `deploy_local=true`. (Gating prevents pushes from hanging indefinitely while 0 self-hosted runners are registered.)

== 9.1 Docker Compose Services (9 Total)
#table(
  columns: (1.2fr, 1.1fr, 0.45fr, 2fr),
  [Service], [Image / Build], [Port], [Role],
  [`db`], [`postgres:16-alpine`], [5432], [Primary database (26 tables, `pgdata` volume); `pg_isready` healthcheck],
  [`redis`], [`redis:7-alpine` (AOF)], [6379], [Event broker (`paylink:events`); `redis-cli ping` healthcheck],
  [`electroco` / `aquaco` / `topupnet`], [`./mocks/<name>`], [8001–8003], [Mock billers (REST v2, SOAP/XML, async REST + callback)],
  [`app`], [`paylink:latest` (`.`)], [8080], [Runs `alembic upgrade head && uvicorn`; `/health` healthcheck],
  [`notification-worker`], [`paylink:latest` (`.`)], [—], [`python -m paylink.notifications.worker` (waits for `app` healthy)],
  [`reconciliation-worker`], [`paylink:latest` (`.`)], [—], [`python -m paylink.reconciliation.worker` (waits for `app` healthy)],
  [`payment-retry-worker`], [`paylink:latest` (`.`)], [—], [`python -m paylink.payments.worker` (waits for `app` healthy)],
)

All three worker services declare both `image: paylink:${PAYLINK_IMAGE_TAG:-latest}` and `build: { context: . }` so a plain `docker compose up` from a clean clone builds locally instead of trying to pull `paylink:latest`.

== 9.2 Deploy, Health Check, and Rollback
- *`scripts/deploy.sh`:* Tags the existing `paylink:latest` as `paylink:previous` (if present), runs `docker compose build` and `docker compose up -d`, and calls `scripts/healthcheck.sh` (polls `GET http://127.0.0.1:8080/health` up to 15 times / 30 s for `{"status":"ok"}`). If the health check fails, it *automatically* calls `scripts/rollback.sh` and exits non-zero.
- *`scripts/rollback.sh`:* Re-tags `paylink:previous` → `paylink:latest`, restarts `app`, `notification-worker`, `reconciliation-worker`, and `payment-retry-worker` with `--no-build`, and re-runs `scripts/healthcheck.sh`.
- *Database rollback (manual):* Image rollback intentionally does not downgrade PostgreSQL to avoid data loss. When a failed release adds an incompatible migration, run `docker compose exec app alembic downgrade -1`.

= 10. Deployment Options Comparison
Compares our current local Docker Compose setup against two cloud options for running `app`, 3 workers, PostgreSQL 16, and Redis 7 (`docs/deployment-comparison.md`).

#table(
  columns: (0.85fr, 1.2fr, 1.25fr, 1.35fr),
  [Dimension], [Local Docker Compose], [Single Cloud VM (EC2 / Hetzner)], [Managed Containers (ECS Fargate + RDS + ElastiCache)],
  [Monthly cost], [\$0 (existing laptop & power)], [\$6–\$35 / mo (Hetzner ~\$6–\$10; AWS `t3.small`–`medium` ~\$15–\$35 + EBS)], [\$120–\$300+ / mo (Fargate ~\$40–\$80, RDS ~\$30–\$100, Redis ~\$15–\$50, ALB/NAT ~\$35–\$70)],
  [Setup & ops], [Low — 1 Compose file + deploy script; no IAM, VPC, or TLS], [Medium — SSH hardening, firewall, Caddy/Nginx TLS, cron `pg_dump`, OS patching], [Medium-High initial, Low ongoing — IaC/VPC/IAM/ECR; provider handles patching, TLS & backups],
  [Scaling], [Vertical only, laptop-bound], [Vertical (resize VM, brief downtime); ~1,000+ RPS before DB I/O caps out], [Horizontal & automatic — scale `app` on CPU/RPS and workers on Redis stream lag],
  [Availability / SLA], [None — stops on sleep, reboot, or Wi-Fi drop], [~99.5% — single host is a single point of failure], [99.9%–99.95% — multi-AZ load balancer, multi-AZ RDS failover, auto task replacement],
  [Data & backups], [Local `pgdata` volume; manual backup], [Local volume + scheduled `pg_dump` to S3/B2 (RPO = 1–24 h)], [Automated snapshots + point-in-time recovery (PITR); encrypted at rest],
  [Security], [No public HTTPS (needs tunnel for webhooks); secrets in `.env`], [Static IP + HTTPS; secrets on host (exposed if SSH compromised)], [Private subnets, KMS, Secrets Manager, CloudTrail — aligns with fintech/CBE needs],
  [Rollback], [`paylink:previous` swap (~10 s downtime)], [Pull previous tag (~10 s downtime)], [ECS circuit breaker or Cloud Run traffic split (0 s downtime)],
  [Key risks], [Laptop offline breaks CI deploy; no redundancy], [Single-VM outage; manual upgrade error; noisy-neighbor CPU], [Cost overruns (NAT, idle DBs); vendor lock-in; steeper debugging],
)

*Recommendation:* Keep *Local Docker Compose* for the course project (\$0, reproducible). For an early pilot needing public HTTPS for TopUpNet webhooks, use a *Single Cloud VM* with Caddy and encrypted `pg_dump` to S3 (< \$15/mo). For production with real customer funds, move to *Managed Containers* with multi-AZ RDS and managed Redis for PITR, zero-downtime rollbacks, and independent worker scaling. Because all configuration comes from `PAYLINK_*` env vars, migrating requires zero application code changes.

= 11. Prompt Log Summary and Lessons About AI
Full prompt log: `docs/prompt-log.md`. Tools used: OpenCode (DeepSeek V4.1 Flash), AI-assisted integration drafting, and Antigravity (Gemini 4 Neon).

#table(
  columns: (1fr, 0.7fr, 0.75fr, 0.75fr, 0.75fr, 0.95fr),
  [Scope], [Total], [Accepted], [Fixed], [Rejected], [Rejected + Fixed],
  [Phase 1 (Nov 2026)], [5], [2 (40%)], [2 (40%)], [1 (20%)], [3 (60%)],
  [Phase 2 (Dec 2026)], [13], [4 (31%)], [7 (54%)], [2 (15%)], [9 (69%)],
  [*Combined*], [*18*], [*6 (33%)*], [*9 (50%)*], [*3 (17%)*], [*12 (67%)*],
)

Brief §4.10 requires at least 5 new Phase 2 entries including at least 5 rejected or fixed; Phase 2 contains *13 new entries*, of which *9 (69%) were fixed or rejected*. Key Phase 2 catches:
- *2026-12-10 (Fixed, DeepSeek V4.1):* FR-19 velocity auto-block omitted the required `ADMIN` audit row (`BLOCK_ACCOUNT`/`VELOCITY`); fixed in `1764360`.
- *2026-12-12 (Fixed, DeepSeek V4.1):* `fees/service.py` allowed a promotion `fee_override` to *raise* the fee, and incomplete rules crashed with `TypeError` (500); fixed in `275ff1a` and `3ac0023`.
- *2026-12-18 (Fixed, AI-assisted):* `httpx` was listed as a dev-only dependency and `integrations/service.py` diverged from the logging contract; fixed in `52e9c93`.
- *2026-12-18 (Rejected, Gemini 4 Neon):* Local `uv 0.5.9 add` rewrote 1,654 lines of `uv.lock` and dropped `revision = 3` (CI pins `0.11.21`). Reverted and re-locked with `uvx --from uv==0.11.21 uv lock` (11-line diff).
- *2026-12-18 (Fixed, Gemini 4 Neon):* Naive `xadd()` inside `publish()` would emit events before commit (or on rollback). Buffered in `db.info` and flushed on `after_commit`; made consumers idempotent.
- *2026-12-18 (Fixed, Gemini 4 Neon):* Unconditional `runs-on: self-hosted` deploy job would hang on every `master` push (0 runners registered). Gated behind `vars.ENABLE_LOCAL_DEPLOY == 'true'` and `workflow_dispatch`.
- *2026-12-18 (Fixed, Gemini 4 Neon):* Draft `test_nfr.py` skipped `accounts.hold()` before `FUNDS_HELD`, and `_ReuseSession.begin()` returned `begin_nested()` instead of yielding `db`.
- *2026-12-18 (Rejected, Gemini 4 Neon):* Proposed a module-level `_HTTP_CLIENT` in `electroco/adapter.py`; grep showed `test_adapters.py` and `hc2` monkeypatch `httpx.request` directly. Reverted immediately.
- *2026-12-18 (Fixed, Gemini 4 Neon):* Deeper verification caught missing FR-13 retry worker loop, missing FR-26 raw CSV upload, missing `build: .` on Compose workers, and `QueuePool` (`5+10`) exhaustion under `k6`. Fixed all four.

*Lessons learned:* AI excelled at scaffolding uniform modules, drafting Given/When/Then stories, writing boundary tests (269 tests, 90.85% coverage), and generating CI/doc boilerplate. It repeatedly failed on (1) subtle financial/concurrency invariants (`float` piasters, promotions raising fees, missing audit rows, pre-commit event publishing, `FOR UPDATE` deadlocks), (2) environment/repo contract mismatches (dev-only `httpx`, `uv` revision, 0-runner CI hang, breaking a `monkeypatch` seam), and (3) scope creep or checking off requirements superficially before live verification. Real PostgreSQL tests, `git diff` review, and live Nix + `k6` runs caught every one of those issues.

= 12. Remaining Limitations, Endpoint Index, and Quick Start

== 12.1 Remaining Limitations
- *FR-23 retry wording:* Brief §2.6 says "retried 3 times, then marked undelivered." Our code (and `hc5_sms_outage.py`) uses `attempts >= 3` (3 total attempts: 1 initial + 2 retries), configurable via `PAYLINK_NOTIFICATION_MAX_RETRIES`.
- *NFR-2 throughput on one laptop:* Tuned `k6` reached 28.2 full inquiry+payment/s (57.9 HTTP req/s, 0.00% errors) vs. 100 pps due to blocking `httpx.request` inside the open DB transaction (see Section 8.3).
- *Commit-to-`XADD` window:* If `app` crashes between Postgres `COMMIT` and Redis `XADD`, an event can be lost; a transactional outbox table eliminates that window.
- *Docker daemon on build host:* Our NixOS host had `dockerd` inactive, so the full live stack (Postgres 16, Redis 8, `app`, mock, 3 workers, `k6`) was verified natively via Nix and `docker-compose.yml` was YAML-validated; CI's `Build` job verifies all 4 Dockerfiles (`app` + 3 mocks).
- *Agent/staff onboarding:* Only customers self-register (`POST /auth/register`). Staff are seeded via `scripts/dev_seed.py`; agents are created directly in the DB (no self-signup).
- *Deferred `Could` items:* FR-27 and FR-28.

== 12.2 Complete REST API Index (41 Operations, `GET /docs`)
- *Auth & Ops (5):* `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, `GET /health`
- *Customer — Wallet & KYC (3):* `GET /wallet`, `POST /wallet/topup`, `POST /accounts/verification-requests`
- *Customer — Bill Pay (6):* `GET /billers`, `POST /inquiries`, `POST /payments`, `GET /payments/{reference}`, `GET /payments/{reference}/history`, `GET /notifications`
- *Agent (3):* `POST /agent/topups`, `POST /agent/inquiries`, `POST /agent/payments`
- *Biller Callbacks (2):* `POST /callbacks/topupnet`, `GET /callbacks/topupnet/{reference}`
- *Support / Risk / Audit (4):* `GET /payments/{reference}/trace`, `POST /admin/accounts/{account_id}/block`, `POST /admin/accounts/{account_id}/unblock`, `GET /admin/audit-logs`
- *Admin — Catalog (5):* `GET /admin/billers`, `POST /admin/billers`, `PATCH /admin/billers/{biller_id}`, `POST /admin/billers/{biller_id}/services`, `PATCH /admin/services/{service_id}`
- *Admin — Config & KYC (6):* `GET /admin/fee-rules`, `PUT /admin/fee-rules/{service_id}`, `POST /admin/promotions`, `GET /admin/limit-policies`, `PUT /admin/limit-policies/{verification_level}`, `POST /admin/verification-requests/{request_id}/approve`
- *Admin — Ops Triggers (2):* `POST /admin/notifications/dispatch`, `POST /admin/payments/retry-unknown`
- *Reconciliation (5):* `POST /admin/reconciliation/runs`, `POST /admin/reconciliation/runs/async`, `POST /admin/reconciliation/runs/csv`, `GET /admin/reconciliation/runs/{run_id}`, `POST /admin/reconciliation/discrepancies/{discrepancy_id}/resolve`

== 12.3 Quick Start (Two Commands)
```bash
git clone https://github.com/hossamkhero/PayLink && cd PayLink
docker compose up --build
```
Swagger docs are served at `http://localhost:8080/docs` and the health check at `http://localhost:8080/health`. Seed demo users (Sara `01000000001` with 500.00 EGP, `admin@paylink.local`, `support@paylink.local`, password `paylink`) with `docker compose exec app python scripts/dev_seed.py`. To deploy locally with health check and automatic rollback, run `bash scripts/deploy.sh` (or `bash scripts/rollback.sh` to revert).
