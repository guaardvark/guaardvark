#!/bin/bash
# Start Guaardvark Vision Pipeline service
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$PLUGIN_ROOT/../.." && pwd)"
# shellcheck source=scripts/lib/proc_owner.sh
. "$PROJECT_ROOT/scripts/lib/proc_owner.sh"   # proc_alive
SERVICE_PORT=8201

# Load env
if [ -f "$PROJECT_ROOT/.env" ]; then
    set -a; source "$PROJECT_ROOT/.env"; set +a
fi
export GUAARDVARK_ROOT="$PROJECT_ROOT"

# Check if already running
PID_FILE="$PROJECT_ROOT/pids/vision_pipeline.pid"
# True when PID $1 is alive and its command line contains $2. A PID file
# outlives a reboot or a crash, and by then the number can belong to another
# process: one this script must neither report as the service nor signal.
pid_is_service() {
    proc_alive "$1" || return 1
    local args=""
    if [ -r "/proc/$1/cmdline" ]; then
        args=$(tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null) || args=""
    else
        args=$(ps -o args= -p "$1" 2>/dev/null) || args=""
    fi
    [ -n "$args" ] || return 0  # command line unreadable: trust the PID file
    case "$args" in *"$2"*) return 0 ;; esac
    return 1
}

if [ -f "$PID_FILE" ]; then
    OLD_PID=$(cat "$PID_FILE")
    if pid_is_service "$OLD_PID" "--port $SERVICE_PORT"; then
        echo "Vision Pipeline already running (PID: $OLD_PID)"
        exit 0
    fi
    rm -f "$PID_FILE"
fi

# Check port is free
if lsof -Pi :$SERVICE_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "Error: Port $SERVICE_PORT is already in use"
    exit 1
fi

# Activate venv
source "$PROJECT_ROOT/backend/venv/bin/activate"

# Install plugin deps into the shared backend venv under the project's pip
# constraints. Filter torch*/xformers/flash/pynvml/numpy: core owns those
# (install_pytorch.sh + backend/constraints.txt). An unconstrained pass here
# pulled opencv-python-headless 5.x and with it numpy 2.x over the ML stack's
# pin, corrupting C extensions mid-restart. Other plugin deps (fastapi,
# PyYAML...) are still installed.
if [ -z "${PIP_CONSTRAINT:-}" ] && [ -f "$PROJECT_ROOT/backend/constraints.txt" ]; then
    export PIP_CONSTRAINT="$PROJECT_ROOT/backend/constraints.txt"
fi
FILTERED_REQS="$(mktemp)"
# Match bare pins too (numpy<2.0, torch>=2.0.0) — `=`-only patterns miss `<`/`>`.
grep -v -iE '^(torch|torchvision|torchaudio|xformers|flash|pynvml|nvidia-ml-py|numpy)([<>=!~]|[[:space:]]|$)' \
    "$PLUGIN_ROOT/requirements.txt" > "$FILTERED_REQS" 2>/dev/null \
    || cp "$PLUGIN_ROOT/requirements.txt" "$FILTERED_REQS"
# Network Access (scripts/lib/network_access.sh): in Off or Local, pip below uses
# only what is installed, so a satisfied requirement passes and a missing one
# fails at once, without reaching out.
# shellcheck source=../../../scripts/lib/network_access.sh
. "$PROJECT_ROOT/scripts/lib/network_access.sh"
if ! gv_network_run pip install -q -r "$FILTERED_REQS"; then
    echo "Warning: pip could not install the Vision Pipeline requirements; checking what is already present"
    gv_network_allows internet || echo "$(gv_network_refusal "$GV_NETWORK_MODE" internet "install missing packages")"
fi
rm -f "$FILTERED_REQS"
# A missing module fails the start here, with its name, instead of a
# ModuleNotFoundError buried in the log after uvicorn has forked.
if ! python -c "import fastapi, uvicorn, PIL, numpy, yaml, requests, cv2" 2>/tmp/vision_pipeline_import_err.txt; then
    echo "Error: Vision Pipeline requirements are missing from backend/venv:"
    tail -1 /tmp/vision_pipeline_import_err.txt
    rm -f /tmp/vision_pipeline_import_err.txt
    exit 1
fi
rm -f /tmp/vision_pipeline_import_err.txt

# Log file
LOG_DIR="$PROJECT_ROOT/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/vision_pipeline.log"

# Start agent virtual display if not already running
AGENT_DISPLAY_SCRIPT="$PROJECT_ROOT/scripts/start_agent_display.sh"
if [ -x "$AGENT_DISPLAY_SCRIPT" ]; then
    if ! pgrep -f "Xvfb :99" > /dev/null 2>&1; then
        echo "Starting agent virtual display..."
        bash "$AGENT_DISPLAY_SCRIPT" start 2>&1 | tail -5
    else
        echo "Agent virtual display already running"
    fi
fi

echo "Starting Vision Pipeline..."
echo "Plugin dir: $PLUGIN_ROOT"
echo "Service port: $SERVICE_PORT"
echo "Log: $LOG_FILE"

# Start uvicorn. The camera routes and the latest frame are open, and every
# caller (chat's vision context, the camera buttons, the GPU coordinator) is
# the backend on this host, so it listens on loopback only.
# GUAARDVARK_VISION_PIPELINE_HOST=0.0.0.0 in .env opens it to the LAN
# deliberately, camera included.
BIND_HOST="${GUAARDVARK_VISION_PIPELINE_HOST:-127.0.0.1}"
cd "$PLUGIN_ROOT"
PYTHONPATH="$PLUGIN_ROOT:$PYTHONPATH" \
python -m uvicorn service.app:app --host "$BIND_HOST" --port "$SERVICE_PORT" --workers 1 \
    >> "$LOG_FILE" 2>&1 &

# Save PID
PID_DIR="$PROJECT_ROOT/pids"
mkdir -p "$PID_DIR"
echo $! > "$PID_DIR/vision_pipeline.pid"
echo "Vision Pipeline started (PID: $(cat $PID_DIR/vision_pipeline.pid))"

# Wait for health endpoint
echo "Waiting for health endpoint on port $SERVICE_PORT..."
for i in $(seq 1 30); do
    if curl -sf "http://localhost:$SERVICE_PORT/health" >/dev/null 2>&1; then
        echo "Vision Pipeline health endpoint ready"
        exit 0
    fi
    sleep 1
done

echo "Warning: Health endpoint not responsive after 30s"
exit 0
