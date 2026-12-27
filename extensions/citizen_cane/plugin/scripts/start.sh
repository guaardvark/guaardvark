#!/usr/bin/env bash
# Start the Citizen Cane sidecar: pid file, log, port check, health wait.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
mkdir -p "$PID_DIR" "$LOG_DIR"

if [[ -f "$PID_FILE" ]] && is_cane "$(cat "$PID_FILE")"; then
    echo "citizen-cane already running (pid $(cat "$PID_FILE"))"
    exit 0
fi
if [[ ! -x "$PY" ]] || ! "$PY" -c "$RENDER_IMPORTS" 2>/dev/null; then
    echo "ERROR: the render dependencies are not installed. Press Install on Guaardvark's Plugins page, or run: bash $CANE_ROOT/plugin/scripts/install.sh" >&2
    exit 1
fi
# Asked of the system rather than read from a tool's output, so it works where ss is absent.
if ! "$PY" -c 'import socket, sys; s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((sys.argv[1], int(sys.argv[2])))' "$HOST" "$PORT" 2>/dev/null; then
    echo "ERROR: port $PORT on $HOST is already in use (CANE_PORT picks another)" >&2
    exit 1
fi

cd "$CANE_ROOT"
CANE_HOST="$HOST" CANE_PORT="$PORT" nohup "$PY" -m cane.server >> "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"

CODE=""
for _ in $(seq 1 60); do
    CODE="$(health_code || true)"
    if [[ "$CODE" == "200" ]]; then
        echo "citizen-cane up on $HOST:$PORT (pid $(cat "$PID_FILE"))"
        exit 0
    fi
    # 503 is the service saying ffmpeg or ffprobe is missing; waiting longer does not change that.
    [[ "$CODE" == "503" ]] && break
    kill -0 "$(cat "$PID_FILE")" 2>/dev/null || break
    sleep 0.5
done
if [[ "$CODE" == "503" ]]; then
    echo "ERROR: citizen-cane started but cannot render: ffmpeg or ffprobe was not found. Install ffmpeg, or set CANE_FFMPEG and CANE_FFPROBE, then start again." >&2
else
    echo "ERROR: citizen-cane did not become healthy; see $LOG_FILE" >&2
fi
# Nothing half-started is left behind on the port.
if is_cane "$(cat "$PID_FILE")"; then kill "$(cat "$PID_FILE")" 2>/dev/null || true; fi
rm -f "$PID_FILE"
exit 1
