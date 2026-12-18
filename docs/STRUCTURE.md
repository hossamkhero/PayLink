# Structure

PayLink is a modular monolith for its transactional core (`app`), with standalone workers for the
event-driven and scheduled work (brief §3.1). One package per module; the mock billers run as their
own servers.

```
PayLink/
├── src/paylink/
│   ├── main.py                 # FastAPI app; mounts every module's router
│   ├── shared/                 # db session, Money, config, audit writer, errors, auth, events
│   ├── accounts/               # Accounts and Wallet
│   │   ├── api.py              #   endpoints (APIRouter)
│   │   ├── service.py          #   use cases: the module's public interface
│   │   ├── models.py           #   this module's tables
│   │   └── repo.py             #   db queries
│   ├── catalog/                # Biller Catalog        (same 4 files)
│   ├── payments/               # Payment Processing    (+ states.py, worker.py)
│   ├── fees/                   # Fees and Commissions
│   ├── notifications/          # Notifications         (+ worker.py)
│   ├── fraud/                  # Fraud Checks
│   ├── reconciliation/         # Reconciliation        (+ worker.py)
│   └── integrations/           # Biller Integration    (same 4 files, plus:)
│       ├── base.py             #   BillerAdapter interface + BillerResult
│       ├── registry.py         #   adapter_key -> adapter (each biller folder registers its own)
│       ├── electroco/          #   REST/JSON v2 (HMAC-SHA256, piasters)
│       ├── aquaco/             #   SOAP/XML
│       ├── topupnet/           #   REST, async callback
│       └── netco/              #   REST, tiered fees (NFR-4, HC8)
├── mocks/                      # fake billers, each its own server + Dockerfile
│   ├── electroco/
│   ├── aquaco/
│   └── topupnet/
├── migrations/                 # Alembic (8 revisions; 26 tables)
├── scripts/                    # dev_seed.py, deploy.sh, rollback.sh, healthcheck.sh, load_test.js, benchmark.py
├── manual/                     # Swagger/Hurl walkthrough and demo video runbook
├── docs/                       # requirements, rules, contracts, ADRs, quality/pattern/design docs
├── tests/
│   ├── unit/<module>/
│   ├── integration/            # endpoints + real database
│   └── hard/                   # one file per hard case
├── Dockerfile
├── docker-compose.yml          # db, redis, 3 mocks, app, 3 workers (9 services)
└── .github/workflows/ci.yml    # lint, test (70% coverage), build, local deploy
```

## Runtime processes

| Process | Entry point | Role |
|---|---|---|
| `app` | `uvicorn paylink.main:app` | REST API and transactional modules. Buffers domain events in the SQLAlchemy session and publishes them to Redis Streams only after commit (`shared/events.py`). Without `PAYLINK_REDIS_URL` (unit/integration tests) events dispatch synchronously in-process. |
| `notification-worker` | `python -m paylink.notifications.worker` | Consumes `payment.completed` and `payment.failed` from the `paylink:events` stream, queues SMS/push and dispatches due deliveries with retries (FR-23). |
| `reconciliation-worker` | `python -m paylink.reconciliation.worker` | Consumes `reconciliation.requested` and runs settlement matching, writing discrepancies (FR-26). |
| `payment-retry-worker` | `python -m paylink.payments.worker` | Polls due `UNKNOWN` payments on the +1/+5/+15 minute schedule and re-queries the biller (FR-13, BR-10). |

## What each module owns

| Module | Owns | Brief |
|---|---|---|
| `shared/` | Database session, `Money`, config, audit writer, error format, login and `current_user`, event bus | — |
| `accounts/` | Customers, agents, staff, verification, limits, blocks, wallets, ledger, holds, top-ups | Accounts and Wallet |
| `catalog/` | Billers, services, required input fields, min and max amounts, active or disabled | Biller Catalog |
| `payments/` | Inquiry, the payment life cycle, idempotency, running the steps in §2.2, UNKNOWN retry schedule, support trace | Payment Processing |
| `integrations/` | One adapter per biller, timeouts, call logs, callback ingestion | Biller Integration |
| `fees/` | Fee rules (fixed, percentage, tiered, promotion), agent commission | Fees and Commissions |
| `notifications/` | SMS and push messages, templates, retry, event consumer | Notifications |
| `fraud/` | Single limit, daily limit, velocity and block checks, as a chain of rules | Fraud Checks |
| `reconciliation/` | Settlement files (JSON/CSV), matching, discrepancy report, event consumer | Reconciliation |

## Rules between modules

- A module calls another only through its `service.py`. Never import another module's `repo.py`.
- Reading another module's models for a foreign key or a join is fine; writing its tables is not.
- Only `integrations/<biller>/` knows a biller's protocol. Everything else sees `BillerAdapter` (NFR-4).
- Domain events go through `shared/events.py`; they publish only after the database transaction commits
  and consumers must be idempotent under at-least-once delivery.
- Each module's router is already mounted in `main.py`, so you don't need to edit it.
