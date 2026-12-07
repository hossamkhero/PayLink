# Testing

We build PayLink test-first. This file says how, and what every test has to keep in mind.

## The loop

1. **Red:** write one failing test, taken from a user story's acceptance criterion in
   [requirements.md](requirements.md) §3. Commit it.
2. **Green:** write the smallest code that makes it pass. Commit it.
3. **Cleanup:** tidy the code with the test still green. Commit it if anything changed.

The brief grades the commit history for this on at least 3 features, so keep the three commits separate
there. [CONTRIBUTING.md](../CONTRIBUTING.md) has the commit format.

## The checklist

These are the quality targets from brief §3.3 (NFR-1 to NFR-6 in [requirements.md](requirements.md) §4).
Before you call a test done, go down the list and ask whether your code touches the row.

| Quality | Target | Ask yourself |
|---|---|---|
| Correctness | Zero double charges and zero negative balances in the concurrency and duplicate tests | Can this run twice, or at the same moment as itself? Does a test show the second run charges nothing? |
| Performance | 100 payments per second sustained for 1 minute against the mock billers | Does this add a slow call, a lock held across a biller call, or a query per row? |
| Resilience | A biller outage does not stop payments to other billers | If this biller hangs or returns 500, do payments to the other billers still go through? |
| Modifiability | Adding a biller touches only the Biller Integration module and configuration | Did I write `if biller == ...` outside `integrations/`? |
| Auditability | 100% of money movements have an audit record with who, when and why | Does every ledger entry I post get an audit row, and does a test check it? |
| Testability | At least 70% line coverage on domain logic, measured in CI | Is the logic in `service.py` or the models, where a unit test reaches it without HTTP? |

## Where tests go

| Folder | What | Hits |
|---|---|---|
| `tests/unit/<module>/` | Domain logic of one module | Services and models, no HTTP |
| `tests/integration/` | Endpoints with a real database | The FastAPI app through `TestClient` |
| `tests/hard/` | One file per hard case, named as in [requirements.md](requirements.md) §6 (`hc1_idempotency.py` …) | Whatever the case needs, end to end |

Each hard case (brief §2.7) has exactly one file in `tests/hard/`. A hard case is a specific acceptance
criterion of a story, so its test asserts the outcome the brief requires, word for word.

## Running

Tests that use the `db` or `client` fixture need Postgres. The fixtures create the `paylink_test`
database, rebuild its schema with the real migrations on every run, and roll back each test's work.

```bash
docker compose up -d db             # once; or point PAYLINK_TEST_DATABASE_URL at your own Postgres
uv run pytest                       # everything
uv run pytest tests/unit/fees       # one module
uv run pytest --cov=paylink         # with coverage, the way CI runs it
```

To try the running app by hand (Swagger or Hurl, with demo users), see
[manual/README.md](../manual/README.md).
