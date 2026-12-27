# Shared by start.sh, stop.sh and install.sh.
CANE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
PORT="${CANE_PORT:-8208}"
HOST="${CANE_HOST:-127.0.0.1}"
# Inside Guaardvark the pid and log sit with every other plugin's; alone, under the ignored out/.
if [[ -n "${GUAARDVARK_ROOT:-}" ]]; then
    PID_DIR="$GUAARDVARK_ROOT/pids"; LOG_DIR="$GUAARDVARK_ROOT/logs"
else
    PID_DIR="$CANE_ROOT/out/run"; LOG_DIR="$CANE_ROOT/out/run"
fi
# One pid file and one log per port, so a second sidecar on another port neither hides nor stops the first. The usual port keeps the plain names.
if [[ "$PORT" == "8208" ]]; then RUN_NAME="citizen_cane"; else RUN_NAME="citizen_cane-$PORT"; fi
PID_FILE="$PID_DIR/$RUN_NAME.pid"
LOG_FILE="$LOG_DIR/$RUN_NAME.log"
PY="$CANE_ROOT/.venv/bin/python"
# Guaardvark's Plugins page reads this file as "installed" (plugin.json, install.installed_when).
INSTALLED_MARK="$CANE_ROOT/plugin/.installed"
RENDER_IMPORTS="import skia, uharfbuzz, numpy, jsonschema"

# A pid file can outlive its process and the number be reused; only a pid running this service counts.
is_cane() {
    local cmd
    [[ -n "${1:-}" ]] || return 1
    if [[ -r "/proc/$1/cmdline" ]]; then
        cmd="$(tr '\0' ' ' 2>/dev/null < "/proc/$1/cmdline")" || return 1
    else
        cmd="$(ps -p "$1" -o command= 2>/dev/null)" || return 1   # no /proc (macOS)
    fi
    [[ "$cmd" == *"-m cane.server"* ]]
}

# True when $1 is a Python the pinned wheels install under (3.12 or newer) that can also make a virtual environment with pip in it. Debian and Ubuntu ship python3 without ensurepip until python3-venv is installed.
python_fits() {
    "$1" -c 'import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1
}

# GET /health with the pack's own Python, so no curl is needed. Prints the status code; empty when nothing answers. The request goes straight to the sidecar: an http_proxy set for downloads must not carry it away.
health_code() {
    "$PY" - "$HOST" "$PORT" <<'PYEOF' 2>/dev/null
import sys, urllib.error, urllib.request
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    print(direct.open(f"http://{sys.argv[1]}:{sys.argv[2]}/health", timeout=3).status)
except urllib.error.HTTPError as e:
    print(e.code)
except OSError:
    pass
PYEOF
}

# The pid of the service that answers /health on this port; empty when nothing answers or it does not say.
health_pid() {
    "$PY" - "$HOST" "$PORT" <<'PYEOF' 2>/dev/null
import json, sys, urllib.error, urllib.request
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    reply = direct.open(f"http://{sys.argv[1]}:{sys.argv[2]}/health", timeout=3)
except urllib.error.HTTPError as e:
    reply = e   # 503 still carries the body
except OSError:
    sys.exit(0)
try:
    pid = json.loads(reply.read()).get("pid")
except (ValueError, AttributeError):
    sys.exit(0)
if isinstance(pid, int) and pid > 0:
    print(pid)
PYEOF
}
