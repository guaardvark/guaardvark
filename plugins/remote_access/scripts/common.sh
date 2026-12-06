# Shared by start.sh, stop.sh and install.sh.
REMOTE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
# The install this plugin sits in: its Python environment, its .env (the machine key) and its backend.
export GUAARDVARK_ROOT="${GUAARDVARK_ROOT:-$(cd "$REMOTE_ROOT/../.." && pwd -P)}"
ADMIN_PORT="${GUAARDVARK_REMOTE_ADMIN_PORT:-8212}"
PROXY_PORT="${GUAARDVARK_REMOTE_PROXY_PORT:-8211}"
LOOPBACK_PORT="${GUAARDVARK_REMOTE_LOOPBACK_PORT:-8213}"
DATA_DIR="${GUAARDVARK_REMOTE_DATA:-$REMOTE_ROOT/data}"
PID_FILE="$GUAARDVARK_ROOT/pids/remote_access.pid"
LOG_FILE="$GUAARDVARK_ROOT/logs/remote_access.log"
# The backend's port as this install runs it: the environment, else the one recorded in .env, else 5000.
if [[ -z "${GUAARDVARK_REMOTE_BACKEND_URL:-}" ]]; then
    backend_port="${FLASK_PORT:-}"
    if [[ -z "$backend_port" && -f "$GUAARDVARK_ROOT/.env" ]]; then
        backend_port="$(sed -n 's/^\(export \)\{0,1\}FLASK_PORT=//p' "$GUAARDVARK_ROOT/.env" | tail -n 1 | tr -d "\"' ")"
    fi
    export GUAARDVARK_REMOTE_BACKEND_URL="http://127.0.0.1:${backend_port:-5000}"
fi
# The service needs aiohttp, which Guaardvark's own environment has.
if [[ -x "$GUAARDVARK_ROOT/backend/venv/bin/python" ]]; then
    PY="$GUAARDVARK_ROOT/backend/venv/bin/python"
else
    PY="${GUAARDVARK_REMOTE_PYTHON:-python3}"
fi

# A pid file can outlive its process and the number be reused; only a pid running this service counts.
is_remote() {
    local cmd
    cmd="$(tr '\0' ' ' 2>/dev/null < "/proc/$1/cmdline")" || return 1
    [[ "$cmd" == *"-m gvremote.server"* ]]
}
