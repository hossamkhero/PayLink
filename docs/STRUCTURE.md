# Structure

PayLink is a modular monolith: one FastAPI app, one package per module (brief §3.1). The mock billers run
as their own servers.

```
PayLink/
├── src/paylink/
│   ├── main.py                 # FastAPI app; mounts every module's router
│   ├── shared/                 # db session, Money, config, audit writer, errors, auth
│   ├── accounts/               # Accounts and Wallet
│   │   ├── api.py              #   endpoints (APIRouter)
│   │   ├── service.py          #   use cases: the module's public interface
│   │   ├── models.py           #   this module's tables
│   │   └── repo.py             #   db queries
│   ├── catalog/                # Biller Catalog        (same 4 files)
│   ├── payments/               # Payment Processing    (+ states.py)
│   ├── fees/                   # Fees and Commissions
│   ├── notifications/          # Notifications
│   ├── fraud/                  # Fraud Checks
│   ├── reconciliation/         # Reconciliation
│   └── integrations/           # Biller Integration    (same 4 files, plus:)
│       ├── base.py             #   BillerAdapter interface + BillerResult
│       ├── registry.py         #   adapter_key -> adapter (each biller folder registers its own)
│       ├── electroco/          #   REST/JSON
│       ├── aquaco/             #   SOAP/XML
│       └── topupnet/           #   REST, async callback
├── mocks/                      # fake billers, each its own server + Dockerfile
│   ├── electroco/
│   ├── aquaco/
│   └── topupnet/
├── migrations/                 # Alembic
├── tests/
│   ├── unit/<module>/
│   ├── integration/            # endpoints + real database
│   └── hard/                   # one file per hard case
└── docker-compose.yml          # db + app + mocks
```

## What each module owns

| Module | Owns | Brief |
|---|---|---|
| `shared/` | Database session, `Money`, config, audit writer, error format, login and `current_user` | — |
| `accounts/` | Customers, agents, staff, verification, limits, blocks, wallets, ledger, holds, top-ups | Accounts and Wallet |
| `catalog/` | Billers, services, required input fields, min and max amounts, active or disabled | Biller Catalog |
| `payments/` | Inquiry, the payment life cycle, idempotency, running the steps in §2.2, support search | Payment Processing |
| `integrations/` | One adapter per biller, timeouts, retries, callbacks, call and callback logs | Biller Integration |
| `fees/` | Fee rules (fixed, percentage, tiered, promotion), agent commission | Fees and Commissions |
| `notifications/` | SMS and push messages, templates, retry | Notifications |
| `fraud/` | Single limit, daily limit, velocity and block checks, as a chain of rules | Fraud Checks |
| `reconciliation/` | Settlement files, matching, discrepancy report | Reconciliation |

## Rules between modules

- A module calls another only through its `service.py`. Never import another module's `repo.py`.
- Reading another module's models for a foreign key or a join is fine; writing its tables is not.
- Only `integrations/<biller>/` knows a biller's protocol. Everything else sees `BillerAdapter` (NFR-4).
- Each module's router is already mounted in `main.py`, so you don't need to edit it.
