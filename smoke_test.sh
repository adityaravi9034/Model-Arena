#!/usr/bin/env bash
# End-to-end smoke test runner.
# - Brings up the docker-compose stack (postgres, redis, minio, mlflow, backend, celery-worker)
# - Builds the modelarena-sandbox image (needed by the celery worker for grading)
# - Runs smoke_test.py against the live API
#
# Usage:
#   bash smoke_test.sh
#
# Re-runnable. Tears down nothing — leaves the stack up so you can poke around.

set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"

echo "════════════════════════════════════════════════════════════"
echo "  ModelArena smoke test"
echo "  Project root: $ROOT"
echo "════════════════════════════════════════════════════════════"

# Pick docker compose command (v2 plugin vs legacy)
if docker compose version >/dev/null 2>&1; then
  DC="docker compose"
elif command -v docker-compose >/dev/null 2>&1; then
  DC="docker-compose"
else
  echo "ERROR: docker compose not found. Install Docker Desktop or the compose plugin."
  exit 2
fi
echo "Using: $DC"

# ── 1. Build sandbox image (needed by celery worker for Docker-in-Docker grading)
echo
echo "→ Building modelarena-sandbox image..."
docker build -t modelarena-sandbox -f backend/sandbox/Dockerfile.sandbox backend/sandbox/
echo "  ✓ sandbox image built"

# ── 2. Bring up the stack
echo
echo "→ Bringing up docker-compose stack..."
$DC up -d --build postgres redis minio mlflow backend celery-worker
echo "  ✓ stack up"

# ── 3. Wait for backend health
echo
echo "→ Waiting for backend at http://localhost:8000 ..."
for i in {1..60}; do
  if curl -fsS http://localhost:8000/ >/dev/null 2>&1; then
    echo "  ✓ backend healthy (after ${i}×2s)"
    break
  fi
  sleep 2
  if [ "$i" = "60" ]; then
    echo "  ✗ backend never came up. Logs:"
    $DC logs --tail=80 backend
    exit 3
  fi
done

# ── 4. Make sure celery-worker is up too
echo
echo "→ Celery worker status:"
$DC ps celery-worker
$DC logs --tail=20 celery-worker || true

# ── 5. Ensure python3 + requests on host
echo
echo "→ Ensuring 'requests' is available for the python smoke test..."
if ! python3 -c "import requests" 2>/dev/null; then
  echo "  installing requests (user-level)..."
  python3 -m pip install --user --quiet requests
fi
echo "  ✓ requests available"

# ── 6. Run the smoke test
echo
echo "→ Running smoke_test.py against http://localhost:8000 ..."
python3 smoke_test.py

echo
echo "════════════════════════════════════════════════════════════"
echo "  Smoke test finished. Stack is still running."
echo "  Tear down with:  $DC down"
echo "════════════════════════════════════════════════════════════"
