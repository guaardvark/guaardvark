#!/bin/bash
# Start ComfyUI server

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PROJECT_ROOT="$(cd "$PLUGIN_ROOT/../.." && pwd)"
COMFYUI_DIR="$PLUGIN_ROOT/ComfyUI"

# Everything this script prints also lands in the plugin's log as it happens.
# The Plugins page Logs panel reads logs/comfyui.log, and a first start
# installs custom nodes and Python packages for minutes before ComfyUI writes
# a line. stdout and stderr stay separate for the plugin runner (errors go to
# stderr, see err() below; stdout is scanned for "Warning:" lines). ComfyUI
# below appends to the same file directly, so its output is not teed twice.
LOG_DIR="$PROJECT_ROOT/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/comfyui.log"
exec > >(tee -a "$LOG_FILE") 2> >(tee -a "$LOG_FILE" >&2)
echo "--- ComfyUI start script, $(date '+%Y-%m-%d %H:%M:%S') ---"

VENV_PYTHON="$PROJECT_ROOT/backend/venv/bin/python"
# GUAARDVARK_COMFYUI_OWN_VENV=1 runs ComfyUI from its own environment on a newer
# PyTorch (scripts/setup_venv.sh builds it); the backend keeps backend/venv.
if [ "${GUAARDVARK_COMFYUI_OWN_VENV:-0}" = "1" ]; then
    if [ -x "$PLUGIN_ROOT/venv/bin/python" ]; then
        VENV_PYTHON="$PLUGIN_ROOT/venv/bin/python"
    else
        echo "GUAARDVARK_COMFYUI_OWN_VENV=1 but $PLUGIN_ROOT/venv is not built; using backend/venv (run plugins/comfyui/scripts/setup_venv.sh)" >&2
    fi
fi
# Port from plugin.local.json (untracked per-install override) or plugin.json; 8188 fallback.
PORT=$(python3 -c '
import json, sys
for name in ("plugin.local.json", "plugin.json"):
    try:
        print(int(json.load(open(sys.argv[1] + "/" + name))["port"])); break
    except Exception:
        continue
else:
    print(8188)
' "$PLUGIN_ROOT" 2>/dev/null || echo 8188)

# Errors go to stderr so plugin_manager can surface them (it used to only
# show stderr; blank UI failures were start.sh writing only to stdout).
err() { echo "Error: $*" >&2; }

# Check ComfyUI app tree exists
if [ ! -e "$COMFYUI_DIR" ]; then
    err "ComfyUI is not installed yet. Install it with the Install button on the ComfyUI card (Plugins page)."
    exit 1
fi
if [ ! -f "$COMFYUI_DIR/main.py" ] && [ ! -d "$COMFYUI_DIR/comfy" ]; then
    # No app here, only what a model download or an interrupted install left.
    err "ComfyUI is not installed yet. Install it with the Install button on the ComfyUI card (Plugins page)."
    exit 1
fi
if [ ! -f "$COMFYUI_DIR/main.py" ]; then
    err "ComfyUI not found at $COMFYUI_DIR/main.py"
    err "Restore the app tree (preserves models/): bash $SCRIPT_DIR/restore_app.sh"
    exit 1
fi

# Incomplete clone/rsync can drop nested package comfy/ldm/models (not the
# top-level weights tree). Detect early with a clear restore hint.
if [ ! -f "$COMFYUI_DIR/comfy/ldm/models/autoencoder.py" ]; then
    err "Incomplete ComfyUI install: missing comfy/ldm/models/autoencoder.py"
    err "A bad rsync --exclude 'models' can delete nested packages. Fix with:"
    err "  bash $SCRIPT_DIR/restore_app.sh"
    exit 1
fi

# Check if already running
if lsof -Pi :$PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
    echo "ComfyUI is already running on port $PORT"
    exit 0
fi

# Check venv python exists
if [ ! -f "$VENV_PYTHON" ]; then
    err "Python venv not found at $VENV_PYTHON"
    exit 1
fi

# Launch settings (GUAARDVARK_COMFYUI_*) come from the checkout's .env at every
# start, on top of the inherited environment, so editing .env and restarting
# the plugin is enough for a reserve or attention change. The backend's own
# environment is frozen at backend start and used to win here. Parsed by
# dotenv_launch_overrides in backend/services/comfyui_launch_flags.py (loaded
# by path: no backend package import).
if [ -f "$PROJECT_ROOT/.env" ]; then
    _dotenv_exports=$("$VENV_PYTHON" - "$PROJECT_ROOT" <<'DOTENV'
import importlib.util, pathlib, sys
root = pathlib.Path(sys.argv[1])
spec = importlib.util.spec_from_file_location(
    "comfyui_launch_flags", root / "backend" / "services" / "comfyui_launch_flags.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(mod.shell_exports(mod.dotenv_launch_overrides(root / ".env")))
DOTENV
    ) && eval "$_dotenv_exports"
fi

# Network Access: what this start may download, and the environment ComfyUI runs
# in (scripts/lib/network_access.sh). Read once, here; a later change of mode
# reaches ComfyUI at its next start.
# shellcheck source=../../../scripts/lib/network_access.sh
. "$PROJECT_ROOT/scripts/lib/network_access.sh"
echo "Network Access: $(gv_network_mode)"

# Install ComfyUI + custom-node deps into backend/venv (shared — no plugin venv)
# shellcheck source=install_deps.sh
source "$SCRIPT_DIR/install_deps.sh"
if [ ! -f "$PLUGIN_ROOT/.custom_nodes_installed" ] || [ ! -f "$PLUGIN_ROOT/.requirements_installed" ]; then
    echo "Installing ComfyUI's custom nodes and Python packages."
    echo "A first start can take several minutes; progress follows below."
fi
install_comfyui_python_deps

# Comfy-Org/ComfyUI#15441: comfy-kitchen>=0.2.28 annotates torch.library
# custom ops with PEP 585 list[int] / X | None. infer_schema accepts those
# only from torch 2.7+. On torch 2.6 a raw 0.2.31 import
# crashed main.py before --listen bound the plugin port. Rewrite those
# annotations in site-packages (re-applied after pip). Do not downgrade
# kitchen — current ComfyUI needs 0.2.31 APIs (int8_attention_is_available).
"$VENV_PYTHON" - <<'PY'
import importlib.metadata as m, sys
from pathlib import Path
def ver(name):
    try:
        return tuple(int(x) for x in m.version(name).split("+")[0].split(".")[:3])
    except Exception:
        return (0, 0, 0)
if ver("torch") >= (2, 7):
    sys.exit(0)
# Do not import comfy_kitchen here — 0.2.31 crashes on torch<2.7 before we patch.
root = Path(sys.prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages" / "comfy_kitchen"
if not root.is_dir():
    sys.exit(0)
changed = 0
for path in root.rglob("*.py"):
    src = path.read_text(encoding="utf-8")
    if "custom_op" not in src:
        continue
    new = src
    new = new.replace("list[int]", "List[int]")
    new = new.replace("list[bool]", "List[bool]")
    new = new.replace("float | None", "Optional[float]")
    new = new.replace("torch.Tensor | None", "Optional[torch.Tensor]")
    new = new.replace("int | None", "Optional[int]")
    new = new.replace("str | None", "Optional[str]")
    new = new.replace("torch.dtype | None", "Optional[torch.dtype]")
    new = new.replace("torch.device | int | None", "Optional[object]")
    if new == src:
        continue
    if "from typing import" in new:
        line = [ln for ln in new.splitlines() if ln.startswith("from typing import")][0]
        extras = [n for n in ("List", "Optional") if n not in line]
        if extras:
            new = new.replace(line, line.rstrip() + ", " + ", ".join(extras), 1)
    else:
        lines = new.splitlines(keepends=True)
        insert_at = 0
        for i, ln in enumerate(lines):
            if ln.startswith("from __future__"):
                insert_at = i + 1
        lines.insert(insert_at, "from typing import List, Optional\n")
        new = "".join(lines)
    path.write_text(new, encoding="utf-8")
    changed += 1
if changed:
    print(f"Patched {changed} comfy_kitchen file(s) for torch<2.7 custom-op schemas")
PY

# The same rewrite leaves comfy-kitchen's flash-attention decode kernel taking
# tensors laid out for torch 2.7+: on 2.6 every TextGenerate run (FLUX 3 Klein's
# prompt upsampler, MOSS-Image's prompt enhancer) failed with "Unsupported Flash
# Attention tensor strides" / "Unsupported tree merge strides". Report the kernel
# unavailable below 2.7 so ComfyUI decodes on PyTorch attention instead. That path
# is slow (measured 1.1 s per token against ~93 tokens/s with the kernel on torch
# 2.15), so FLUX 3 Klein refuses ComfyUI below 2.7 (comfyui_image_generator).
"$VENV_PYTHON" - <<'PY'
import importlib.metadata as m, sys
from pathlib import Path
try:
    torch_ver = tuple(int(x) for x in m.version("torch").split("+")[0].split(".")[:2])
except Exception:
    sys.exit(0)
path = Path(sys.prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages" / "comfy_kitchen" / "flash_attention.py"
if not path.is_file():
    sys.exit(0)
src = path.read_text(encoding="utf-8")
doc = '    """Return whether flash attention decode is available on the requested device."""\n'
guard = "    return False  # torch<2.7: the decode kernel's tensor layout does not match; patched by Guaardvark start.sh\n"
if torch_ver >= (2, 7):
    # A venv patched on 2.6 and since moved to a newer torch gets the kernel back.
    if guard in src:
        path.write_text(src.replace(guard, "", 1), encoding="utf-8")
        print("Re-enabled comfy_kitchen flash-attention decode on torch 2.7+")
    sys.exit(0)
if doc in src and guard not in src:
    path.write_text(src.replace(doc, doc + guard, 1), encoding="utf-8")
    print("Disabled comfy_kitchen flash-attention decode for torch<2.7")
PY

# Upstream leak (Comfy-Org/ComfyUI#13109, open as of 0.30.0): unpatch_model()
# clears self.backup but never self.patches, and offloaded weights hold a live
# reference to that dict — so on the lowvram path (any 16GB card running Wan)
# LoRA patch tensors accumulate in system RAM every generation until the OS
# locks up. Applied here, not just in the tree: ComfyUI/ is sync-excluded and
# restore_app.sh re-clones upstream, so a direct edit never reaches clients
# and doesn't survive a restore. Safe only together with --cache-none below
# (forces LoraLoader re-execution, so cleared patches are rebuilt every run).
# Within one prompt the patches are gone after the model's first unload, so a
# graph that samples a LoRA-patched model twice gives the later sampler its own
# LoRA nodes (_copy_model_chain in backend/services/comfyui_video_workflows.py).
"$VENV_PYTHON" - "$COMFYUI_DIR/comfy/model_patcher.py" <<'PYEOF'
import sys
path = sys.argv[1]
src = open(path).read()
if "self.patches.clear()" in src:
    sys.exit(0)  # already patched (or upstream fixed it)
needle = "            self.model.current_weight_patches_uuid = None\n            self.backup.clear()\n"
if src.count(needle) != 1:
    print("Warning: model_patcher.py layout changed; ComfyUI#13109 leak patch "
          "NOT applied — RAM will climb during video batches. Re-check the "
          "unpatch_model() fix against upstream.", file=sys.stderr)
    sys.exit(0)
src = src.replace(needle, needle + "            self.patches.clear()\n")
open(path, "w").write(src)
print("Applied ComfyUI#13109 leak patch (self.patches.clear() in unpatch_model)")
PYEOF

# Comfy-Org/ComfyUI#15441: comfy_kitchen 0.2.28+ crashes torch<=2.6 on import
# (PEP 585 list[int] vs infer_schema). quant_ops.py only caught ImportError, so
# main.py died before --listen bound the plugin port. Widen to Exception.
# Re-applied here because ComfyUI/ is restore_app.sh-cloned.
"$VENV_PYTHON" - "$COMFYUI_DIR/comfy/quant_ops.py" <<'PYEOF'
import sys
path = sys.argv[1]
src = open(path).read()
old = "except ImportError as e:\n    logging.error(f\"Failed to import comfy_kitchen, Error: {e}, fp8 and fp4 support will not be available.\")"
new = "except Exception as e:\n    logging.error(f\"Failed to import comfy_kitchen, Error: {e}, fp8 and fp4 support will not be available.\")"
if old not in src:
    sys.exit(0)  # already patched or upstream changed
src = src.replace(old, new, 1)
open(path, "w").write(src)
print("Applied ComfyUI#15441 kitchen-import guard (except Exception)")
PYEOF

# Same crash, second site: comfy/float.py imports comfy_kitchen for stochastic
# FP8 rounding and only catches (AttributeError, ImportError), so a kitchen that
# fails on torch<=2.6 kills the import of float.py. Widen to Exception; the
# pure-torch fallback below that line then takes over.
"$VENV_PYTHON" - "$COMFYUI_DIR/comfy/float.py" <<'PYEOF'
import sys
path = sys.argv[1]
src = open(path).read()
old = "    _ck_stochastic_rounding_fp8 = ck.stochastic_rounding_fp8\n    _CK_STOCHASTIC_ROUNDING_AVAILABLE = True\nexcept (AttributeError, ImportError):"
new = "    _ck_stochastic_rounding_fp8 = ck.stochastic_rounding_fp8\n    _CK_STOCHASTIC_ROUNDING_AVAILABLE = True\nexcept Exception:"
if old not in src:
    sys.exit(0)  # already patched or upstream changed
src = src.replace(old, new, 1)
open(path, "w").write(src)
print("Applied comfy/float.py kitchen-import guard (except Exception)")
PYEOF

echo "Starting ComfyUI..."
echo "Dir: $COMFYUI_DIR"
echo "Port: $PORT"
echo "Python: $VENV_PYTHON"
echo "Log: $LOG_FILE"

# Start ComfyUI. Memory flags (with the #13109 patch above, one package):
#   --disable-smart-memory  unload models after each run; RAM/VRAM exhaustion
#                           becomes a graceful OOM instead of an OS lockup
#   --cache-none            no execution cache: caps the RAM-pressure cache AND
#                           re-runs LoraLoader each prompt, which the patched
#                           unpatch_model() relies on to rebuild patches
#   --reserve-vram N        the desktop compositor holds 600-800MB VRAM; without
#                           headroom a maxed 16GB card starves it and Wayland dies.
#                           Default 1.0 GB; GUAARDVARK_COMFYUI_RESERVE_VRAM raises it
#                           when a partially loaded model needs more room for its
#                           activations than ComfyUI's estimate leaves (MiniMax H3's
#                           int8 MLP ran out at 0.9 GB of headroom on a 16 GB card).
#   --disable-pinned-memory ComfyUI otherwise page-locks up to ~90% of system RAM
#                           for offload buffers; pinned pages cannot be swapped or
#                           reclaimed, so the desktop starves before the OOM killer
#                           acts. GUAARDVARK_COMFYUI_PINNED_MEMORY=1 re-enables it.
#   --listen 127.0.0.1      ComfyUI has no auth; every consumer is on this host.
#                           GUAARDVARK_COMFYUI_LISTEN overrides for deliberate LAN use.
#   --extra-model-paths-config guaardvark_model_paths.yaml: Cast Library LoRAs,
#                           and guaardvark_nodes/, whose Host check refuses a
#                           request addressed to a name that is not this
#                           machine's (a page re-pointed at 127.0.0.1).
#   --preview-method/size   ComfyUI defaults to none, so API runs emit no sampler
#                           thumbnails. auto → Latent2RGB. Keep in lockstep with
#                           backend/services/comfyui_launch_flags.py.
#                           GUAARDVARK_COMFYUI_PREVIEW_METHOD=none turns them off.
#   --disable-api-nodes     no cloud API nodes, and the ComfyUI frontend stops
#                           talking to the internet.
#   --use-ck-attention /    attention backend, GUAARDVARK_COMFYUI_ATTENTION=
#   --use-sage-attention    auto|ck|sage|pytorch (default pytorch). ck is
#                           comfy_kitchen's int8 kernel already in the venv; sage
#                           needs the sageattention package installed by hand.
#                           Process-wide, every family. Keep in lockstep with
#                           backend/services/comfyui_launch_flags.py.
#
# Nothing leaves the machine during generation. Custom nodes will download
# weights from Hugging Face on their own when a file is missing (the CogVideoX
# wrapper pulled 11GB mid-render, 2026-08-28), so the Hub client runs offline
# in this process: a missing file is a loud error naming Manage Video Models,
# never a silent download. Installs happen in the backend behind the Install
# button. Keep in lockstep with LOCAL_ONLY_ENV in comfyui_launch_flags.py.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export HF_HUB_DISABLE_TELEMETRY=1
export DO_NOT_TRACK=1
export ORT_DISABLE_TELEMETRY=1
# Some nodes fetch weights with torch.hub, requests or a plain URL, which the Hub
# setting above does not stop. When Network Access is not Internet, their HTTP
# clients are pointed at a closed local port as well (backend/utils/child_network.py
# holds the same values for the backend's own launch).
gv_network_offline_env
cd "$COMFYUI_DIR"
# Under memory pressure the kernel must kill ComfyUI, never the desktop
# (2026-08-04 client box lockups). Children inherit; unprivileged raises allowed.
echo "${GUAARDVARK_OOM_SCORE_ADJ:-500}" > /proc/self/oom_score_adj 2>/dev/null || true
PIN_FLAG="--disable-pinned-memory"
[ "${GUAARDVARK_COMFYUI_PINNED_MEMORY:-0}" = "1" ] && PIN_FLAG=""
PREVIEW_METHOD="${GUAARDVARK_COMFYUI_PREVIEW_METHOD:-auto}"
case "$PREVIEW_METHOD" in
    none|auto|latent2rgb|taesd) ;;
    *) PREVIEW_METHOD=auto ;;
esac
PREVIEW_SIZE="${GUAARDVARK_COMFYUI_PREVIEW_SIZE:-256}"
PREVIEW_FLAGS="--preview-method ${PREVIEW_METHOD}"
if [ "$PREVIEW_METHOD" != "none" ]; then
    PREVIEW_FLAGS="$PREVIEW_FLAGS --preview-size ${PREVIEW_SIZE}"
fi
# Attention backend: only a backend whose package imports is passed, so a
# typo or a missing wheel never stops ComfyUI from starting.
ATTENTION="${GUAARDVARK_COMFYUI_ATTENTION:-pytorch}"
case "$ATTENTION" in
    auto|ck|sage|pytorch) ;;
    *) ATTENTION=pytorch ;;
esac
CK_OK=0; SAGE_OK=0
"$VENV_PYTHON" -c 'import comfy_kitchen as ck, sys; sys.exit(0 if ck.int8_attention_is_available() else 1)' >/dev/null 2>&1 && CK_OK=1
"$VENV_PYTHON" -c 'import sageattention' >/dev/null 2>&1 && SAGE_OK=1
if [ "$ATTENTION" = "auto" ]; then
    if [ "$CK_OK" = "1" ]; then ATTENTION=ck; elif [ "$SAGE_OK" = "1" ]; then ATTENTION=sage; else ATTENTION=pytorch; fi
fi
ATTN_FLAG=""
case "$ATTENTION" in
    ck)   [ "$CK_OK" = "1" ] && ATTN_FLAG="--use-ck-attention" ;;
    sage) [ "$SAGE_OK" = "1" ] && ATTN_FLAG="--use-sage-attention" ;;
esac
echo "Attention: ${ATTN_FLAG:-pytorch (default)}"
# Reserve precedence (keep in lockstep with reserve_vram_cli_args in
# backend/services/comfyui_launch_flags.py): an explicit
# GUAARDVARK_COMFYUI_RESERVE_VRAM wins; otherwise the value the video generator
# requested for the model about to run (pids/comfyui.reserve-vram, from the
# registry's comfyui_reserve_vram_gb); otherwise 1.0.
RESERVE_REQUEST_FILE="$PROJECT_ROOT/pids/comfyui.reserve-vram"
RESERVE_SOURCE="default"
if [ -n "${GUAARDVARK_COMFYUI_RESERVE_VRAM:-}" ]; then
    RESERVE_SOURCE="GUAARDVARK_COMFYUI_RESERVE_VRAM"
elif [ -f "$RESERVE_REQUEST_FILE" ]; then
    GUAARDVARK_COMFYUI_RESERVE_VRAM=$(head -n 1 "$RESERVE_REQUEST_FILE" 2>/dev/null | tr -d '[:space:]')
    RESERVE_SOURCE="requested by the model (pids/comfyui.reserve-vram)"
fi
RESERVE_VRAM="${GUAARDVARK_COMFYUI_RESERVE_VRAM:-1.0}"
case "$RESERVE_VRAM" in
    ''|*[!0-9.]*) RESERVE_VRAM=1.0; RESERVE_SOURCE="default (value was not a number)" ;;
esac
echo "Reserve VRAM: ${RESERVE_VRAM} GB (${RESERVE_SOURCE})"
# Cast Library LoRAs live in STORAGE_DIR/training/loras; guaardvark_model_paths.yaml
# adds that folder to ComfyUI's LoRA search. STORAGE_DIR resolves as in backend/config.py.
STORAGE_DIR="${GUAARDVARK_STORAGE_DIR:-data}"
case "$STORAGE_DIR" in
    /*) ;;
    *) STORAGE_DIR="${GUAARDVARK_ROOT:-$PROJECT_ROOT}/$STORAGE_DIR" ;;
esac
export GUAARDVARK_TRAINING_DIR="$STORAGE_DIR/training"
echo "Cast LoRAs: $GUAARDVARK_TRAINING_DIR/loras"
"$VENV_PYTHON" main.py --listen "${GUAARDVARK_COMFYUI_LISTEN:-127.0.0.1}" --port "$PORT" --disable-smart-memory --cache-none --reserve-vram "$RESERVE_VRAM" --disable-api-nodes --extra-model-paths-config "$PLUGIN_ROOT/guaardvark_model_paths.yaml" $PIN_FLAG $PREVIEW_FLAGS $ATTN_FLAG >> "$LOG_FILE" 2>&1 &

# Save PID
PID_DIR="$PROJECT_ROOT/pids"
mkdir -p "$PID_DIR"
echo $! > "$PID_DIR/comfyui.pid"

echo "ComfyUI started (PID: $(cat $PID_DIR/comfyui.pid))"
