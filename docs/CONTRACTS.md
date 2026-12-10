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
| `check(db, payment)`, `lock_account(db, holder_id)` | `fraud/service.py` (FR-18 branch) | The refusal chain in `RULES.md`. Lock the account before inserting the payment, or the foreign-key locks deadlock |

## What payments needs from other modules

| Callee | Proposed signature | Owner | Used for |
|---|---|---|---|
| `catalog.service` | `get_service(db, service_id) -> BillerService` | Amira | Required fields, category, biller |
| `catalog.service` | `get_biller(db, biller_id) -> Biller` | Amira | `adapter_key`, `config`, `timeout_seconds`, `status` |
| `catalog.service` | `list_active(db) -> Sequence[Biller]` | Amira | US-06 |
| `fees.service` | `quote(db, service, amount) -> FeeQuote` | Amira | `amountDue`, `serviceFee`, `total`, `feeRuleId`, `promotionId`, `snapshot` |
| `fees.service` | `commission(db, agent, service_fee) -> Commission` | Amira | BR-7, 40% of the fee to the agent's wallet |
| `integrations.service` | `inquire(db, biller, input_fields, *, inquiry_id) -> BillerResult` | Youssef | Build the adapter, time the call and write `BillerCallLog` (FR-8) |
| `integrations.service` | `pay(db, biller, request, *, payment_id) -> BillerResult` | Youssef | Same for a payment call (FR-9) |
| `integrations.service` | `check_status(db, biller, reference, *, payment_id) -> BillerResult` | Youssef | Re-query an `UNKNOWN` payment (FR-13, BR-10) |
| `payments.service` | `apply_callback(db, callback_log) -> Payment` | Mohamed | Apply an already-logged callback exactly once (FR-14) |
| `notifications.service` | `queue_payment_result(db, payment, status) -> Sequence[Notification]` | Hossam | SMS and push on COMPLETED and FAILED |
| `accounts.service` | `hold`, `release`, `capture` | existing | The money side of steps 5 and 7 |

`FeeQuote` should carry: `service_fee`, `total`, `fee_rule_id`, `promotion_id`, `snapshot` (everything
the payment row needs, so fees can change without breaking old payments).

FR-8 must store that `fee_rule_id` on the inquiry row (migration 0004 added the column); the payment
copies it, so the rule that quoted the bill is the rule the payment records.

`Commission` should carry: `rate`, `amount`.

## Who writes the biller logs

`payments/` never writes `biller_call_log` or `biller_callback_log` (STRUCTURE.md). The integration
service owns both:

- `integrations.service.inquire/pay/check_status` build the adapter, apply the biller timeout, write
  one `BillerCallLog` row per attempt (request body, response body, outcome, HTTP status, duration)
  and return the typed `BillerResult`.
- The adapter result must expose the raw request and response it logged, not only the mapped reason,
  so support sees what the biller actually said (US-21).
- `POST /callbacks/topupnet` logs the callback first, then calls `payments.service.apply_callback`.
  The partial unique index on `(biller_id, dedupe_key)` where `processing_result = 'APPLIED'` is what
  makes a duplicate harmless (HC6).

`build_adapter` stays internal to `integrations/`; payments calls the service functions above.

## What payments exposes

| Function | Status | Notes |
|---|---|---|
| `submit_payment(db, holder_id, key, create_payment)` | FR-10, ready | The caller builds the payment; this claims the key |
| `pay(db, inquiry, key, actor)` | FR-10/FR-18, ready | Builds from the inquiry, runs the fraud chain, holds the total on success (`FUNDS_HELD`). A refusal returns a `REJECTED` payment with `rejection_reason`, not an HTTP error. An inquiry is paid once (`INQUIRY_ALREADY_PAID`); rejected attempts do not count. The adapter call is FR-9, still missing |
| `transition(db, payment, event)` | FR-11, ready | Locks the payment row, writes `payment_state_history` |
| `by_reference(db, reference)` | ready | US-21, raises `PAYMENT_NOT_FOUND` |
| `history(db, payment_id)` | ready | Transitions, oldest first |
| `inquiry_for(db, inquiry_id, holder_id)` | ready | Another customer's inquiry is `INQUIRY_NOT_FOUND` |
| `inquire(...)` | proposed | Resolves catalog + fees + adapter inquiry |

HTTP shapes. The first two are implemented; the inquiry is what FR-8 adds, and the JSON is snake_case
like the rest of the API:

```json
POST /inquiries
{ "biller_service_id": "uuid", "input_fields": { "meterNumber": "123" } }

201 {
  "id": "uuid",
  "amount_due": "350.00",
  "service_fee": "2.50",
  "total": "352.50",
  "expires_at": "2026-12-07T12:05:00Z"
}
```

```json
POST /payments
Idempotency-Key: one-tap-123
{ "inquiry_id": "uuid" }

201 {
  "id": "uuid",
  "reference": "PL-1A2B3C4D5E",
  "status": "FUNDS_HELD",
  "amount": "350.00",
  "service_fee": "2.50",
  "total": "352.50"
}
```

A duplicate with the same key returns the same `id` and the payment's current `status`, not a new
payment and not a second hold (US-11). No amount ever comes from the client: the inquiry already
froze it.

An inquiry is paid once. A new key for an inquiry that already has an accepted payment is
`409 INQUIRY_ALREADY_PAID` (two tabs, or a new key per tap); paying the same bill again takes a new
inquiry (A-10). Migration 0006 makes `payment.inquiry_id` unique **where `status <> 'REJECTED'`**, so this
holds under a race while a refused attempt can be followed by a retry with a new key.

A business refusal is a payment, not a bad request: `201` with `status: "REJECTED"` and the reason.
Only preconditions (unknown/foreign/expired inquiry, missing key, malformed body) are `4xx`.

```json
POST /payments
Idempotency-Key: one-tap-123
{ "inquiry_id": "uuid" }

201 {
  "id": "uuid",
  "reference": "PL-1A2B3C4D5E",
  "status": "REJECTED",
  "rejection_reason": "EXCEEDS_DAILY_LIMIT",
  "amount": "350.00",
  "service_fee": "2.50",
  "total": "352.50"
}
```

The refusal keeps its key: a replay returns the same `REJECTED` payment. A retry after a top-up must
use a new key, and the rejected attempt does not stop the inquiry being paid.

```json
GET /payments/{reference}

200 {
  "id": "uuid", "reference": "PL-...", "status": "COMPLETED",
  "amount": "350.00", "service_fee": "2.50", "total": "352.50",
  "biller_reference": "...", "created_at": "...", "updated_at": "..."
}

GET /payments/{reference}/history

200 [
  { "from_state": "INITIATED", "to_state": "FUNDS_HELD", "event": "FUNDS_HELD", "created_at": "..." }
]
```

The owner reads their own payment; `SUPPORT`, `ADMIN` and `FINANCE` read anyone's. Another customer's
reference returns `404 PAYMENT_NOT_FOUND`, so a reference does not reveal that a payment exists (US-21).

## Ids, keys and callbacks

- `payment.reference` is PayLink's public id. `payment.biller_reference` is the biller's id.
- `Idempotency-Key` is scoped to the account holder, not global (US-11, BR-18).
- TopUpNet calls `POST /callbacks/topupnet` with the PayLink `reference`, a status, the biller's
  reference and an `eventId`. A repeated `eventId` is logged with `ignored_duplicate` and does not
  change the payment; an unknown reference is logged and still returns `200` (US-15).

## Reason codes

Rejections: `EXCEEDS_SINGLE_LIMIT`, `EXCEEDS_DAILY_LIMIT`, `BELOW_MINIMUM_AMOUNT`,
`INSUFFICIENT_FUNDS`, `VELOCITY_BLOCKED`, `ACCOUNT_BLOCKED`.

Failures: store the biller's `raw_code` on the payment and a customer-safe `failure_reason` for the
SMS. `UNKNOWN` is never auto-refunded (BR-17).

## Hand-off checklist

| Owner | Must provide | Blocks |
|---|---|---|
| Amira | `catalog.service` and `fees.service` signatures above, plus the 3 billers and fee rules seeded | FR-8, FR-9, FR-17 |
| Youssef | Three adapters, the `integrations.service` call wrappers that log `BillerCallLog`, and mocks in compose: 12 s delay, refusal, duplicate callback | FR-8, FR-9, FR-13, HC2, HC3, HC6 |
| Hossam | `notifications.service.queue_payment_result` | US-22 completion step |
| Mohamed | Payments API, fraud chain, support search, hard-case tests | HC1, HC4, demo |
| Team | `.env.example`, mock services in compose, coverage gate | Phase 2 sign-off |
