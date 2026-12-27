#!/usr/bin/env bash
# Create the pack's own Python environment (.venv) and install the render dependencies in it. Downloads the four pinned packages in requirements.txt from PyPI. Run by hand, by the root install.sh, or by the Install button on Guaardvark's Plugins page.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

VENV="$CANE_ROOT/.venv"
rm -f "$INSTALLED_MARK"

# An environment that runs is kept; one that does not (copied from another machine, or its Python removed) is rebuilt.
if [[ -x "$PY" ]] && "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    echo "using the environment already in $VENV ($("$PY" -c 'import platform; print("Python", platform.python_version())'))"
else
    BASE=""
    for cand in "${CANE_PYTHON:-}" python3.12 python3.13 python3.14 python3 "${GUAARDVARK_ROOT:+$GUAARDVARK_ROOT/backend/venv/bin/python}"; do
        [[ -n "$cand" ]] || continue
        if command -v "$cand" >/dev/null 2>&1 && python_fits "$cand"; then
            BASE="$cand"
            break
        fi
        [[ "$cand" == "${CANE_PYTHON:-}" ]] && echo "CANE_PYTHON ($cand) is not a Python 3.12 or newer with the venv and ensurepip modules; looking further" >&2
    done
    if [[ -n "$BASE" ]]; then
        echo "creating $VENV with $("$BASE" -c 'import sys, platform; print(sys.executable, "(Python", platform.python_version() + ")")')"
        "$BASE" -m venv --clear "$VENV"
    elif command -v uv >/dev/null 2>&1; then
        echo "no Python 3.12 or newer with venv was found; creating $VENV with uv (uv fetches Python 3.12 if it has none)"
        uv venv --clear --python 3.12 "$VENV"
    else
        cat >&2 <<MSG
ERROR: no Python 3.12 or newer that can make a virtual environment was found.
Tried: ${CANE_PYTHON:+CANE_PYTHON=$CANE_PYTHON, }python3.12, python3.13, python3.14, python3${GUAARDVARK_ROOT:+, $GUAARDVARK_ROOT/backend/venv/bin/python}, and uv.
Install one of these, then run this script again:
  - Python 3.12, 3.13 or 3.14 with its venv module (Debian and Ubuntu: sudo apt install python3-venv; macOS: brew install python@3.12)
  - uv (https://docs.astral.sh/uv/), which fetches Python 3.12 itself
Or set CANE_PYTHON to such a Python.
MSG
        exit 1
    fi
fi

# True when every line of requirements.txt (name==version) is installed in the environment at exactly that version.
pins_met() {
    "$PY" - "$CANE_ROOT/requirements.txt" <<'PYEOF' 2>/dev/null
import sys
from importlib.metadata import PackageNotFoundError, version
for line in open(sys.argv[1], encoding="utf-8"):
    name, _, pin = line.split("#")[0].strip().partition("==")
    if not name:
        continue
    try:
        if version(name) != pin:
            sys.exit(1)
    except PackageNotFoundError:
        sys.exit(1)
PYEOF
}

# An environment made by uv has no pip of its own; uv installs into it.
if "$PY" -m pip --version >/dev/null 2>&1; then
    "$PY" -m pip install --disable-pip-version-check -r "$CANE_ROOT/requirements.txt"
elif command -v uv >/dev/null 2>&1; then
    uv pip install --python "$PY" -r "$CANE_ROOT/requirements.txt"
elif pins_met; then
    # Made by uv earlier and run now where uv is not on PATH (a backend started outside a login shell): what is there is already right.
    echo "the pinned packages are already in $VENV; nothing to install"
else
    echo "ERROR: $VENV has no pip and uv was not found on PATH. Put uv on PATH, or remove $VENV, then run this script again." >&2
    exit 1
fi

# The programs the pack runs but never installs. A missing one does not stop the install: it is named here and in the sidecar's /health.
(cd "$CANE_ROOT" && "$PY" - <<'PYEOF'
import shutil
from cane import config
cfg = config.load()
for name, path, need in (("ffmpeg", cfg.ffmpeg, "needed to render"), ("ffprobe", cfg.ffprobe, "needed to render"),
                         ("melt", cfg.melt, "needed only to render a Shotcut project; it comes with Shotcut"),
                         ("shotcut", cfg.shotcut, "needed only to open a project from the page")):
    found = shutil.which(path) if path else None
    print(f"{name}: {found}" if found else f"{name}: NOT FOUND ({need}; install it, or set CANE_{name.upper()} to its path)")
PYEOF
)

"$PY" -c "$RENDER_IMPORTS"
"$PY" -c 'import platform, skia, numpy; print("python", platform.python_version(), "skia", skia.__version__, "numpy", numpy.__version__)' > "$INSTALLED_MARK"
echo "render dependencies ready"
