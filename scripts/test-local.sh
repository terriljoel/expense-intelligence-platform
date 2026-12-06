#!/usr/bin/env bash
# macOS/Linux equivalent of scripts/test-local.cmd: run the CI checks locally
# against a throwaway PostgreSQL 16 container.
# Usage (from anywhere):  conda activate expense-intelligence && bash scripts/test-local.sh
set -euo pipefail

TEST_CONTAINER="expense-intelligence-ci"
export DATABASE_URL="postgresql+psycopg://expense_test:expense_test@localhost:54329/expense_test"
export OCR_PROVIDER="tesseract"
export RECEIPT_STORAGE_PROVIDER="local"
export PRODUCT_AGENT_ENABLED="false"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Docker Desktop installs its CLI here; it is not always on PATH.
if ! command -v docker >/dev/null 2>&1 && [ -x "$HOME/.docker/bin/docker" ]; then
  export PATH="$HOME/.docker/bin:$PATH"
fi
if ! docker info >/dev/null 2>&1; then
  echo "ERROR: Start Docker Desktop and wait until the engine is running." >&2
  exit 1
fi
if ! python -c "import alembic, fastapi, pytest" >/dev/null 2>&1; then
  echo "ERROR: Activate the project Python environment (conda activate expense-intelligence)." >&2
  exit 1
fi

cleanup() { docker rm -f "$TEST_CONTAINER" >/dev/null 2>&1 || true; }
trap cleanup EXIT

cleanup
docker run --name "$TEST_CONTAINER" \
  -e POSTGRES_DB=expense_test -e POSTGRES_USER=expense_test -e POSTGRES_PASSWORD=expense_test \
  -p 54329:5432 -d postgres:16-alpine >/dev/null

echo "Waiting for PostgreSQL..."
for _ in $(seq 1 30); do
  if docker exec "$TEST_CONTAINER" pg_isready -U expense_test -d expense_test >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 1
done
if [ "${ready:-0}" != 1 ]; then
  echo "ERROR: PostgreSQL did not become ready." >&2
  exit 1
fi

cd "$ROOT/apps/api"
python -m alembic upgrade head
python -m app.db.seed
python -m ruff check .
python -m pytest -q
python -m alembic current --check-heads

cd "$ROOT"
docker build --file apps/api/Dockerfile --tag expense-intelligence:test .

echo "All local checks passed."
