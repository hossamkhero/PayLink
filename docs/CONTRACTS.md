# Module contracts

Who calls whom, with what arguments. The rule in [STRUCTURE.md](STRUCTURE.md) still applies:
cross-module calls go through `service.py`, never `repo.py`. Signatures marked **proposed** need the
owner's yes before code depends on them.

## Frozen today

| Type | Where | Notes |
|---|---|---|
| `PaymentStatus`, `PaymentEvent`, `TRANSITIONS`, `IllegalTransition` | `payments/states.py` (FR-11 branch) | The life cycle in `RULES.md`; no other transitions exist |
| `BillerAdapter`, `PayRequest`, `BillerAccepted`, `BillerRefused`, `BillerTimedOut`, `BillerPending`, `BillerError` | `integrations/base.py` | Everything outside `integrations/` sees only these |
| `build_adapter(adapter_key, config, timeout_seconds)` | `integrations/registry.py` | Factory keyed by the biller's `adapter_key` |
| `Movement`, `open_wallet`, `post`, `hold`, `release`, `capture`, `balance` | `accounts/service.py` | Holds and ledger postings already work |
| `Actor`, `SYSTEM`, `record_money`, `record_admin` | `shared/audit.py` | Every money movement writes a MONEY row |
| `CurrentUserDep`, `require_role` | `shared/auth.py` | Roles: `CUSTOMER`, `AGENT`, `ADMIN`, `SUPPORT`, `RISK`, `FINANCE` |
| `submit_payment(db, holder_id, key, create_payment)` | `payments/service.py` (FR-10 branch) | One payment per `(holder, key)`, safe under a race |

## What payments needs from other modules

| Callee | Proposed signature | Owner | Used for |
|---|---|---|---|
| `catalog.service` | `get_service(db, service_id) -> BillerService` | Amira | Required fields, category, biller |
| `catalog.service` | `get_biller(db, biller_id) -> Biller` | Amira | `adapter_key`, `config`, `timeout_seconds`, `status` |
| `catalog.service` | `list_active(db) -> Sequence[Biller]` | Amira | US-06 |
| `fees.service` | `quote(db, service, amount) -> FeeQuote` | Amira | `amountDue`, `serviceFee`, `total`, `feeRuleId`, `promotionId`, `snapshot` |
| `fees.service` | `commission(db, agent, service_fee) -> Commission` | Amira | BR-7, 40% of the fee to the agent's wallet |
| `integrations` | `build_adapter(adapter_key, config, timeout_seconds)` | Youssef | One adapter per biller |
| `notifications.service` | `queue_payment_result(db, payment, status) -> Sequence[Notification]` | Hossam | SMS and push on COMPLETED and FAILED |
| `accounts.service` | `hold`, `release`, `capture` | existing | The money side of steps 5 and 7 |

`FeeQuote` should carry: `service_fee`, `total`, `fee_rule_id`, `promotion_id`, `snapshot` (everything
the payment row needs, so fees can change without breaking old payments).

`Commission` should carry: `rate`, `amount`.

## What payments exposes

| Function | Status | Notes |
|---|---|---|
| `submit_payment(db, holder_id, key, create_payment)` | FR-10, ready | The caller builds the payment; this claims the key |
| `transition(db, payment, event)` | FR-11, ready | Writes `payment_state_history` |
| `inquire(...)` | proposed | Resolves catalog + fees + adapter inquiry |
| `pay(...)` | proposed | fraud, hold, adapter, transition, capture/release |
| `search(db, reference)` | proposed | US-21 support view |

Proposed HTTP shapes (the frontend, the Hurl file and the API tests code against these):

```json
POST /inquiries
{ "billerServiceId": "uuid", "inputFields": { "meterNumber": "123" } }

201 {
  "inquiryId": "uuid",
  "amountDue": "350.00",
  "serviceFee": "2.50",
  "total": "352.50",
  "expiresAt": "2026-12-07T12:05:00Z"
}
```

```json
POST /payments
Idempotency-Key: one-tap-123
{ "inquiryId": "uuid" }

201 { "paymentId": "uuid", "reference": "PL-...", "status": "INITIATED" }
```

A duplicate with the same key returns the same `paymentId` and the current `status`, not a new
payment (US-11).

```json
GET /support/payments/{reference}

200 {
  "payment": { "...": "..." },
  "stateHistory": [ { "from": "INITIATED", "to": "FUNDS_HELD", "event": "FUNDS_HELD", "at": "..." } ],
  "billerCalls": [ { "operation": "PAY", "outcome": "ACCEPTED", "at": "..." } ],
  "notifications": [ { "channel": "SMS", "status": "SENT" } ]
}
```

Missing reference returns `404` with `{"error": {"code": "PAYMENT_NOT_FOUND", ...}}` (US-21).

## Ids, keys and callbacks

- `payment.reference` is PayLink's public id. `payment.biller_reference` is the biller's id.
- `Idempotency-Key` is scoped to the account holder, not global (US-11, BR-18).
- TopUpNet calls `POST /callbacks/topupnet` with the PayLink `reference`, a status, the biller's
  reference and an `eventId`. A repeated `eventId` is logged with `ignored_duplicate` and does not
  change the payment; an unknown reference is logged and still returns `200` (US-15).

## Reason codes

Rejections: `EXCEEDS_SINGLE_LIMIT`, `EXCEEDS_DAILY_LIMIT`, `INSUFFICIENT_FUNDS`,
`VELOCITY_BLOCKED`, `ACCOUNT_BLOCKED`.

Failures: store the biller's `raw_code` on the payment and a customer-safe `failure_reason` for the
SMS. `UNKNOWN` is never auto-refunded (BR-17).

## Hand-off checklist

| Owner | Must provide | Blocks |
|---|---|---|
| Amira | `catalog.service` and `fees.service` signatures above, plus the 3 billers and fee rules seeded | FR-8, FR-9, FR-17 |
| Youssef | Three adapters and mocks in compose: 12 s delay, refusal, duplicate callback | HC2, HC3, HC6 |
| Hossam | `notifications.service.queue_payment_result` | US-22 completion step |
| Mohamed | Payments API, fraud chain, support search, hard-case tests | HC1, HC4, demo |
| Team | `.env.example`, mock services in compose, coverage gate | Phase 2 sign-off |
