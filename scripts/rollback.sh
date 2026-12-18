#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "$ROOT_DIR"

if ! docker image inspect paylink:previous >/dev/null 2>&1; then
  echo "No paylink:previous image found; cannot roll back automatically." >&2
  echo "Use: git checkout <last-good-sha> && docker compose up -d --build" >&2
  exit 1
fi

echo "==> Restoring paylink:previous -> paylink:latest..."
docker tag paylink:previous paylink:latest

echo "==> Restarting application and workers with previous image..."
PAYLINK_IMAGE_TAG=latest docker compose up -d --no-build app notification-worker reconciliation-worker payment-retry-worker

echo "==> Running post-rollback health check..."
bash "${SCRIPT_DIR}/healthcheck.sh"

echo "==> Rollback succeeded."
echo "Note: if the failed release added a destructive DB migration, run:"
echo "  docker compose exec app alembic downgrade -1"
