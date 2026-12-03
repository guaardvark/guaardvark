#!/bin/bash
# Start Guaardvark Discord Bot
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$PLUGIN_ROOT/../.." && pwd)"
# shellcheck source=scripts/lib/proc_owner.sh
. "$PROJECT_ROOT/scripts/lib/proc_owner.sh"   # proc_alive
HEALTH_PORT=8200

# Load env
if [ -f "$PROJECT_ROOT/.env" ]; then
    set -a; source "$PROJECT_ROOT/.env"; set +a
fi
export GUAARDVARK_ROOT="$PROJECT_ROOT"

# Check token
if [ -z "$DISCORD_BOT_TOKEN" ]; then
    echo "Error: DISCORD_BOT_TOKEN not set"
    echo "Export it: export DISCORD_BOT_TOKEN=your_token"
    exit 1
fi

# Check if already running
PID_FILE="$PROJECT_ROOT/pids/discord_bot.pid"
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
    if pid_is_service "$OLD_PID" "-m bot"; then
        echo "Discord bot already running (PID: $OLD_PID)"
        exit 0
    fi
    rm -f "$PID_FILE"
fi

# Check port is free
if lsof -Pi :$HEALTH_PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "Error: Port $HEALTH_PORT is already in use"
    exit 1
fi

# Check backend health. 5000 is the backend's own default (start.sh); export it
# so config.yaml's ${FLASK_PORT} resolves to the same port when .env has none.
export FLASK_PORT="${FLASK_PORT:-5000}"
if ! curl -sf "http://localhost:${FLASK_PORT}/api/health" >/dev/null 2>&1; then
    echo "Warning: Backend not reachable at localhost:${FLASK_PORT} (bot will start anyway)"
fi

# The bot is a session with Discord's servers: it needs Network Access set to
# Internet. bot.py also stops itself when the mode drops while it runs.
# shellcheck source=../../../scripts/lib/network_access.sh
. "$PROJECT_ROOT/scripts/lib/network_access.sh"
if ! gv_network_allows internet; then
    echo "Error: $(gv_network_refusal "$GV_NETWORK_MODE" internet "connect to Discord")" >&2
    exit 1
fi

# Setup venv if needed
source "$PROJECT_ROOT/backend/venv/bin/activate"

# Plugin deps land in the shared backend venv; keep the project's pip
# constraints on so a plugin pass cannot move numpy/opencv off the ML stack's pins.
if [ -z "${PIP_CONSTRAINT:-}" ] && [ -f "$PROJECT_ROOT/backend/constraints.txt" ]; then
    export PIP_CONSTRAINT="$PROJECT_ROOT/backend/constraints.txt"
fi
# Install requirements
pip install -q -r "$PLUGIN_ROOT/requirements.txt" 2>/dev/null || true

# Log file
LOG_DIR="$PROJECT_ROOT/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/discord_bot.log"

echo "Starting Discord Bot..."
echo "Plugin dir: $PLUGIN_ROOT"
echo "Health port: $HEALTH_PORT"
echo "Log: $LOG_FILE"

# Start bot with PYTHONPATH set for relative imports
cd "$PLUGIN_ROOT"
PYTHONPATH="$PLUGIN_ROOT:$PYTHONPATH" python -m bot >> "$LOG_FILE" 2>&1 &

# Save PID
PID_DIR="$PROJECT_ROOT/pids"
mkdir -p "$PID_DIR"
echo $! > "$PID_DIR/discord_bot.pid"
echo "Discord Bot started (PID: $(cat $PID_DIR/discord_bot.pid))"

# Wait for health endpoint
echo "Waiting for health endpoint on port $HEALTH_PORT..."
for i in $(seq 1 30); do
    if curl -sf "http://localhost:$HEALTH_PORT/health" >/dev/null 2>&1; then
        echo "Discord Bot health endpoint ready"
        exit 0
    fi
    sleep 1
done

echo "Warning: Health endpoint not responsive after 30s (bot may still be connecting to Discord)"
exit 0
