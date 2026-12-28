#!/usr/bin/env bash
# Every free check, in parallel. One line per passing check; the log tail for failures.
#   scripts/check.sh           lint, types, tests
#   scripts/check.sh --full    also the frontend build and dependency audits
# Backend tests use a throwaway Postgres in Docker. No LLM calls, no cost.
set -u
FULL=""
[ "${1:-}" = "--full" ] && FULL=1
cd "$(dirname "$0")/.."
LOGS=$(mktemp -d)
DB=rag-check-pg-$$
trap 'docker rm -f "$DB" >/dev/null 2>&1; rm -rf "$LOGS"' EXIT

backend_tests() {
  docker run -d --name "$DB" -e POSTGRES_USER=rag -e POSTGRES_PASSWORD=rag \
    -p 127.0.0.1::5432 pgvector/pgvector:pg17 || return 1
  for _ in $(seq 1 30); do
    docker exec "$DB" pg_isready -h 127.0.0.1 -U rag && break
    sleep 1
  done
  local port
  port=$(docker port "$DB" 5432 | head -1 | cut -d: -f2)
  cd backend && TEST_DATABASE_URL="postgresql+psycopg://rag:rag@localhost:$port/rag_test" \
    uv run --frozen pytest -q --tb=short
}
backend_lint() { cd backend && uv run --frozen ruff check . && uv run --frozen ruff format --check .; }
backend_types() { cd backend && uv run --frozen mypy app evals; }
frontend_lint() { cd frontend && npm run lint; }
# The build rewrites .next/types, which the type check reads, so they run in sequence.
frontend_types_and_build() { cd frontend && npm run typecheck && { [ -z "$FULL" ] || npm run build; }; }
frontend_tests() { cd frontend && npm test; }
frontend_audit() { cd frontend && npm audit --omit=dev --audit-level=high; }
backend_audit() {
  cd backend && uv export --frozen --no-dev --no-hashes -q -o "$LOGS/requirements.txt" &&
    uvx pip-audit -r "$LOGS/requirements.txt" --no-deps --disable-pip
}

checks=(backend_lint backend_types backend_tests frontend_lint frontend_types_and_build frontend_tests)
[ -n "$FULL" ] && checks+=(frontend_audit backend_audit)

(cd backend && uv sync --frozen -q) || exit 1
[ -d frontend/node_modules ] || (cd frontend && npm ci --silent) || exit 1

pids=()
for check in "${checks[@]}"; do
  ("$check") >"$LOGS/$check" 2>&1 &
  pids+=($!)
done
failed=0
for i in "${!checks[@]}"; do
  if wait "${pids[$i]}"; then
    echo "ok    ${checks[$i]}"
  else
    failed=1
    echo "FAIL  ${checks[$i]}"
    tail -25 "$LOGS/${checks[$i]}"
  fi
done
exit $failed
