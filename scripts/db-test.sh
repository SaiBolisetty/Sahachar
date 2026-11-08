#!/usr/bin/env bash
# Applies every migration in supabase/migrations to a throwaway Postgres 16 + pgvector
# container, runs supabase/tests/smoke_test.sql against it, then removes the container.
# Needs Docker. Works from Git Bash on Windows, and from Linux/macOS.
set -euo pipefail
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "$0")/.." && (pwd -W 2>/dev/null || pwd))"
NAME="${PG_TEST_CONTAINER:-aib-pg-test}"
IMAGE="${PG_TEST_IMAGE:-pgvector/pgvector:pg16}"

cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT
cleanup

docker run -d --name "$NAME" -e POSTGRES_PASSWORD=pg "$IMAGE" >/dev/null
for _ in $(seq 1 60); do
  if docker exec "$NAME" psql -U postgres -tAc 'select 1' >/dev/null 2>&1; then break; fi
  sleep 1
done
sleep 2  # the official image restarts once after init; make sure it is the real server
docker exec "$NAME" psql -U postgres -tAc 'select 1' >/dev/null

for f in "$ROOT"/supabase/migrations/*.sql; do
  echo "== applying $(basename "$f")"
  docker cp "$f" "$NAME:/tmp/$(basename "$f")"
  docker exec "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -q -f "/tmp/$(basename "$f")"
done

echo "== running smoke test"
docker cp "$ROOT/supabase/tests/smoke_test.sql" "$NAME:/tmp/smoke_test.sql"
docker exec "$NAME" psql -U postgres -v ON_ERROR_STOP=1 -f /tmp/smoke_test.sql
echo "== OK: migrations apply cleanly and the smoke test passed"
