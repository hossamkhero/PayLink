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

## Repository layout

See [docs/STRUCTURE.md](docs/STRUCTURE.md) for the folders and what each module owns.

Money columns are DECIMAL(12,2) EGP in the database; conversion to piasters happens only inside the ElectroCo adapter.
