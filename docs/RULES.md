# Business rules

The rules every module has to agree on. When the code and this file disagree, one of them is a bug: fix
it or bring it to the team. Sources are the brief (§2.5, §2.6) and the decisions in
[requirements.md](requirements.md) §5.

Numbers live in configuration or in the admin-editable tables (`limit_policy`, `fee_rule`, `promotion`),
never as literals in code (brief §2.6, FR-24).

## Rules

| ID | Rule | Value | Owner | Source |
|---|---|---|---|---|
| BR-1 | Daily payment limit | 5,000 EGP basic, 30,000 EGP verified. Counts every payment that isn't `REJECTED`, per calendar day in `Africa/Cairo` | `fraud/` | §2.6, A-3, A-4 |
| BR-2 | Single payment amount | At least 5 EGP, at most 10,000 EGP | `fraud/` | §2.6 |
| BR-3 | Fee: electricity and water | Fixed 2.50 EGP | `fees/` | §2.6 |
| BR-4 | Fee: mobile top-up | 1.5% of the amount, at least 1 EGP | `fees/` | §2.6 |
| BR-5 | Fee: internet | 2 EGP for amounts up to and including 200 EGP, 4 EGP above | `fees/` | §2.6 |
| BR-6 | Promotion | Fee is 0 for one chosen biller between a configured start and end | `fees/` | §2.6 |
| BR-7 | Agent commission | 40% of the service fee, credited to the agent's wallet only when the payment is `COMPLETED` | `fees/`, `payments/` | §2.6 |
| BR-8 | Velocity | More than 5 payments in 60 seconds from one account blocks it for 10 minutes. Rejected payments count | `fraud/` | §2.6, A-5 |
| BR-9 | Biller timeout | 10 seconds, from the moment the request is fully sent; then the payment becomes `UNKNOWN` | `integrations/` | §2.6, A-2 |
| BR-10 | Unknown retries | Re-queried 3 times, at +1, +5 and +15 minutes, then it waits for reconciliation | `payments/` | §2.6 |
| BR-11 | Notification retry | A failed SMS or push is retried 3 times, then marked `UNDELIVERED`. Channels retry independently | `notifications/` | §2.6 |
| BR-12 | Money type | Exact decimals, never floats. `DECIMAL(12,2)` EGP everywhere; piasters exist only inside the ElectroCo adapter | `shared/` | §2.6, A-6 |
| BR-13 | Rounding | Percentage results round half up to 2 decimals. *Proposed, not yet in requirements §5* | `shared/` | — |
| BR-14 | Ledger | Every balance change is a ledger entry. Balances are computed from the ledger and never written directly | `accounts/` | FR-5 |
| BR-15 | No negative balance | `available` never goes below 0, even under concurrent payments | `accounts/` | NFR-1, HC4 |
| BR-16 | Fee timing | The fee is posted only on `COMPLETED`. Failed, rejected and refunded payments pay no fee | `payments/` | A-1 |
| BR-17 | Unknown is never refunded | Money stays held until the biller's answer or reconciliation settles it | `payments/` | §2.5, A-7 |
| BR-18 | Idempotency | The same idempotency key from the same account holder returns the first payment, even while it's in flight | `payments/` | FR-10, HC1 |
| BR-19 | Audit | Every money movement and admin action writes an audit row with who, when and why | `shared/` | FR-25, NFR-5 |

## Fraud checks

`fraud.check()` runs before any money moves and returns the first refusal. The order is deliberate:
account-level abuse explains the refusal before the amount does, and the wallet's hold stays the
authority on whether the money is there.

| Order | Check | Reason code |
|---|---|---|
| 1 | An active `account_block` | `ACCOUNT_BLOCKED` |
| 2 | More than 5 payments in the last 60 s, rejected ones included (A-5) | `VELOCITY_BLOCKED`, plus a 10-minute `VELOCITY` block |
| 3 | `total` above the single limit (A-9) | `EXCEEDS_SINGLE_LIMIT` |
| 4 | `total` below 5 EGP (BR-2) | `BELOW_MINIMUM_AMOUNT` |
| 5 | Today's non-`REJECTED` total would exceed the daily limit (A-3, A-4) | `EXCEEDS_DAILY_LIMIT` |
| 6 | The wallet cannot cover the hold | `INSUFFICIENT_FUNDS` |

A refusal is still a payment: the row is created, ends `REJECTED`, keeps its `rejection_reason` and
writes no ledger entry. The attempt stays in the table, so a replay with the same key returns the
same refusal, a retry after a top-up needs a new key, and a refused attempt does not stop the same
inquiry being paid later.

## Payment life cycle

A payment is in exactly one state. Only these transitions exist (brief §2.5, FR-11); anything else is
rejected and every applied one writes a `payment_state_history` row.

| From | Event | To |
|---|---|---|
| `INITIATED` | Fraud checks pass and the wallet has enough funds | `FUNDS_HELD` |
| `INITIATED` | A fraud check fails or funds are insufficient | `REJECTED` |
| `FUNDS_HELD` | Request sent to the biller | `SENT_TO_BILLER` |
| `SENT_TO_BILLER` | Biller confirms | `COMPLETED` |
| `SENT_TO_BILLER` | Biller refuses | `FAILED` |
| `SENT_TO_BILLER` | No answer within the timeout (BR-9) | `UNKNOWN` |
| `UNKNOWN` | Biller later confirms (callback, retry or settlement file) | `COMPLETED` |
| `UNKNOWN` | Biller later refuses, or reconciliation finds no payment | `FAILED` |
| `FAILED` | Hold released to the wallet | `REFUNDED` |

`COMPLETED`, `REJECTED` and `REFUNDED` are final. `UNKNOWN` is never refunded directly (BR-17).

## Reference case: Sara pays her electricity bill

Brief §2.2, the happy path every module is built against. Sara is a basic customer with 500.00 EGP
available and nothing paid today.

| # | Step | What happens | Module | Rules |
|---|---|---|---|---|
| 1 | Login and limits | Sara is identified; her level is basic, so her daily limit is 5,000 | `shared/auth`, `accounts/` | BR-1 |
| 2 | Bill inquiry | ElectroCo is asked for meter `123` and answers 350.00 due | `payments/`, `integrations/` | FR-8 |
| 3 | Fee and total | Fee 2.50, total 352.50 | `fees/` | BR-3 |
| 4 | Fraud checks | Daily limit, velocity and block all pass | `fraud/` | BR-1, BR-2, BR-8 |
| 5 | Hold the money | 352.50 moves from available to held: 147.50 available, 352.50 held | `accounts/` | BR-14, BR-15 |
| 6 | Call the biller | ElectroCo gets the payment with a unique reference | `integrations/` | BR-9 |
| 7 | Confirmation | ElectroCo says paid. The hold becomes a charge, 2.50 goes to fee income, 350.00 to ElectroCo's payable wallet | `payments/`, `accounts/` | BR-7, BR-16 |
| 8 | Receipt | One SMS and one push are queued | `notifications/` | FR-22 |
| 9 | Night reconciliation | ElectroCo's settlement file lists the payment; it matches, no discrepancy | `reconciliation/` | FR-26 |

**End state:** the payment is `COMPLETED`. Sara has 147.50 available and 0 held, and every ledger entry
has an audit row (BR-19).

**When a step fails**, the hard cases say what happens:

| Fails at | Situation | Hard case |
|---|---|---|
| Submit | The app sends the same payment twice | HC1 |
| 4–5 | Two payments arrive at once and the balance covers one | HC4 |
| 6 | ElectroCo takes 12 seconds | HC2 |
| 6 | AquaCo refuses with an error code | HC3 |
| 7 | TopUpNet sends the success callback twice | HC6 |
| 8 | The SMS provider is down | HC5 |
| 9 | The settlement file lists a payment PayLink has as Failed | HC7 |
