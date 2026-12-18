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
| `list_active`, `browse`, `get_biller`, `get_service`, `get_payable_service` | `catalog/service.py` | See "Catalog and fees, as built" below |
| `quote(db, service, amount, *, at=None) -> FeeQuote`, `commission(db, agent, service_fee) -> Commission` | `fees/service.py` | See "Catalog and fees, as built" below |

## What payments needs from other modules

| Callee | Proposed signature | Owner | Used for |
|---|---|---|---|
| `catalog.service` | `get_service(db, service_id) -> BillerService` | Amira, **ready** | Required fields, category, biller |
| `catalog.service` | `get_biller(db, biller_id) -> Biller` | Amira, **ready** | `adapter_key`, `config`, `timeout_seconds`, `status` |
| `catalog.service` | `list_active(db) -> Sequence[Biller]` | Amira, **ready** | US-06 |
| `catalog.service` | `get_payable_service(db, service_id) -> BillerService` | Amira, **ready** | Starting a new inquiry or payment: refuses a disabled biller or service |
| `fees.service` | `quote(db, service, amount) -> FeeQuote` | Amira, **ready** | `service_fee`, `total`, `fee_rule_id`, `promotion_id`, `snapshot` |
| `fees.service` | `commission(db, agent, service_fee) -> Commission` | Amira, **ready** | BR-7, 40% of the fee to the agent's wallet |
| `integrations` | `build_adapter(adapter_key, config, timeout_seconds)` | Youssef | One adapter per biller |
| `integrations.service` | `inquire(db, biller, input_fields, *, inquiry_id) -> BillerResult` | Youssef | Build the adapter, time the call and write `BillerCallLog` (FR-8) |
| `integrations.service` | `pay(db, biller, request, *, payment_id) -> BillerResult` | Youssef | Same for a payment call (FR-9) |
| `integrations.service` | `check_status(db, biller, reference, *, payment_id) -> BillerResult` | Youssef | Re-query an `UNKNOWN` payment (FR-13, BR-10) |
| `payments.service` | `apply_callback(db, callback_log) -> Payment` | Mohamed | Apply an already-logged callback exactly once (FR-14) |
| `notifications.service` | `queue_payment_result(db, payment, status) -> Sequence[Notification]` | Hossam | SMS and push on COMPLETED and FAILED |
| `accounts.service` | `hold`, `release`, `capture`, `biller_wallet` | existing | The money side of steps 5 and 7; `biller_wallet` opens a biller's payable wallet on first use |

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

## Catalog and fees, as built

- `get_biller` and `get_service` return a row in any status: a payment already in flight still needs its
  biller's `adapter_key` and `config` after an admin disables it (US-07 AC2). `get_payable_service` is the
  one to call when a **new** inquiry or payment starts. It raises `422 BILLER_DISABLED` or
  `422 SERVICE_DISABLED`, and `404 SERVICE_NOT_FOUND` for an unknown id.
- `fees.quote(db, service, amount, *, at=None)` takes the biller service row and the bill amount, and
  returns `FeeQuote(service_fee, total, fee_rule_id, promotion_id, snapshot)`. `at` is only for tests;
  it defaults to now. A running promotion replaces the rule's fee (the cheapest one wins), but only
  when it is lower: a promotion never raises a fee.
  Errors, all `422`: `INVALID_AMOUNT` (not above zero), `FEE_RULE_NOT_FOUND`, `FEE_RULE_INCOMPLETE`
  (a FIXED rule with no `fixed_amount`, a PERCENTAGE rule with no `percentage`), `FEE_TIER_NOT_FOUND`,
  `FEE_TYPE_UNKNOWN`.
- `fees.commission(db, agent, service_fee)` returns `Commission(rate, amount)`: the agent's own
  `commission_rate` if set, else `Settings.commission_rate` (40%), rounded half up. It says how much,
  never whether: **payments calls it, and credits it, only when the payment reaches `COMPLETED`**
  (US-18 AC2). Store `rate` and `amount` on the payment (`commission_rate`, `commission_amount`).
- `FeeQuote.snapshot` is JSON-safe (strings and `null`) and goes straight into the inquiry's and the
  payment's `fee_snapshot`.
- Migration 0007 seeds ElectroCo (`electroco`, fixed 2.50), AquaCo (`aquaco`, fixed 2.50) and TopUpNet
  (`topupnet`, 1.5% with a 1.00 minimum), each with one service and its fee rule. Their `config` is
  empty: whoever builds an adapter fills in what it reads, through `PATCH /admin/billers/{id}`.
  Internet (tiered, BR-5) has no biller yet.

HTTP (snake_case, like the rest of the API):

| Endpoint | Who | What |
|---|---|---|
| `GET /billers` | any login | Active billers with their active services and `required_fields` (US-06) |
| `GET /admin/billers` | `ADMIN` | Every biller and service, with `adapter_key`, `config`, `timeout_seconds`, `status` |
| `POST /admin/billers` | `ADMIN` | Add a biller, `201` (US-07) |
| `PATCH /admin/billers/{id}` | `ADMIN` | Edit or disable (`"status": "DISABLED"`); the code never changes |
| `POST /admin/billers/{id}/services` | `ADMIN` | Add a service, `201` |
| `PATCH /admin/services/{id}` | `ADMIN` | Edit or disable a service |

Every admin change writes an `ADMIN` audit row (`BILLER_CREATED`, `BILLER_UPDATED`, `BILLER_DISABLED`,
`BILLER_ENABLED`, and the `SERVICE_` versions) with `reason_code = ADMIN_CATALOG_CHANGE`, the fields
before and after, and the optional `reason` text the admin sent. An edit that changes nothing writes none.

## What payments exposes

| Function | Status | Notes |
|---|---|---|
| `submit_payment(db, holder_id, key, create_payment)` | FR-10, ready | The caller builds the payment; this claims the key |
| `pay(db, inquiry, key, actor)` | FR-10/FR-18, ready | Builds from the inquiry, runs the fraud chain, holds the total on success (`FUNDS_HELD`). A refusal returns a `REJECTED` payment with `rejection_reason`, not an HTTP error. An inquiry is paid once (`INQUIRY_ALREADY_PAID`); rejected attempts do not count. It stops at `FUNDS_HELD`; `send` calls the biller |
| `send(db, payment, *, deliver=send_to_biller)` | FR-9, ready | Only for `FUNDS_HELD` (else `409 PAYMENT_NOT_SENDABLE`). Moves to `SENT_TO_BILLER`, counts the attempt, sends the amount owed, then settles by the answer |
| `send_to_biller(db, biller, request, *, payment_id)` | temporary | Builds the adapter from the registry and calls `pay`. Replaced by `integrations.service.pay`, which also writes `BillerCallLog` |
| `transition(db, payment, event)` | FR-11, ready | Locks the payment row, writes `payment_state_history` |
| `by_reference(db, reference)` | ready | US-21, raises `PAYMENT_NOT_FOUND` |
| `history(db, payment_id)` | ready | Transitions, oldest first |
| `trace(db, reference)` | FR-20, ready | Payment + state history + biller calls/callbacks + notifications for support; reads the other modules' logs, never writes them |
| `inquiry_for(db, inquiry_id, holder_id)` | ready | Another customer's inquiry is `INQUIRY_NOT_FOUND` |
| `create_inquiry(db, holder_id, service_id, input_fields, *, ask=ask_biller)` | FR-8, ready | Validates the service's required fields, asks the biller, quotes the fee and stores the preview. `ask` is the seam for `integrations.service.inquire` |
| `ask_biller(biller, input_fields)` | temporary | Builds the adapter from the registry and calls `inquire`. Replaced by `integrations.service.inquire`, which also writes `BillerCallLog` |
| `apply_callback(db, callback_log)` | FR-14, ready | Applies a callback the endpoint already logged and claimed. Returns `CallbackOutcome(payment, note)`; settles the money and the state, writes no log |
| `complete(db, payment)` | FR-14, ready | Capture the hold into the biller's payable wallet and fee income, then `COMPLETED` |
| `refund(db, payment, reason)` | FR-14, ready | `FAILED → REFUNDED`, the hold back to available, no fee (BR-16) |

### What the biller's answer does to a payment

| Answer | State | Money |
|---|---|---|
| `BillerAccepted` | `COMPLETED` (via `complete`) | hold charged: amount to the biller's payable wallet, fee to fee income |
| `BillerRefused` | `FAILED → REFUNDED` (via `refund`) | hold released, no fee, `failure_reason` is the biller's customer-safe reason |
| `BillerPending` | stays `SENT_TO_BILLER` | hold kept; the callback settles it |
| `BillerTimedOut` / `BillerError` | `UNKNOWN` | hold kept, never refunded directly (BR-9, BR-17) |

A broken call is treated as a timeout on purpose: the request may have reached the biller, so the
safe answer is "we do not know", not a refund. `send` requires `FUNDS_HELD`, so a retry of a
payment already at the biller is a `409`, not a second charge.

`POST /payments` still answers at `FUNDS_HELD` and does not call `send` yet: no biller in the
catalog has an adapter, so every confirmation would fail with `UnknownAdapter`. The endpoint
calls `send` on the same line that would call `integrations.service.pay`, and the FR-10/HC1
tests move from "one HOLD" to "one HOLD and one CAPTURE" at the same time.

### Callback results, and who writes them

`POST /callbacks/topupnet` (integrations) does three things in order:

1. Find the payment and insert the `biller_callback_log` row with `processing_result = 'RECEIVED'`.
2. Claim the dedupe key by setting `processing_result = 'APPLIED'` inside a savepoint. The partial
   unique index on `(biller_id, dedupe_key)` makes exactly one caller win; an `IntegrityError` means
   the callback is a duplicate, so the row becomes `IGNORED_DUPLICATE` and payments is not called.
3. Call `payments.apply_callback` and write back its note:

| Note | Meaning | Log value |
|---|---|---|
| `APPLIED` | The payment moved | `APPLIED` |
| `IGNORED_UNKNOWN_REFERENCE` | No payment has that biller reference | `IGNORED_UNKNOWN_REFERENCE` |
| `IGNORED_FINAL` | The payment is already `COMPLETED`, `REFUNDED` or `REJECTED` | `IGNORED_FINAL` |
| `IGNORED_CALLBACK` | Status we do not map, or a transition the life cycle forbids | `IGNORED_CALLBACK` |

Claiming before applying is what makes HC6 safe: two duplicates cannot both call `apply_callback`,
and even if a second event id slips through, `apply_callback` sees a final payment and changes nothing.

`accounts.biller_wallet(db, biller_id)` opens a biller's payable wallet the first time a payment
completes, because adding a biller does not create one.

### Why payments builds the adapter itself, for now

This is the one place outside `integrations/` that calls `build_adapter`, and it is temporary, not a
new contract. Two rules still hold:

- **payments writes no integration table.** `ask_biller` returns the typed `BillerResult` and nothing
  else; `biller_call_log` stays `integrations/`'s to write.
- **it lives in one function, called from one place.** `create_inquiry` takes `ask` as a parameter,
  so the swap to `integrations.service.inquire` is one line and the tests can keep passing a fake.

`ask_biller` exists only because the wrapper that applies the timeout and writes the log is not
written yet. When it lands, `ask_biller` delegates to it or disappears; it must not grow a second
caller, a retry, or logging of its own.

HTTP shapes. All three are implemented, and the JSON is snake_case like the rest of the API:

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

The inquiry itself is `4xx`/`5xx` only, because there is no payment to record: a disabled biller or
service is `422 BILLER_DISABLED` / `422 SERVICE_DISABLED`, a missing required field is
`422 REQUIRED_FIELD_MISSING` with `details.fields`, a bill the biller refuses is `422 BILLER_REFUSED`
with the customer-safe reason as the message, a slow biller is `504 BILLER_TIMEOUT`, and a broken call
is `502 BILLER_UNAVAILABLE`. None of them stores an inquiry. The quote lasts
`Settings.inquiry_ttl_minutes` (10), and `pay()` refuses a stale one with `422 INQUIRY_EXPIRED`.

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

GET /payments/{reference}/trace          # SUPPORT, ADMIN, FINANCE

200 {
  "payment": { "...same as GET /payments/{reference}..." },
  "state_history": [ "...same as /history..." ],
  "biller_calls": [
    { "operation": "PAY", "outcome": "ACCEPTED", "http_status": 200, "duration_ms": 120,
      "request_body": "...", "response_body": "...", "created_at": "..." }
  ],
  "biller_callbacks": [
    { "biller_reference": "...", "external_event_id": "...", "callback_status": "SUCCESS",
      "dedupe_key": "...", "payload": {}, "processing_result": "APPLIED", "received_at": "..." }
  ],
  "notifications": [
    { "channel": "SMS", "message": "...", "status": "SENT", "attempts": 1, "last_error": null,
      "next_attempt_at": null, "sent_at": "...", "created_at": "..." }
  ]
}
```

The owner reads their own payment; `SUPPORT`, `ADMIN` and `FINANCE` read anyone's. Another customer's
reference returns `404 PAYMENT_NOT_FOUND`, so a reference does not reveal that a payment exists (US-21).
The trace with raw biller bodies is staff-only; the owner uses the payment and history endpoints.
`biller_calls` includes the inquiry call that produced the bill (linked by `inquiry_id`) and every
payment call (linked by `payment_id`).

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

## Audit actions

A rejected payment is its own record and needs no ADMIN row. The velocity block does change the
account, so it writes one (BR-19; US-20):

| Action | Reason | Actor | Entity | Details |
|---|---|---|---|---|
| `BLOCK_ACCOUNT` | `VELOCITY` | `SYSTEM` | `account_holder` | `payment_id`, `payments_in_window` |

## Hand-off checklist

| Owner | Must provide | Blocks |
|---|---|---|
| Amira | `catalog.service` and `fees.service` signatures above, plus the 3 billers and fee rules seeded | FR-8, FR-9, FR-17 |
| Youssef | Three adapters, the `integrations.service` call wrappers that log `BillerCallLog`, and mocks in compose: 12 s delay, refusal, duplicate callback | FR-8, FR-9, FR-13, HC2, HC3, HC6 |
| Hossam | `notifications.service.queue_payment_result` | US-22 completion step |
| Mohamed | Payments API, fraud chain, support search, hard-case tests | HC1, HC4, demo |
| Team | `.env.example`, mock services in compose, coverage gate | Phase 2 sign-off |
