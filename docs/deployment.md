# Local Deployment, CI/CD & Rollback Runbook

## Pipeline Overview (`.github/workflows/ci.yml`)

Every pull request and every push to `master` runs three gated stages on `ubuntu-latest`:

1. **Lint:** `uv sync --frozen`, `ruff check .`, `ruff format --check .`.
2. **Test:** Starts a `postgres:16-alpine` service container and runs `pytest --cov=paylink --cov-fail-under=70 --cov-report=term-missing --cov-report=xml`, uploading `coverage.xml` as a build artifact.
3. **Build:** Depends on `lint` and `test`. Builds the Docker images for `app` and all three mock billers (`electroco`, `aquaco`, `topupnet`) using BuildKit (`push: false`).
4. **Local Deploy:** Depends on `lint`, `test`, and `build`. Runs on `self-hosted` when:
   - a commit is pushed to `master` **and** repository variable `ENABLE_LOCAL_DEPLOY` is set to `true`, **or**
   - the workflow is triggered manually via **Actions → CI → Run workflow** with `deploy_local = true`.

*(Gating with `ENABLE_LOCAL_DEPLOY` prevents pushes to `master` from hanging indefinitely when no team laptop is online as a self-hosted runner.)*

## Services Started by `docker-compose.yml`

| Service | Image / Build | Port | Role |
|---|---|---|---|
| `db` | `postgres:16-alpine` | `5432` | Primary database (26 tables, persistent `pgdata` volume) |
| `redis` | `redis:7-alpine` (AOF) | `6379` | Event broker (`paylink:events` Redis Stream) |
| `electroco` | `./mocks/electroco` | `8001` | Mock electricity biller (REST v2, HMAC-SHA256, piasters) |
| `aquaco` | `./mocks/aquaco` | `8002` | Mock water biller (SOAP/XML) |
| `topupnet` | `./mocks/topupnet` | `8003` | Mock mobile top-up biller (REST async + callback) |
| `app` | `paylink:latest` (`.`) | `8080` | Runs `alembic upgrade head`, then serves FastAPI |
| `notification-worker` | `paylink:latest` | — | Consumes `payment.*` events, queues & retries SMS/push |
| `reconciliation-worker` | `paylink:latest` | — | Consumes `reconciliation.requested` events |
| `payment-retry-worker` | `paylink:latest` | — | Re-queries due `UNKNOWN` payments (+1/+5/+15 min, FR-13) |

## Deploying on a Team Laptop

```bash
cp .env.example .env   # once; customize if needed
bash scripts/deploy.sh
```

What `scripts/deploy.sh` does:
1. If `paylink:latest` already exists locally, tags it as `paylink:previous` (rollback target).
2. Builds all images (`docker compose build`).
3. Starts/recreates the full stack (`docker compose up -d`).
4. Runs `scripts/healthcheck.sh`, polling `GET http://127.0.0.1:8080/health` up to 15 times (30 s total) for `{"status":"ok"}`.
5. If the health check fails, automatically runs `scripts/rollback.sh` and exits non-zero.

## Connecting a GitHub Self-Hosted Runner (Optional Auto-Deploy)

1. In GitHub: **Settings → Actions → Runners → New self-hosted runner** (Linux/macOS/Windows with Docker installed).
2. Follow the register & start commands on the team machine.
3. In GitHub: **Settings → Secrets and variables → Actions → Variables → New repository variable**: `ENABLE_LOCAL_DEPLOY` = `true`.
4. Push or merge to `master` — CI runs `lint → test → build → deploy` automatically.

## Rollback Procedure

### Automatic rollback
Triggered by `scripts/deploy.sh` whenever `scripts/healthcheck.sh` fails after startup.

### Manual rollback
If a release passes `/health` but has a runtime bug discovered shortly after deploy:

```bash
bash scripts/rollback.sh
```

What `scripts/rollback.sh` does:
1. Checks that `paylink:previous` exists locally.
2. Re-tags `paylink:previous` → `paylink:latest`.
3. Restarts `app`, `notification-worker`, `reconciliation-worker`, and `payment-retry-worker` with `--no-build`.
4. Re-runs `scripts/healthcheck.sh` to verify recovery.

### Rolling back a database migration (if needed)
Image rollback does **not** automatically downgrade PostgreSQL (to avoid accidental data loss). If the failed release introduced a schema migration that breaks the previous image:

```bash
# Inspect current revision first
docker compose exec app alembic current
# Step back one revision (or pass an explicit revision id)
docker compose exec app alembic downgrade -1
```

If no `paylink:previous` image is available (e.g., fresh host):

```bash
git checkout <last-known-good-sha>
PAYLINK_IMAGE_TAG=latest docker compose up -d --build
bash scripts/healthcheck.sh
```
