#!/bin/bash
# scripts/lib/venv_pins.sh — offline probe for the ML-stack pins that torch
# installs keep knocking loose. Sourced by start.sh and heal_backend_venv.sh.
#
# Both scripts used to run `pip install --no-deps --force-reinstall numpy… setuptools…`
# unconditionally after every torch step. --force-reinstall consults the index even
# when nothing would change, so on a flaky link a no-op re-pin failed with pip's
# misleading "ResolutionImpossible: numpy… vs (constraint) numpy…" naming the same spec twice
# (client box, 2026-08-31). Probe first; re-pin only what is actually wrong.

# The pins themselves. requirements.txt carries the same numpy line; setuptools is
# re-asserted here because the PyTorch index only serves 78.1.0 and llama-index
# needs >=80.9.0 (see backend/constraints.txt for why it is not a constraint).
GV_ML_PINS=('numpy>=2.1,<2.6' 'setuptools>=80.9.0,<81')

# venv_pins_violated <venv-python> [spec...]
#   Prints the specs whose installed version does not satisfy them, one per line,
#   and returns 0. Prints nothing and returns 1 when every spec already holds.
#   A missing package counts as a violation. No network.
venv_pins_violated() {
    local py="$1"; shift
    if [ ! -x "$py" ]; then
        printf '%s\n' "$@"
        return 0
    fi
    "$py" - "$@" <<'EOF'
import sys
from importlib.metadata import PackageNotFoundError, version

try:
    from packaging.requirements import Requirement
except ImportError:
    try:
        from pip._vendor.packaging.requirements import Requirement
    except ImportError:
        print("\n".join(sys.argv[1:]))
        sys.exit(0)

bad = []
for spec in sys.argv[1:]:
    req = Requirement(spec)
    try:
        installed = version(req.name)
    except PackageNotFoundError:
        bad.append(spec)
        continue
    if not req.specifier.contains(installed, prereleases=True):
        bad.append(spec)

print("\n".join(bad))
sys.exit(0 if bad else 1)
EOF
}

# venv_opencv_misaligned <venv-python> <constraints-file>
#   The opencv distributions share one cv2/ directory, and pip only moves the
#   ones a resolve happens to touch: after the pinned version changes, an
#   install that has two of them ends up with one at the new version and the
#   other's metadata at the old one. When any installed opencv distribution is
#   off the version the constraints file pins, prints name==version for EVERY
#   installed one (they are reinstalled together so the files agree) and
#   returns 0. Prints nothing and returns 1 when they all match, none is
#   installed, or the file pins none. No network.
venv_opencv_misaligned() {
    local py="$1" constraints="$2"
    [ -x "$py" ] && [ -f "$constraints" ] || return 1
    "$py" - "$constraints" <<'EOF'
import sys
from importlib.metadata import PackageNotFoundError, version

try:
    from packaging.requirements import Requirement
except ImportError:
    try:
        from pip._vendor.packaging.requirements import Requirement
    except ImportError:
        sys.exit(1)

pins = {}
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.split("#", 1)[0].strip()
    if not line.startswith("opencv-"):
        continue
    req = Requirement(line)
    exact = [s.version for s in req.specifier if s.operator == "=="]
    # A pin may carry an environment marker (one version per platform).
    if exact and (req.marker is None or req.marker.evaluate()):
        pins[req.name] = exact[0]

installed = {}
for name in pins:
    try:
        installed[name] = version(name)
    except PackageNotFoundError:
        pass

if any(installed[name] != pins[name] for name in installed):
    # opencv-python last: it is the declared distribution, and the last one
    # installed owns the shared files.
    for name in sorted(installed, key=lambda n: n == "opencv-python"):
        print(f"{name}=={pins[name]}")
    sys.exit(0)
sys.exit(1)
EOF
}
