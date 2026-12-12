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

The happy path is also scripted in [`pay-a-bill.hurl`](pay-a-bill.hurl). The failure and callback
steps need Youssef's mock modes, and the deploy step is Hossam's.

## 8-minute timeline

| Time | Scene | What proves it |
|---|---|---|
| 0:00–0:30 | `docker compose up`, `/health`, login as Sara | The stack starts and the customer is identified |
| 0:30–1:30 | `POST /inquiries` for ElectroCo meter `123` | 350.00 due, 2.50 fee, 352.50 total, short-lived inquiry id (US-09) |
| 1:30–3:00 | `POST /payments` with `Idempotency-Key`, then repeat the same request | One payment, one hold, then `COMPLETED`; the retry returns the same id (US-10, US-11, HC1) |
| 3:00–4:00 | Wallet after payment | 147.50 available, 0.00 held; fee and biller payable posted (US-10) |
| 4:00–5:00 | AquaCo refuses a payment | `SENT_TO_BILLER → FAILED → REFUNDED`, hold back to available, readable SMS reason (US-13, HC3) |
| 5:00–6:00 | Support searches the failed payment by reference | Payment, state history, biller request/response and notification log in one trace (US-21) |
| 6:00–7:30 | Push to `main`, pipeline runs, local app redeploys | Lint, tests, build, deploy (Hossam) |
| 7:30–8:00 | Close on the ledger and the audit trail | Every movement has an audit row (BR-19) |

## What must be true before recording

- [ ] FR-8 inquiry endpoint works against the ElectroCo mock.
- [ ] FR-9 pay path holds, calls the biller and completes.
- [ ] AquaCo refusal maps to `BillerRefused` and releases the hold.
- [ ] The support trace endpoint returns the biller and notification logs.
- [ ] The mock billers are in `docker-compose.yml`.
- [ ] The pipeline deploys locally, with a health check and rollback step.
- [ ] `manual/pay-a-bill.hurl` runs all the way through (it only logs in today).

## Recording notes

- Record the API, not a UI: Swagger at `http://localhost:8080/docs` or the Hurl output.
- Keep one terminal for the app, one for requests and one for the pipeline.
- Reset the database before a take if a previous run changed Sara's balance.
- Do not show secrets or the real `.env`.
