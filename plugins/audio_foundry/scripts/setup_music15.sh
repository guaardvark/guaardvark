#!/bin/bash
# plugins/audio_foundry/scripts/setup_music15.sh
# Build plugins/audio_foundry/venv-music15/, the Python environment ACE-Step 1.5 runs in.
#
# Run by Install in Audio Studio -> Manage models (backend/services/audio_foundry_models.py),
# never at plugin start. It fetches the ACE-Step 1.5 source at the commit pinned in
# backends/acestep15_files.json and installs the exact package versions that release's
# uv.lock records (from PyPI and download.pytorch.org) with uv, itself pinned. The weights
# are a separate step of the same Install. Linux x86_64 with an NVIDIA GPU of a compute
# capability the lock's torch has kernels for, or an AMD GPU a ROCm build in the catalog
# serves: the catalog's "torch" block lists the builds and their architectures, and a card
# none serves is refused before anything is fetched (sa3_torch_build.py). The ROCm build
# installs pinned wheels (sha256 checked) in place of the lock's torch and CUDA libraries.
#
# Usage: setup_music15.sh
# Env:   PYTHON_CMD       interpreter to build with (default python3.12, the lock's Python)
#        ACESTEP15_SOURCE a mirror or local clone of the ACE-Step 1.5 repo (the pinned
#                         commit is still checked)
#        UV_BIN           an existing uv of the pinned version, instead of installing one
# Exit 0 when the environment is built and checked; non-zero with a FAILED line otherwise.
set -euo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$PLUGIN_DIR/../.." && pwd)"
# Both paths feed rm -rf below; refuse to run if either failed to resolve.
[ -n "$PLUGIN_DIR" ] && [ -d "$PLUGIN_DIR/backends" ] || { echo "FATAL: PLUGIN_DIR unresolved" >&2; exit 1; }
[ -n "$REPO_ROOT" ] && [ -d "$REPO_ROOT/backend" ] || { echo "FATAL: REPO_ROOT unresolved" >&2; exit 1; }
CATALOG="$PLUGIN_DIR/backends/acestep15_files.json"

log() { echo "  [audio_foundry/setup_music15] $*"; }
die() { log "FAILED: $*"; exit 1; }

[ "$(uname -s)" = "Linux" ] && [ "$(uname -m)" = "x86_64" ] \
    || die "ACE-Step 1.5 here needs Linux x86_64 with an NVIDIA or AMD GPU (this machine is $(uname -s) $(uname -m))"
command -v git >/dev/null 2>&1 || die "git not found"

PY="${PYTHON_CMD:-python3.12}"
command -v "$PY" >/dev/null 2>&1 || die "$PY not found (install python3.12 and python3.12-venv, or set PYTHON_CMD)"
PY="$(command -v "$PY")"

# pin <dotted.key>: one value from the catalog (a number indexes a list).
pin() {
    "$PY" - "$CATALOG" "$1" <<'PYEOF'
import json, sys
value = json.load(open(sys.argv[1], encoding="utf-8"))
for key in sys.argv[2].split("."):
    value = value[int(key)] if isinstance(value, list) else value[key]
print(value)
PYEOF
}

WANT_PY="$(pin source.python)"
HAVE_PY="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
[ "$HAVE_PY" = "$WANT_PY" ] || die "$PY is Python $HAVE_PY; the release's lock is resolved for Python $WANT_PY (set PYTHON_CMD)"

SRC_URL="${ACESTEP15_SOURCE:-$(pin source.repo)}"
TAG="$(pin source.tag)"
COMMIT="$(pin source.commit)"
UV_VERSION="$(pin source.uv)"
VENV="$PLUGIN_DIR/$(pin environment)"
MARKER="$VENV/.acestep15-source"
BUILD="$REPO_ROOT/data/cache/acestep15-build"
TORCH_BUILD="$PLUGIN_DIR/scripts/sa3_torch_build.py"
TORCH_VERSION="$(pin torch.version)"

# The cards to build for: every NVIDIA card's compute capability, else the gfx target of
# the AMD card models render on. Neither: there is no GPU this model can run on.
CAPS="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | tr -d ' ' || true)"
[ -n "$CAPS" ] || CAPS="$("$PY" "$TORCH_BUILD" cards)"
[ -n "$CAPS" ] || die "no NVIDIA driver (nvidia-smi) and no AMD GPU in the ROCm driver (/sys/class/kfd); ACE-Step 1.5 here needs an NVIDIA or AMD GPU"

# Before the multi-GB fetch: a card no listed build has kernels for is refused here, where
# every render would fail. A capability nvidia-smi cannot report: the check at the end decides.
# shellcheck disable=SC2086
REFUSAL="$("$PY" "$TORCH_BUILD" refusal "$CATALOG" "ACE-Step 1.5" $CAPS)" \
    || die "${REFUSAL:-could not check this GPU against the torch builds in the catalog}"
# shellcheck disable=SC2086
TORCH_CHANNEL="$("$PY" "$TORCH_BUILD" choose "$CATALOG" $CAPS)" \
    || die "no torch build ACE-Step 1.5 can use serves this GPU ($(echo $CAPS))"
SYNC_SKIP=()
while IFS= read -r name; do
    [ -n "$name" ] && SYNC_SKIP+=(--no-install-package "$name")
done < <("$PY" "$TORCH_BUILD" skip "$CATALOG" "$TORCH_CHANNEL")

cleanup() { rm -rf "$BUILD"; }
trap cleanup EXIT
rm -rf "$BUILD"
mkdir -p "$BUILD"

log "Fetching ACE-Step 1.5 $TAG from $SRC_URL"
git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$TAG" "$SRC_URL" "$BUILD/src" \
    || die "could not fetch $TAG from $SRC_URL"
GOT="$(git -C "$BUILD/src" rev-parse HEAD)"
[ "$GOT" = "$COMMIT" ] || die "$TAG is at $GOT, not the pinned $COMMIT; not building from it"

if [ -n "${UV_BIN:-}" ]; then
    UV="$UV_BIN"
else
    log "Installing uv $UV_VERSION into a throwaway build venv"
    "$PY" -m venv "$BUILD/tools" || die "could not create a venv with $PY (python3.12-venv missing?)"
    "$BUILD/tools/bin/pip" install --quiet --disable-pip-version-check "uv==$UV_VERSION" \
        || die "pip could not install uv $UV_VERSION"
    UV="$BUILD/tools/bin/uv"
fi
UV_HAVE="$("$UV" --version 2>/dev/null | awk '{print $2}' || true)"
[ "$UV_HAVE" = "$UV_VERSION" ] || die "uv is $UV_HAVE, not the pinned $UV_VERSION"

log "Building $VENV from the release's uv.lock with torch $TORCH_CHANNEL (torch and GPU libraries: several GB)"
rm -rf "$VENV"
# The cache lives in the build folder unless the caller names one, so the wheels do not
# stay behind in ~/.cache/uv once they are installed.
export UV_CACHE_DIR="${UV_CACHE_DIR:-$BUILD/uv-cache}"
UV_PROJECT_ENVIRONMENT="$VENV" UV_PYTHON_DOWNLOADS=never \
    "$UV" sync --project "$BUILD/src" --frozen --no-dev --no-editable --python "$PY" \
    ${SYNC_SKIP[@]+"${SYNC_SKIP[@]}"} \
    || die "uv sync of the ACE-Step 1.5 lock failed"

if [ ${#SYNC_SKIP[@]} -gt 0 ]; then
    log "Installing torch $TORCH_CHANNEL in place of the lock's (pinned wheels, sha256 checked)"
    "$PY" "$TORCH_BUILD" requirements "$CATALOG" "$TORCH_CHANNEL" > "$BUILD/torch-$TORCH_CHANNEL.txt"
    "$UV" pip install --python "$VENV/bin/python" --no-deps --require-hashes -r "$BUILD/torch-$TORCH_CHANNEL.txt" \
        || die "the torch $TORCH_CHANNEL wheels could not be installed (or a sha256 did not match)"
    # A package pinning the lock's own torch label (ace-step: torch==2.10.0+cu128) reads as
    # incompatible with the same version under this build's label; that alone is accepted.
    if ! CHECK="$("$UV" pip check --python "$VENV/bin/python" 2>&1)"; then
        echo "$CHECK"
        "$PY" "$TORCH_BUILD" check "$CATALOG" "$TORCH_CHANNEL" <<<"$CHECK" >/dev/null \
            || die "the environment's dependencies do not agree after installing torch $TORCH_CHANNEL"
        log "Accepted: the lock pins the same torch version under its own label"
    fi
fi

log "Checking the environment"
(cd "$BUILD" && HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 GRADIO_ANALYTICS_ENABLED=False \
    TORCH_WANT="$TORCH_VERSION+$TORCH_CHANNEL" TORCH_BUILD_DIR="$(dirname "$TORCH_BUILD")" \
    "$VENV/bin/python" - <<'PYEOF') || die "the built environment cannot run ACE-Step 1.5 on this GPU"
import os
import sys
import torch
import acestep.handler, acestep.inference, acestep.llm_inference  # noqa: F401
if torch.__version__ != os.environ["TORCH_WANT"]:
    raise SystemExit("torch %s is installed, not the %s whose architectures the catalog lists"
                     % (torch.__version__, os.environ["TORCH_WANT"]))
if not torch.cuda.is_available():
    raise SystemExit("torch %s reports no usable GPU" % torch.__version__)
sys.path.insert(0, os.environ["TORCH_BUILD_DIR"])
from sa3_torch_build import serves
arch_list = torch.cuda.get_arch_list()
# NVIDIA: every card. AMD: the card models render on (cuda:0); an integrated GPU beside
# it may have a target the wheels do not carry (scripts/sa3_torch_build.py).
hip = torch.version.hip is not None
for i in range(1 if hip else torch.cuda.device_count()):
    if hip:
        card = torch.cuda.get_device_properties(i).gcnArchName.split(":")[0]
        shown = card
    else:
        card = torch.cuda.get_device_capability(i)
        shown = "sm_%d%d" % card
    if not serves(arch_list, card):
        raise SystemExit("torch %s has no kernels for %s (%s); it is built for %s"
                         % (torch.__version__, shown, torch.cuda.get_device_name(i), ", ".join(arch_list)))
    print("torch", torch.__version__, "on", torch.cuda.get_device_name(i),
          shown, "built for", " ".join(arch_list))
PYEOF

# The lock's own build keeps the marker it always had, the commit alone; a build with
# wheels of its own records itself and its architectures below the commit.
if [ ${#SYNC_SKIP[@]} -gt 0 ]; then
    "$PY" "$TORCH_BUILD" marker "$CATALOG" "$TORCH_CHANNEL" > "$MARKER" || die "could not write the environment marker"
else
    echo "$COMMIT" > "$MARKER"
fi
log "Done: $VENV ($(du -sh "$VENV" | cut -f1))"
