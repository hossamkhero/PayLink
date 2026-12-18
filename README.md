# PayLink

Bill-payment and digital wallet backend for Egyptian utility bills (electricity, water, mobile top-up, and internet).

Customers top up an EGP wallet (simulated card or shop-agent cash-in), query live bills, and pay from the wallet. PayLink charges a configurable service fee and pays 40% commission to agents on completed agent-initiated payments. Every balance change is recorded as a balanced double-entry posting in `ledger_entry` with a 1-to-1 `MONEY` row in `audit_log`; balances (`available` and `held`) are derived, never overwritten.

## Tech Stack

- **API & Workers:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, `httpx`
- **Database:** PostgreSQL 16 (26 tables, 8 migrations)
- **Event Broker:** Redis 7 Streams (AOF) — backs `notification-worker` and `reconciliation-worker`
- **Mock Billers:** ElectroCo (REST v2, HMAC-SHA256, piasters), AquaCo (SOAP/XML), TopUpNet (async REST + callback) — plus NetCo adapter (tiered fees, HC8)
- **DevOps:** Docker Compose (9 services), GitHub Actions (`lint → test → build → deploy`)

## Quick Start (Two Commands)

```bash
git clone https://github.com/hossamkhero/PayLink && cd PayLink
docker compose up --build
```

- **API & OpenAPI docs (41 endpoints):** `http://localhost:8080/docs`
- **Health check:** `http://localhost:8080/health`

Optional — seed demo users (`01000000001` Sara with `500.00` EGP, `admin@paylink.local`, `support@paylink.local`, password `paylink`):

```bash
docker compose exec app python scripts/dev_seed.py
```

## Deploy, Health Check & Rollback

```bash
bash scripts/deploy.sh    # tags paylink:previous, builds, starts stack, checks /health, auto-rolls back on failure
bash scripts/rollback.sh  # restores paylink:previous and restarts app + all 3 workers
```

## Running Tests Locally

Requires a running PostgreSQL 16 instance (override with `PAYLINK_TEST_DATABASE_URL`):

```bash
uv run pytest --cov=paylink --cov-fail-under=70
uv run ruff check . && uv run ruff format --check .
```

## Documentation

- [docs/phase2-report.typ](docs/phase2-report.typ) — Phase 2 final report source (compiled PDF & demo video submitted externally)
- [docs/STRUCTURE.md](docs/STRUCTURE.md) — module layout and ownership boundaries
- [docs/adr/](docs/adr/) — Architecture Decision Records (style, communication, data ownership)
- [docs/architecture-quality-analysis.md](docs/architecture-quality-analysis.md) — performance, availability, modifiability
- [docs/design-patterns.md](docs/design-patterns.md) — 6 design patterns (5 required + Observer/Event Bus)
- [docs/electroco-v2-change.md](docs/electroco-v2-change.md) — ElectroCo API v2 isolation & NetCo (HC8)
- [docs/deployment.md](docs/deployment.md) & [docs/deployment-comparison.md](docs/deployment-comparison.md) — CI/CD, rollback & cloud comparison
- [docs/nfr-results.md](docs/nfr-results.md) — NFR-1..NFR-6 verification & `k6` load-test results
- [docs/prompt-log.md](docs/prompt-log.md) — AI prompt log, including the rejected and fixed Phase 2 attempts
- [manual/README.md](manual/README.md) — Swagger/Hurl walkthrough and demo runbook
- [docs/requirements.md](docs/requirements.md) & [docs/design/](docs/design/) — Phase 1 requirements & Mermaid diagrams
