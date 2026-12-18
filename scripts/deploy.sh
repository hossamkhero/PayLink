#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "$ROOT_DIR"

echo "==> Saving previous image tag (if present) for rollback..."
if docker image inspect paylink:latest >/dev/null 2>&1; then
  docker tag paylink:latest paylink:previous
fi

echo "==> Building images..."
PAYLINK_IMAGE_TAG=latest docker compose build

echo "==> Starting full stack (db, redis, mocks, app, workers)..."
PAYLINK_IMAGE_TAG=latest docker compose up -d

echo "==> Running post-deploy health check..."
if ! bash "${SCRIPT_DIR}/healthcheck.sh"; then
  echo "!! Deploy failed health check; initiating rollback..." >&2
  bash "${SCRIPT_DIR}/rollback.sh"
  exit 1
fi

echo "==> Verifying worker containers..."
docker compose ps app notification-worker reconciliation-worker payment-retry-worker
echo "==> Deploy succeeded."
