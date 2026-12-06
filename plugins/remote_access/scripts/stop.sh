#!/usr/bin/env bash
# Stop the Remote Access service and the Tailscale daemon it runs. Paired phones stay paired.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

PID=""
[[ -f "$PID_FILE" ]] && PID="$(cat "$PID_FILE")"
if [[ -n "$PID" ]] && is_remote "$PID"; then
    kill "$PID"
    for _ in $(seq 1 40); do
        kill -0 "$PID" 2>/dev/null || break
        sleep 0.5
    done
    kill -0 "$PID" 2>/dev/null && kill -9 "$PID" || true
    echo "remote-access stopped (pid $PID)"
else
    echo "remote-access not running"
fi
rm -f "$PID_FILE"

# The service stops tailscaled on its way out; this covers a service that was killed.
TS_PID_FILE="$DATA_DIR/tailscaled.pid"
if [[ -f "$TS_PID_FILE" ]]; then
    TS_PID="$(cat "$TS_PID_FILE")"
    cmd="$(tr '\0' ' ' 2>/dev/null < "/proc/$TS_PID/cmdline" || true)"
    if [[ "$cmd" == *"tailscaled"* && "$cmd" == *"$DATA_DIR/tailscale"* ]]; then
        kill "$TS_PID" 2>/dev/null || true
    fi
    rm -f "$TS_PID_FILE"
fi
