# Demo video runbook

Phase 2 deliverable item 9: an **8-minute video** that shows a bill being paid through a mock
biller, a failed payment being refunded, and the pipeline deploying. It is not an FR; this file is
the recording script and the checklist behind it.

## Before recording

```bash
docker compose up -d
docker compose exec app python scripts/dev_seed.py
```

Sara is `01000000001` / `paylink`, with 500.00 EGP available. Admin is `admin@paylink.local`,
support is `support@paylink.local`, same password.

The happy path is also scripted in [`pay-a-bill.hurl`](pay-a-bill.hurl), including the idempotent
replay and the admin trace. The refusal scene needs AquaCo's mock mode; the deploy scene uses the same
scripts as CI (`scripts/deploy.sh`, `scripts/healthcheck.sh`, `scripts/rollback.sh`).

## 8-minute timeline

| Time | Scene | What proves it |
|---|---|---|
| 0:00–0:30 | `docker compose up`, `/health`, login as Sara | The stack starts and the customer is identified |
| 0:30–1:30 | `POST /inquiries` for ElectroCo meter `123` | 350.00 due, 2.50 fee, 352.50 total, short-lived inquiry id (US-09) |
| 1:30–3:00 | `POST /payments` with `Idempotency-Key`, then repeat the same request | One payment, one hold, then `COMPLETED`; the retry returns the same id (US-10, US-11, HC1) |
| 3:00–4:00 | Wallet after payment | 147.50 available, 0.00 held; fee and biller payable posted (US-10) |
| 4:00–5:00 | AquaCo refuses a payment (`AQUACO_MODE=refuse docker compose up -d aquaco`) | `SENT_TO_BILLER → FAILED → REFUNDED`, hold back to available, readable SMS reason (US-13, HC3) |
| 5:00–6:00 | Support searches the failed payment by reference | Payment, state history, biller request/response and notification log in one trace (US-21) |
| 6:00–7:30 | `bash scripts/deploy.sh`, then `bash scripts/rollback.sh` (or the gated CI deploy job) | Lint/test/build already green; deploy tags the previous image, health-checks the new one and rolls back on failure |
| 7:30–8:00 | Close on the ledger and the audit trail | Every movement has an audit row (BR-19) |

## What must be true before recording (all verified on `master`)

- [x] FR-8 inquiry endpoint works against the ElectroCo mock.
- [x] FR-9 pay path holds, calls the biller and completes.
- [x] AquaCo refusal maps to `BillerRefused` and releases the hold.
- [x] The support trace endpoint returns the biller and notification logs.
- [x] The mock billers are in `docker-compose.yml`.
- [x] The pipeline deploys locally, with a health check and rollback step.
- [x] `manual/pay-a-bill.hurl` runs all the way through.

## Recording notes

- Record the API, not a UI: Swagger at `http://localhost:8080/docs` or the Hurl output.
- Keep one terminal for the app, one for requests and one for the pipeline.
- Reset the database before a take if a previous run changed Sara's balance.
- Do not show secrets or the real `.env`.
