#!/usr/bin/env bash
# Start the Remote Access service (phone proxy and the at-the-machine page): pid file, log, port check, health wait.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$(dirname "$PID_FILE")" "$(dirname "$LOG_FILE")"

if [[ -f "$PID_FILE" ]] && is_remote "$(cat "$PID_FILE")"; then
    echo "remote-access already running (pid $(cat "$PID_FILE"))"
    exit 0
fi
for port in "$ADMIN_PORT" "$PROXY_PORT" "$LOOPBACK_PORT"; do
    if command -v ss >/dev/null && ss -tln "sport = :$port" | grep -q ":$port"; then
        echo "ERROR: port $port already in use" >&2
        exit 1
    fi
done
if ! "$PY" -c "import aiohttp" 2>/dev/null; then
    echo "ERROR: $PY has no aiohttp. Remote Access runs on Guaardvark's own Python environment (backend/venv); start Guaardvark once to create it." >&2
    exit 1
fi

# The log is appended to for as long as the service runs; one over 5 MB is set aside at the next start.
if [[ -f "$LOG_FILE" ]] && (( $(stat -c %s "$LOG_FILE" 2>/dev/null || echo 0) > 5242880 )); then
    mv -f "$LOG_FILE" "$LOG_FILE.1"
fi

cd "$REMOTE_ROOT"
nohup "$PY" -m gvremote.server >> "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

for _ in $(seq 1 30); do
    if curl -fsS "http://127.0.0.1:$ADMIN_PORT/health" >/dev/null 2>&1; then
        echo "remote-access up: page http://127.0.0.1:$ADMIN_PORT/ , phone proxy on :$PROXY_PORT (pid $(cat "$PID_FILE"))"
        exit 0
    fi
    kill -0 "$(cat "$PID_FILE")" 2>/dev/null || break
    sleep 0.5
done
echo "ERROR: remote-access did not become healthy; see $LOG_FILE" >&2
exit 1
