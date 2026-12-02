#!/bin/bash
# plugins/video_editor/scripts/setup_venv.sh
# Provision the video_editor isolated venv from requirements.txt.
set -u

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Guard the path we `rm -rf` against: an empty $venv (from a failed cd) would
# make `rm -rf ""` resolve to the CWD. Refuse rather than risk it.
[ -n "$PLUGIN_DIR" ] && [ -d "$PLUGIN_DIR" ] || { echo "FATAL: PLUGIN_DIR unresolved" >&2; exit 1; }
PY="${PYTHON_CMD:-python3.12}"

log() { echo "  [video_editor/setup_venv] $*"; }

# 0 when the venv imports everything the service uses. The editor runs on the
# CPU (librosa, lxml, melt, auto-editor) and never imports torch, so torch is
# neither installed nor checked here.
verify_venv() {
    local venv="$1"
    [ -x "$venv/bin/python" ] || return 1
    "$venv/bin/python" - <<'PYEOF'
import sys
try:
    import fastapi, httpx, librosa, lxml, numpy, pydantic, soundfile, uvicorn, yaml  # noqa: F401
except Exception as e:
    print(f"VERIFY_FAIL: {e!r}", file=sys.stderr)
    sys.exit(1)
print("video_editor venv OK")
PYEOF
}

venv="$PLUGIN_DIR/venv"
if verify_venv "$venv"; then
    log "venv healthy — skipping"
    exit 0
fi

log "Building venv at $venv"
rm -rf "$venv"
"$PY" -m venv "$venv" || { log "venv create failed"; exit 1; }
"$venv/bin/pip" install --upgrade pip >/dev/null 2>&1
for req in "$PLUGIN_DIR"/requirements*.txt; do
    [ -f "$req" ] || continue
    "$venv/bin/pip" install -r "$req" || { log "requirements install failed ($(basename "$req"))"; exit 1; }
done

if verify_venv "$venv"; then
    log "venv rebuilt + verified"
    exit 0
fi
log "DEGRADED: the video_editor venv does not import its requirements."
exit 1
