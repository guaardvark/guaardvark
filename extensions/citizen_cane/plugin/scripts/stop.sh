#!/usr/bin/env bash
# Stop the Citizen Cane sidecar on this port, and only that one. A render that is running is cut off; the next start runs it again, and a job cut off twice is listed as interrupted.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

PID=""
[[ -f "$PID_FILE" ]] && PID="$(cat "$PID_FILE")"
if [[ -z "$PID" ]] || ! is_cane "$PID"; then
    # The pid file is gone or stale: ask whatever answers on this port who it is. Another sidecar on this machine (another port, another copy of the pack) is never this script's to stop.
    PID="$(health_pid || true)"
fi
if [[ -z "$PID" ]] || ! is_cane "$PID"; then
    echo "citizen-cane not running"
    rm -f "$PID_FILE"
    exit 0
fi
# The running job is a child of the service and leads a process group of its own (its workers, its ffmpeg). End that group first, so nothing of it outlives the service.
for JOB in $(pgrep -P "$PID" -f -- "-m cane\.job_run" || true); do
    kill -TERM -- "-$JOB" 2>/dev/null || true
done
kill "$PID" 2>/dev/null || true
for _ in $(seq 1 20); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 0.5
done
kill -0 "$PID" 2>/dev/null && kill -9 "$PID" || true
rm -f "$PID_FILE"
echo "citizen-cane stopped (pid $PID)"
