#!/bin/bash
# plugins/audio_foundry/scripts/setup_sa3.sh
# Build plugins/audio_foundry/venv-sa3/, the Python environment Stable Audio 3 Medium runs in.
#
# Run by Install in Audio Studio -> Manage models (backend/services/audio_foundry_models.py),
# never at plugin start. It fetches the stable-audio-3 source at the commit pinned in
# backends/stable_audio3_files.json, installs the exact versions its uv.lock records (torch
# 2.7.1+cu126 from download.pytorch.org, the rest from PyPI) with uv, itself pinned, then the
# flash-attention wheel for that torch, checked against its published sha256. Medium renders a
# static glitch without flash-attention. The weights are a separate step of the same Install.
# Cards the lock's CUDA 12.6 build has no kernels for (Blackwell, sm_100 and sm_120) get the
# CUDA 12.8 build of the same torch instead: the catalog's "torch" builds, chosen by
# sa3_torch_build.py from each card's compute capability, every wheel hash-pinned.
# AMD cards get the ROCm 6.3 build of the same torch and no flash-attention: its ROCm
# backend ignores the sliding window Medium's autoencoder needs, and stable-audio-3's own
# flex_attention path computes it instead (backends/stable_audio3_files.json).
# Linux x86_64 with an NVIDIA GPU of compute capability 8.0 or newer, or an AMD GPU the
# ROCm build has kernels for.
#
# Usage: setup_sa3.sh
# Env:   PYTHON_CMD  interpreter to build with (default python3.12)
#        SA3_SOURCE  a mirror or local clone of the stable-audio-3 repo (the pinned commit is still checked)
#        UV_BIN      an existing uv of the pinned version, instead of installing one
# Exit 0 when the environment is built and checked; non-zero with a FAILED line otherwise.
set -euo pipefail

PLUGIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_ROOT="$(cd "$PLUGIN_DIR/../.." && pwd)"
# Both paths feed rm -rf below; refuse to run if either failed to resolve.
[ -n "$PLUGIN_DIR" ] && [ -d "$PLUGIN_DIR/backends" ] || { echo "FATAL: PLUGIN_DIR unresolved" >&2; exit 1; }
[ -n "$REPO_ROOT" ] && [ -d "$REPO_ROOT/backend" ] || { echo "FATAL: REPO_ROOT unresolved" >&2; exit 1; }
CATALOG="$PLUGIN_DIR/backends/stable_audio3_files.json"

log() { echo "  [audio_foundry/setup_sa3] $*"; }
die() { log "FAILED: $*"; exit 1; }

[ "$(uname -s)" = "Linux" ] && [ "$(uname -m)" = "x86_64" ] \
    || die "Stable Audio 3 Medium here needs Linux x86_64 with an NVIDIA or AMD GPU (this machine is $(uname -s) $(uname -m))"
command -v git >/dev/null 2>&1 || die "git not found"

PY="${PYTHON_CMD:-python3.12}"
command -v "$PY" >/dev/null 2>&1 || die "$PY not found (install python3.12 and python3.12-venv, or set PYTHON_CMD)"
PY="$(command -v "$PY")"

# pin <dotted.key>: one value from the catalog.
pin() {
    "$PY" - "$CATALOG" "$1" <<'PYEOF'
import json, sys
value = json.load(open(sys.argv[1], encoding="utf-8"))
for key in sys.argv[2].split("."):
    value = value[key]
print(value)
PYEOF
}

WANT_PY="$(pin source.python)"
HAVE_PY="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
[ "$HAVE_PY" = "$WANT_PY" ] || die "$PY is Python $HAVE_PY; the lock and the flash-attention wheel are built for Python $WANT_PY (set PYTHON_CMD)"

SRC_URL="${SA3_SOURCE:-$(pin source.repo)}"
COMMIT="$(pin source.commit)"
UV_VERSION="$(pin source.uv)"
FA_URL="$(pin flash_attn.url)"
FA_SHA="$(pin flash_attn.sha256)"
MIN_CC="$(pin flash_attn.min_compute_capability)"
VENV="$PLUGIN_DIR/$(pin environment)"
MARKER="$VENV/$(pin environment_marker)"
BUILD="$REPO_ROOT/data/cache/sa3-build"
TORCH_BUILD="$PLUGIN_DIR/scripts/sa3_torch_build.py"

# The cards to build for: every NVIDIA card's compute capability, else the gfx target of
# the AMD card models render on. Neither: there is no GPU this model can run on.
CAPS="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | tr -d ' ' || true)"
[ -n "$CAPS" ] || CAPS="$("$PY" "$TORCH_BUILD" cards)"
[ -n "$CAPS" ] || die "no NVIDIA driver (nvidia-smi) and no AMD GPU in the ROCm driver (/sys/class/kfd); Stable Audio 3 Medium here needs an NVIDIA or AMD GPU"

# Before the multi-GB fetch: a card no listed build has kernels for is refused here, where
# every render would fail. A capability nvidia-smi cannot report: the check at the end decides.
# shellcheck disable=SC2086
REFUSAL="$("$PY" "$TORCH_BUILD" refusal "$CATALOG" "Stable Audio 3 Medium" $CAPS)" \
    || die "${REFUSAL:-could not check this GPU against the torch builds in the catalog}"
# shellcheck disable=SC2086
CHANNEL="$("$PY" "$TORCH_BUILD" choose "$CATALOG" $CAPS)" \
    || die "no torch build Stable Audio 3 Medium can use serves this GPU ($(echo $CAPS))"
FLASH_ATTN="$("$PY" "$TORCH_BUILD" flash-attn "$CATALOG" "$CHANNEL")"
SYNC_SKIP=()
while IFS= read -r name; do
    [ -n "$name" ] && SYNC_SKIP+=(--no-install-package "$name")
done < <("$PY" "$TORCH_BUILD" skip "$CATALOG" "$CHANNEL")

cleanup() { rm -rf "$BUILD"; }
trap cleanup EXIT
rm -rf "$BUILD"
mkdir -p "$BUILD"

log "Fetching stable-audio-3 $COMMIT from $SRC_URL"
git init --quiet "$BUILD/src"
git -C "$BUILD/src" fetch --quiet --depth 1 "$SRC_URL" "$COMMIT" \
    || die "could not fetch commit $COMMIT from $SRC_URL"
git -C "$BUILD/src" -c advice.detachedHead=false checkout --quiet FETCH_HEAD
GOT="$(git -C "$BUILD/src" rev-parse HEAD)"
[ "$GOT" = "$COMMIT" ] || die "fetched $GOT, not the pinned $COMMIT; not building from it"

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

log "Building $VENV from stable-audio-3's uv.lock with torch $CHANNEL (torch and CUDA libraries: several GB)"
rm -rf "$VENV"
export UV_CACHE_DIR="${UV_CACHE_DIR:-$BUILD/uv-cache}"
UV_PROJECT_ENVIRONMENT="$VENV" UV_PYTHON_DOWNLOADS=never \
    "$UV" sync --project "$BUILD/src" --frozen --no-dev --no-editable --python "$PY" \
    ${SYNC_SKIP[@]+"${SYNC_SKIP[@]}"} \
    || die "uv sync of the stable-audio-3 lock failed"

if [ ${#SYNC_SKIP[@]} -gt 0 ]; then
    log "Installing torch $CHANNEL in place of the lock's (pinned wheels, sha256 checked)"
    "$PY" "$TORCH_BUILD" requirements "$CATALOG" "$CHANNEL" > "$BUILD/torch-$CHANNEL.txt"
    "$UV" pip install --python "$VENV/bin/python" --no-deps --require-hashes -r "$BUILD/torch-$CHANNEL.txt" \
        || die "the torch $CHANNEL wheels could not be installed (or a sha256 did not match)"
    "$UV" pip check --python "$VENV/bin/python" \
        || die "the environment's dependencies do not agree after installing torch $CHANNEL"
fi

if [ "$FLASH_ATTN" = yes ]; then
    log "Installing flash-attention for torch 2.7 (pinned wheel, sha256 checked)"
    echo "flash-attn @ $FA_URL --hash=sha256:$FA_SHA" > "$BUILD/flash-attn.txt"
    "$UV" pip install --python "$VENV/bin/python" --no-deps --require-hashes -r "$BUILD/flash-attn.txt" \
        || die "the flash-attention wheel could not be installed (or its sha256 did not match)"
else
    log "No flash-attention for torch $CHANNEL: stable-audio-3 computes attention with its own flex_attention path"
fi

log "Checking the environment"
(cd "$BUILD" && HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 MIN_CC="$MIN_CC" CHANNEL="$CHANNEL" \
    FLASH_ATTN="$FLASH_ATTN" TORCH_BUILD_DIR="$(dirname "$TORCH_BUILD")" \
    "$VENV/bin/python" - <<'PYEOF') || die "the built environment cannot run Stable Audio 3 Medium on this GPU"
import os
import sys
import torch
import stable_audio_3.model  # noqa: F401
if not torch.cuda.is_available():
    raise SystemExit("torch %s reports no usable GPU" % torch.__version__)
if not torch.__version__.endswith("+" + os.environ["CHANNEL"]):
    raise SystemExit("torch %s is installed, not the %s build chosen for %s"
                     % (torch.__version__, os.environ["CHANNEL"], torch.cuda.get_device_name(0)))
sys.path.insert(0, os.environ["TORCH_BUILD_DIR"])
from sa3_torch_build import serves
q = torch.randn(1, 16, 2, 64, device="cuda", dtype=torch.float16)
if torch.version.hip is not None:
    # AMD: the card models render on (cuda:0); an integrated GPU beside it may have a
    # target the wheels do not carry (scripts/sa3_torch_build.py).
    arch = torch.cuda.get_device_properties(0).gcnArchName.split(":")[0]
    card = arch
else:
    major, minor = torch.cuda.get_device_capability(0)
    arch = "sm_%d%d" % (major, minor)
    card = (major, minor)
if not serves(torch.cuda.get_arch_list(), card):
    raise SystemExit("torch %s has no kernels for %s (%s); it is built for %s"
                     % (torch.__version__, arch, torch.cuda.get_device_name(0), ", ".join(torch.cuda.get_arch_list())))
if os.environ["FLASH_ATTN"] == "yes":
    want = tuple(int(x) for x in os.environ["MIN_CC"].split("."))
    if card < want:
        raise SystemExit("flash-attention needs compute capability %s or newer; %s is %s"
                         % (os.environ["MIN_CC"], torch.cuda.get_device_name(0), arch))
    from flash_attn import flash_attn_func
    flash_attn_func(q, q, q)
    print("torch", torch.__version__, "on", torch.cuda.get_device_name(0), arch, "flash-attention ok")
else:
    from torch.nn.attention.flex_attention import flex_attention
    flex_attention(q, q, q)
    print("torch", torch.__version__, "on", torch.cuda.get_device_name(0), arch, "flex_attention ok")
PYEOF

# Last, and whole: the source commit, then the torch build and the architectures it serves,
# so a card swapped in later that this build has no kernels for shows as needing a reinstall.
"$PY" "$TORCH_BUILD" marker "$CATALOG" "$CHANNEL" > "$BUILD/marker" || die "could not write the environment marker"
mv "$BUILD/marker" "$MARKER"
log "Done: $VENV ($(du -sh "$VENV" | cut -f1))"
