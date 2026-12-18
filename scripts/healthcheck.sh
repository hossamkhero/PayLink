#!/usr/bin/env bash
set -euo pipefail

URL="${PAYLINK_HEALTH_URL:-http://127.0.0.1:${PAYLINK_PORT:-8080}/health}"
ATTEMPTS="${HEALTH_ATTEMPTS:-15}"
SLEEP_SECONDS="${HEALTH_SLEEP_SECONDS:-2}"

for i in $(seq 1 "$ATTEMPTS"); do
  if body="$(curl -fsS --max-time 3 "$URL" 2>/dev/null)"; then
    if echo "$body" | grep -q '"status":"ok"'; then
      echo "Health check passed on attempt ${i}: ${body}"
      exit 0
    fi
  fi
  echo "Waiting for ${URL} (${i}/${ATTEMPTS})..."
  sleep "$SLEEP_SECONDS"
done

echo "Health check failed after ${ATTEMPTS} attempts: ${URL}" >&2
exit 1
