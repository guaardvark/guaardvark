#!/usr/bin/env bash
# Start a built backend image (and optionally the web image) with no GPU and
# check that it works before anyone pulls it:
#
#   - the database migrations apply to an empty pgvector database;
#   - the API starts and /api/health answers with the image's own version;
#   - /api/health/db reports the database at the migration head;
#   - the tracked data defaults are seeded onto the data volume;
#   - `guaardvark --help` runs inside the container;
#   - the web image serves the app and passes /api/ through to the backend.
#
# Usage:
#   docker/smoke_test.sh BACKEND_IMAGE [WEB_IMAGE]
#   docker/smoke_test.sh guaardvark/guaardvark:edge guaardvark/guaardvark-web:edge
#
# The images must already be on this machine (they are never pulled); the
# Postgres and Redis images are pulled if missing. Everything runs on a private
# Docker network with no published ports, so it does not clash with an install
# on the same machine, and every container, volume and network it creates is
# removed on exit. SMOKE_TIMEOUT (seconds, default 300) bounds each wait.
#
# .github/workflows/docker.yml runs this on every image before it is pushed.

set -euo pipefail

BACKEND_IMAGE="${1:-}"
WEB_IMAGE="${2:-}"
TIMEOUT="${SMOKE_TIMEOUT:-300}"
PG_IMAGE="${SMOKE_PG_IMAGE:-pgvector/pgvector:pg16}"
REDIS_IMAGE="${SMOKE_REDIS_IMAGE:-redis:7-alpine}"

if [ -z "$BACKEND_IMAGE" ]; then
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
fi

for image in "$BACKEND_IMAGE" ${WEB_IMAGE:+"$WEB_IMAGE"}; do
    if ! docker image inspect "$image" > /dev/null 2>&1; then
        echo "smoke: $image is not on this machine (build or pull it first)" >&2
        exit 2
    fi
done

RUN_ID="gvsmoke-$(date +%s)-$$"
NET="$RUN_ID"
PG="$RUN_ID-postgres"
REDIS="$RUN_ID-redis"
BACKEND="$RUN_ID-backend"
WEB="$RUN_ID-web"
PG_VOLUME="$RUN_ID-pgdata"
DATA_VOLUME="$RUN_ID-data"
PASSWORD="smoke-$RANDOM$RANDOM"
FAILED=0

pass() { echo "smoke: PASS  $*"; }
fail() { echo "smoke: FAIL  $*" >&2; FAILED=1; }

cleanup() {
    status=$?
    if [ "$FAILED" = 1 ] || [ "$status" != 0 ]; then
        for c in "$BACKEND" "$WEB"; do
            if docker container inspect "$c" > /dev/null 2>&1; then
                echo "---- last log lines of $c ----" >&2
                docker logs --tail 80 "$c" 2>&1 | sed 's/^/  /' >&2 || true
            fi
        done
    fi
    docker rm -f "$WEB" "$BACKEND" "$REDIS" "$PG" > /dev/null 2>&1 || true
    docker volume rm "$PG_VOLUME" "$DATA_VOLUME" > /dev/null 2>&1 || true
    docker network rm "$NET" > /dev/null 2>&1 || true
}
trap cleanup EXIT

# Waits until the command succeeds; gives up after $TIMEOUT seconds or when
# the named container stops.
wait_for() {
    local what="$1" container="$2"; shift 2
    local start=$SECONDS
    until "$@" > /dev/null 2>&1; do
        if [ "$(docker container inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" != "true" ]; then
            fail "$what: $container stopped"
            return 1
        fi
        if [ $((SECONDS - start)) -ge "$TIMEOUT" ]; then
            fail "$what: no answer within ${TIMEOUT}s"
            return 1
        fi
        sleep 3
    done
    echo "smoke: $what after $((SECONDS - start))s"
}

backend_env=(
    -e GUAARDVARK_ROOT=/app
    -e "DATABASE_URL=postgresql://guaardvark:$PASSWORD@postgres:5432/guaardvark"
    -e "REDIS_URL=redis://:$PASSWORD@redis:6379/0"
    -e "CELERY_BROKER_URL=redis://:$PASSWORD@redis:6379/0"
    -e "CELERY_RESULT_BACKEND=redis://:$PASSWORD@redis:6379/0"
    # No Ollama here: the backend must start without one.
    -e OLLAMA_BASE_URL=http://ollama:11434
    -e OLLAMA_HOST=http://ollama:11434
    -e GUAARDVARK_OLLAMA_EXTERNAL=1
    -e GUAARDVARK_DOCKER=1
    -e FLASK_PORT=5000
    -e HF_HUB_DISABLE_TELEMETRY=1
    -e DO_NOT_TRACK=1
    -e ORT_DISABLE_TELEMETRY=1
    -e PIP_DISABLE_PIP_VERSION_CHECK=1
    -v "$DATA_VOLUME:/app/data"
)

echo "smoke: backend $BACKEND_IMAGE${WEB_IMAGE:+, web $WEB_IMAGE} (run $RUN_ID)"
docker network create "$NET" > /dev/null

docker run -d --name "$PG" --network "$NET" --network-alias postgres \
    -e POSTGRES_USER=guaardvark -e "POSTGRES_PASSWORD=$PASSWORD" -e POSTGRES_DB=guaardvark \
    -v "$PG_VOLUME:/var/lib/postgresql/data" "$PG_IMAGE" > /dev/null
docker run -d --name "$REDIS" --network "$NET" --network-alias redis \
    "$REDIS_IMAGE" redis-server --requirepass "$PASSWORD" > /dev/null
wait_for "postgres ready" "$PG" docker exec "$PG" pg_isready -U guaardvark -d guaardvark

# 1. Migrations, on their own so a failure is reported as one. The entrypoint
#    seeds the data volume on the way in, as it does at every start.
if migrate_log="$(docker run --rm --network "$NET" "${backend_env[@]}" "$BACKEND_IMAGE" \
        sh -c 'cd /app && flask db upgrade' 2>&1)"; then
    pass "flask db upgrade on an empty database"
else
    echo "$migrate_log" | tail -n 40 >&2
    fail "flask db upgrade exited non-zero"
    exit 1
fi

# 2. The API, as compose starts it but without the Celery workers.
docker run -d --name "$BACKEND" --network "$NET" --network-alias backend \
    "${backend_env[@]}" "$BACKEND_IMAGE" \
    python -m flask run --host 0.0.0.0 --port 5000 > /dev/null
wait_for "API answering" "$BACKEND" docker exec "$BACKEND" curl -fsS http://127.0.0.1:5000/api/health || exit 1

health="$(docker exec "$BACKEND" curl -fsS http://127.0.0.1:5000/api/health)"
image_version="$(docker exec "$BACKEND" cat /app/VERSION | tr -d '[:space:]')"
echo "smoke: /api/health $health"
if echo "$health" | grep -q '"status": *"ok"' \
        && echo "$health" | grep -q "\"version\": *\"$image_version\""; then
    pass "/api/health ok, version $image_version"
else
    fail "/api/health is not ok or does not report version $image_version"
fi

db_health="$(docker exec "$BACKEND" curl -sS http://127.0.0.1:5000/api/health/db || true)"
echo "smoke: /api/health/db $db_health"
if echo "$db_health" | grep -q '"status": *"ok"'; then
    pass "database at the migration head"
else
    fail "/api/health/db is not ok"
fi

# 3. Data defaults: every file the image ships under /app/.data-dist is on the
#    volume, and the seed record lists it.
if docker exec -i "$BACKEND" python - <<'PY'
import json, os, sys
dist, live = "/app/.data-dist", "/app/data"
if not os.path.isdir(dist):
    sys.exit("no /app/.data-dist in this image")
shipped = sorted(
    os.path.relpath(os.path.join(d, f), dist)
    for d, _, files in os.walk(dist) for f in files
)
missing = [p for p in shipped if not os.path.isfile(os.path.join(live, p))]
try:
    recorded = json.load(open(os.path.join(live, ".seeded-defaults.json")))["files"]
except Exception as exc:
    sys.exit(f"no seed record: {exc}")
unrecorded = [p for p in shipped if p not in recorded]
if missing or unrecorded or not shipped:
    sys.exit(f"{len(shipped)} shipped, missing {missing[:10]}, unrecorded {unrecorded[:10]}")
print(f"smoke: {len(shipped)} default data files seeded")
PY
then
    pass "data defaults seeded"
else
    fail "data defaults not seeded"
fi

# 4. The CLI.
if help_text="$(docker exec "$BACKEND" guaardvark --help 2>&1)" && echo "$help_text" | grep -qi 'usage'; then
    pass "guaardvark --help"
else
    fail "guaardvark --help: ${help_text:-no output}"
fi

# 5. The web image: the app page, and /api/ through its proxy.
if [ -n "$WEB_IMAGE" ]; then
    docker run -d --name "$WEB" --network "$NET" "$WEB_IMAGE" > /dev/null
    if wait_for "web answering" "$WEB" docker exec "$WEB" wget -q -O /dev/null http://127.0.0.1:5173/; then
        page="$(docker exec "$WEB" wget -q -O - http://127.0.0.1:5173/)"
        if echo "$page" | grep -q '<div id="root"' && echo "$page" | grep -q '/assets/index-'; then
            pass "web serves the app page"
        else
            fail "web page has no app root or bundle"
        fi
        proxied="$(docker exec "$WEB" wget -q -O - http://127.0.0.1:5173/api/health || true)"
        if echo "$proxied" | grep -q '"status": *"ok"'; then
            pass "web passes /api/ to the backend"
        else
            fail "web /api/health through the proxy: ${proxied:-no answer}"
        fi
    fi
fi

if [ "$FAILED" = 1 ]; then
    echo "smoke: FAILED" >&2
    exit 1
fi
echo "smoke: all checks passed"
