# ADR-0003: Data Ownership and Append-Only Ledger

- **Status:** Accepted
- **Date:** 2026-12-18
- **Deciders:** PayLink Engineering Team

## Context

PayLink holds customers' and agents' money in EGP and must enforce strict accounting invariants (brief §2.3, §2.6, FR-5, FR-25, NFR-1, NFR-5):
- Every balance change creates a ledger entry; balances are never overwritten directly.
- All money uses exact decimals (`DECIMAL(12,2)` EGP), never floating point.
- Two concurrent payments that exceed the wallet balance must never produce a negative balance (HC4).
- 100% of money movements and admin actions must have an audit record.

## Options Considered

### Option 1: Single PostgreSQL Database, Module-Owned Tables, Append-Only Ledger (Chosen)
- All 26 tables live in one PostgreSQL 16 database, managed by Alembic migrations (`migrations/versions/`).
- Logical ownership is enforced by convention (`docs/STRUCTURE.md`): each module owns its `models.py` and `repo.py`; another module may read a table for a join/FK (e.g., `payments` reading `notification` for support trace), but **never** writes another module's tables directly.
- Ownership map:

| Module | Owned tables |
|---|---|
| `accounts` | `account_holder`, `staff_user`, `session`, `verification_request`, `limit_policy`, `account_block`, `wallet`, `ledger_entry`, `topup` |
| `catalog` | `biller`, `biller_service` |
| `fees` | `fee_rule`, `fee_tier`, `promotion` |
| `payments` | `inquiry`, `payment`, `payment_state_history`, `payment_transition_rule`, `idempotency_record` |
| `integrations` | `biller_call_log`, `biller_callback_log` |
| `notifications` | `notification` |
| `reconciliation` | `reconciliation_run`, `settlement_row`, `discrepancy` |
| `shared` | `audit_log` |

- Wallet `available` and `held` balances are computed via `SUM(available_delta)` and `SUM(held_delta)` over `ledger_entry`. Concurrency is serialized with `SELECT ... FOR NO KEY UPDATE` on `account_holder` and `wallet` (avoiding FK `FOR KEY SHARE` deadlocks).
- Every `ledger_entry` writes a matching `audit_log` (`audit_type='MONEY'`) in the same transaction.
- **Pros:** Strong foreign-key integrity, partial unique indexes (e.g., one active payment per inquiry), atomic double-entry posting + audit logging, simple backups and Alembic rollbacks.
- **Cons:** All modules share one Postgres instance's I/O and connection pool; logical write boundaries rely on code review rather than separate DB credentials.

### Option 2: Database per Service / Schema per Module with No Cross-Module FKs
- Separate PostgreSQL databases or schemas without foreign keys between modules.
- **Pros:** Physical isolation; independent schema migrations and scaling.
- **Cons:** Breaks ACID guarantees between `payment`, `ledger_entry`, `idempotency_record`, and `audit_log`; complicates support trace and reconciliation joins.

### Option 3: Mutable `balance` Column on `wallet`
- Store `available_balance` and `held_balance` as updatable columns and run `UPDATE wallet SET available_balance = available_balance - ...`.
- **Pros:** `O(1)` balance reads without summing rows.
- **Cons:** Directly violates brief §2.3 & FR-5 ("you never overwrite a balance directly"); loses self-auditing integrity if an update bug occurs.

## Decision

Adopt **Option 1**: one PostgreSQL 16 database with strict module table ownership, canonical `DECIMAL(12,2)` EGP amounts (unit conversion to piasters happens only inside `integrations/electroco/`), and an append-only double-entry `ledger_entry` table.

## Consequences

- At very high ledger volumes (millions of entries per wallet), we can add a periodic snapshot/checkpoint table without changing the append-only ledger contract.
- `notification-worker` and `reconciliation-worker` connect to the same Postgres database via `PAYLINK_DATABASE_URL`, writing only their own tables (`notification`, and `reconciliation_run` / `settlement_row` / `discrepancy`).
