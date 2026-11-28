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
# Linux x86_64 with an NVIDIA GPU of compute capability 8.0 or newer only.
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
    || die "Stable Audio 3 Medium here needs Linux x86_64 with an NVIDIA GPU (this machine is $(uname -s) $(uname -m))"
command -v nvidia-smi >/dev/null 2>&1 || die "no NVIDIA driver found (nvidia-smi); Stable Audio 3 Medium needs an NVIDIA GPU"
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
[ "$HAVE_PY" = "$WANT_PY" ] || die "$PY is Python $HAVE_PY; the flash-attention wheel is built for Python $WANT_PY (set PYTHON_CMD)"

SRC_URL="${SA3_SOURCE:-$(pin source.repo)}"
COMMIT="$(pin source.commit)"
UV_VERSION="$(pin source.uv)"
FA_URL="$(pin flash_attn.url)"
FA_SHA="$(pin flash_attn.sha256)"
MIN_CC="$(pin flash_attn.min_compute_capability)"
VENV="$PLUGIN_DIR/$(pin environment)"
MARKER="$VENV/$(pin environment_marker)"
BUILD="$REPO_ROOT/data/cache/sa3-build"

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

log "Building $VENV from stable-audio-3's uv.lock (torch and CUDA libraries: several GB)"
rm -rf "$VENV"
export UV_CACHE_DIR="${UV_CACHE_DIR:-$BUILD/uv-cache}"
UV_PROJECT_ENVIRONMENT="$VENV" UV_PYTHON_DOWNLOADS=never \
    "$UV" sync --project "$BUILD/src" --frozen --no-dev --no-editable --python "$PY" \
    || die "uv sync of the stable-audio-3 lock failed"

log "Installing flash-attention for torch 2.7 (pinned wheel, sha256 checked)"
echo "flash-attn @ $FA_URL --hash=sha256:$FA_SHA" > "$BUILD/flash-attn.txt"
"$UV" pip install --python "$VENV/bin/python" --no-deps --require-hashes -r "$BUILD/flash-attn.txt" \
    || die "the flash-attention wheel could not be installed (or its sha256 did not match)"

log "Checking the environment"
(cd "$BUILD" && HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 MIN_CC="$MIN_CC" \
    "$VENV/bin/python" - <<'PYEOF') || die "the built environment cannot run Stable Audio 3 Medium on this GPU"
import os
import torch
import stable_audio_3.model  # noqa: F401
from flash_attn import flash_attn_func
if not torch.cuda.is_available():
    raise SystemExit("torch %s reports no usable CUDA device" % torch.__version__)
major, minor = torch.cuda.get_device_capability(0)
want = tuple(int(x) for x in os.environ["MIN_CC"].split("."))
if (major, minor) < want:
    raise SystemExit("flash-attention needs compute capability %s or newer; %s is sm_%d%d"
                     % (os.environ["MIN_CC"], torch.cuda.get_device_name(0), major, minor))
arch = "sm_%d%d" % (major, minor)
# A kernel built for sm_XY runs on sm_XZ with Z >= Y (sm_86 code serves sm_89).
built = [a.split("_")[1] for a in torch.cuda.get_arch_list() if a.startswith("sm_")]
if not any(int(b[:-1]) == major and int(b[-1]) <= minor for b in built):
    raise SystemExit("torch %s has no kernels for %s (%s); it is built for %s"
                     % (torch.__version__, arch, torch.cuda.get_device_name(0), ", ".join(torch.cuda.get_arch_list())))
q = torch.randn(1, 16, 2, 64, device="cuda", dtype=torch.float16)
flash_attn_func(q, q, q)
print("torch", torch.__version__, "on", torch.cuda.get_device_name(0), arch, "flash-attention ok")
PYEOF

echo "$COMMIT" > "$MARKER"
log "Done: $VENV ($(du -sh "$VENV" | cut -f1))"
