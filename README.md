# PayLink

Bill-payment and wallet backend for Egyptian utility bills: electricity, water, mobile top-up, internet.

Customers top up a digital wallet and pay bills through it; PayLink charges a service fee and pays commission to agents. The system's core obligation is correctness with money — every balance change is a ledger entry, and balances are derived, never overwritten.


## Tech stack

- Python 3 + FastAPI
- PostgreSQL 16
- Docker + docker compose
- GitHub Actions

## Quick start

```bash
git clone https://github.com/hossamkhero/PayLink && cd paylink
docker compose up
```

The app starts at http://localhost:8080. At Phase 1 it serves only GET /health, which returns {"status": "ok"}.

## Phase 2 work split

*Temporary: remove this section when Phase 2 is done.*

Read [AGENTS.md](AGENTS.md) first. The base layer (login, ledger, holds, audit, errors, `BillerAdapter`) is
already built, so everyone starts from the same ground.

| Who | Modules | Stories (FR) | Hard-case tests |
|---|---|---|---|
| **Mohamed** | `payments/`, `fraud/` | US-09 inquiry (FR-8), US-10 pay (FR-9), US-11 idempotency (FR-10), US-12 state machine (FR-11), US-14 timeout and retries (FR-13), US-21 support search (FR-20), US-19 limits (FR-18), US-20 velocity (FR-19) | HC1, HC2, HC3, HC4, HC6 |
| **Youssef** | `integrations/`, `mocks/` | US-16 three billers (FR-15), US-15 callback endpoint (FR-14). Three mock servers with Dockerfiles in compose, each able to time out, refuse, and send a callback twice on purpose | — |
| **Amira** | `catalog/`, `fees/` | US-06 browse billers (FR-7), US-07 manage billers (FR-6), US-17 fees (FR-16), US-18 commission amount (FR-17) | — |
| **Hossam** | `notifications/`, `reconciliation/` | US-22 SMS and push (FR-22), US-23 retry (FR-23), US-25 reconciliation (FR-26), US-08 new biller (NFR-4) | HC5, HC7, HC8 |
| **Unassigned** | `accounts/` endpoints | US-01 register (FR-1), US-02 verify (FR-2), US-03 balance and history (FR-3), US-04 top-up (FR-4), US-24 audit (FR-25) | — |

**Hand-offs**
- Mohamed writes the HC2, HC3 and HC6 tests against Youssef's mocks, so the mocks' failure modes come
  first.
- Payments calls catalog and fees only through their `service.py`. Agree on those function signatures
  early, with a stub, so nobody waits.
- The brief needs red → green → cleanup commits for at least 3 features (FR-5 and FR-12 are already
  done that way). Do the same for fees (Amira), the state machine (Mohamed), and notification retry
  (Hossam).

## Repository layout

See [docs/STRUCTURE.md](docs/STRUCTURE.md) for the folders and what each module owns.

Money columns are DECIMAL(12,2) EGP in the database; conversion to piasters happens only inside the ElectroCo adapter.
