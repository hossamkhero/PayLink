# Non-Functional Requirements — Verification & Results

This file tracks the six NFRs defined in `docs/requirements.md` §4 (brief §3.3).

| # | Quality | Target | Evidence / Check | Status |
|---|---|---|---|---|
| **NFR-1** | Correctness | 0 double charges and 0 negative balances in duplicate & concurrency tests | `tests/hard/hc1_idempotency.py`, `tests/hard/hc4_concurrency.py` | Verified in pytest |
| **NFR-2** | Performance | 100 payments/sec sustained for 60 s against mock billers (p95 < 500 ms) | `scripts/load_test.js` (`k6` 2.0.0) and `scripts/benchmark.py` — run natively via Nix (Postgres 16 + Redis 8 + 6 `uvicorn` workers + 4 ElectroCo mock workers, 100 accounts) | **Measured (see below):** 28.2 full inquiry+payment/s (57.9 HTTP req/s), **0.00% error rate** (1,960/1,960 payments `COMPLETED`), p95 8.6 s under 100 pps saturation |
| **NFR-3** | Resilience | A biller outage does not reduce success rate for other billers by > 1% | `tests/integration/test_nfr.py::test_nfr3_biller_outage_does_not_block_other_billers` (ElectroCo 500 + timeout while AquaCo stays 100% `COMPLETED`) | Verified in pytest |
| **NFR-4** | Modifiability | Adding a biller touches only `integrations/<new>/` and config | Commit `2cc3b95` (NetCo: 4 new files, 0 existing files modified), `tests/hard/hc8_add_biller.py`, `tests/unit/integrations/test_electroco_v2_isolation.py` | Verified in pytest |
| **NFR-5** | Auditability | 100% of money movements have an audit record (`count(ledger_entry) == count(audit_log where audit_type='MONEY')`) | `tests/integration/test_nfr.py::test_nfr5_every_ledger_entry_has_a_money_audit_row` | Verified in pytest |
| **NFR-6** | Testability | ≥ 70% line coverage on domain logic, measured in CI | `pytest --cov=paylink --cov-fail-under=70` in `.github/workflows/ci.yml` | **Passed — 90.85%** (2,983 stmts, 273 miss) |

## Latest Test & Coverage Summary

- **Date:** 2026-12-18 (Python 3.13.17, PostgreSQL 16.15)
- **Command:** `pytest --cov=paylink --cov-fail-under=70 --cov-report=term`
- **Result:** **269 passed, 0 failed** in 30.78 s (including all 8 hard cases `HC1`–`HC8`)
- **Total line coverage:** **90.85%** (2,983 statements, 273 missed)
  - `accounts/service.py`: 94% · `accounts/api.py`: 100%
  - `catalog/`: 100%
  - `fees/service.py`: 90% · `fees/api.py`: 98%
  - `fraud/service.py`: 98% · `fraud/api.py`: 100%
  - `payments/service.py`: 97% · `payments/states.py`: 100% · `payments/api.py`: 99%
  - `notifications/service.py`: 94% · `reconciliation/service.py`: 94% · `shared/events.py`: 93%
- **OpenAPI operations:** 41 (brief minimum: 20) · **Database tables:** 26 (brief minimum: 10)
- **Lint & format:** `ruff check .` and `ruff format --check .` passed across all 149 files.

## Live Stack E2E Smoke Test (2026-12-18)

Executed against real PostgreSQL 16.15, Redis 8.8.4 (AOF), FastAPI `app`, ElectroCo v2 mock, `notification-worker`, `reconciliation-worker`, and `payment-retry-worker`:
- `GET /health` → `200 {"status":"ok"}`
- `POST /inquiries` + `POST /payments` (ElectroCo v2, signed HMAC-SHA256, piasters) → `201 COMPLETED`
- `notification-worker` consumed `payment.completed` from Redis Stream `paylink:events` → both `SMS` and `PUSH` rows transitioned to `SENT`
- `POST /admin/reconciliation/runs/async` → `202 PENDING` → `reconciliation-worker` consumed `reconciliation.requested` → `COMPLETED` (1 row, 0 discrepancies)

## NFR-2 `k6` Benchmark Results (2026-12-18)

Target: `100` full inquiry+payment iterations/sec (`200` HTTP req/s) for `60 s`, p95 `< 500 ms`, error rate `< 1%`.

| Run | Setup | HTTP req/s | Completed payments/s | Checks passed | Error rate | HTTP p95 |
|---|---|---|---|---|---|---|
| **Baseline** | 4 app workers, 40 accounts, default SQLAlchemy pool (`5+10`) | 14.5 req/s | 7.5 /s (437 total) | 91.78% | 9.63% (pool timeout) | 56.71 s |
| **After pool tuning** | 6 app workers, 100 accounts, `pool_size=20, max_overflow=30` (`shared/db.py`) | **57.9 req/s** | **28.2 /s (1,960 total)** | **100.00% (5,980/5,980)** | **0.00%** | 8.60 s |

**Bottleneck analysis (why a single laptop saturates at ~28 full payments/s):**
1. Each iteration executes 2 API calls (`POST /inquiries` + `POST /payments`), each making a **blocking** `httpx.request` (new TCP connection per call) to ElectroCo **while holding an open PostgreSQL transaction**.
2. All 6 `uvicorn` workers, 4 mock workers, PostgreSQL 16, and `k6` share one developer laptop CPU.
3. Moving biller I/O to async `httpx.AsyncClient` with keep-alive pooling, releasing the DB transaction around the external biller HTTP call, and running behind a multi-instance deployment (see `docs/deployment-comparison.md`) addresses the gap to 100 pps.

## Running NFR-2 Load Test

```bash
# Start full stack and seed demo customer (ensure sufficient balance & disable velocity limit for load runs)
docker compose up -d
docker compose exec app python scripts/dev_seed.py

# Option A: k6
k6 run -e BASE_URL=http://localhost:8080 scripts/load_test.js

# Option B: Python benchmark (no k6 needed)
uv run python scripts/benchmark.py --url http://localhost:8080 --requests 200 --concurrency 20
```

> **Note:** On a single customer account, BR-8 (velocity limit: 5 payments / 60 s) will intentionally reject requests after the 5th unless either multiple test accounts are seeded or `PAYLINK_VELOCITY_MAX_PAYMENTS` is raised for the benchmark run.
