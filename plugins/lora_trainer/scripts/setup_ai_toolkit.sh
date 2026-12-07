#!/usr/bin/env bash
# Install ai-toolkit (github.com/ostris/ai-toolkit, MIT) for the lora_trainer
# plugin's Ideogram 4 character training: the source at a pinned commit into
# plugins/lora_trainer/ai-toolkit, and its own venv there with the torch build
# that commit was tested on. Linux with an NVIDIA card only. Takes ~10 min and
# ~10 GB. Can be re-run; a finished install is left as it is.
#
# Training never reaches the network: the trainer runs it with
# HF_HUB_OFFLINE=1 on a base model already on disk, and wandb logging is off.
set -euo pipefail

PLUGIN_DIR="${LORA_TRAINER_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
DEST="${PLUGIN_DIR}/ai-toolkit"
VENV="${DEST}/venv"
# The commit whose Ideogram 4 support was read and wired here. Moving it means
# re-checking extensions_built_in/diffusion_models/ideogram4 and the LoRA keys.
AITK_COMMIT="69a2be810352389a89b92b063f0e177bb895abb9"
# ai-toolkit's own pins for that commit (README, manager/spec.py).
TORCH_VER="2.13.0"
TORCHVISION_VER="0.28.0"
# torchaudio is in maintenance mode; 2.11.0 is what that commit installs with torch 2.13.
TORCHAUDIO_VER="2.11.0"
TORCH_INDEX="https://download.pytorch.org/whl/cu130"

if [[ "$(uname -s)" != "Linux" ]]; then
    echo "ai-toolkit training is set up for Linux with an NVIDIA card only." >&2
    exit 1
fi
if [[ -x "${VENV}/bin/python" && -f "${DEST}/.installed_commit" && "$(cat "${DEST}/.installed_commit")" == "${AITK_COMMIT}" ]]; then
    echo "ai-toolkit ${AITK_COMMIT:0:7} is already installed at ${DEST}."
    exit 0
fi

mkdir -p "${DEST}"
if [[ ! -f "${DEST}/run.py" ]]; then
    echo "Fetching ai-toolkit ${AITK_COMMIT:0:7}…"
    tmp="$(mktemp -d "${PLUGIN_DIR}/.aitk-fetch.XXXXXX")"
    trap 'rm -rf "${tmp}"' EXIT
    curl -fsSL --retry 3 -o "${tmp}/aitk.tar.gz" "https://codeload.github.com/ostris/ai-toolkit/tar.gz/${AITK_COMMIT}"
    tar -xzf "${tmp}/aitk.tar.gz" -C "${DEST}" --strip-components=1
fi

if [[ ! -x "${VENV}/bin/python" ]]; then
    PY="${PYTHON_CMD:-$(command -v python3.12 || command -v python3)}"
    echo "Creating venv at ${VENV} with ${PY}…"
    "${PY}" -m venv "${VENV}"
fi
# Wheels spill to disk, not the tmpfs /tmp.
export TMPDIR="${VENV}/.tmp"
mkdir -p "${TMPDIR}"

"${VENV}/bin/pip" install --upgrade pip wheel
echo "Installing torch ${TORCH_VER} (${TORCH_INDEX##*/})…"
"${VENV}/bin/pip" install "torch==${TORCH_VER}" "torchvision==${TORCHVISION_VER}" "torchaudio==${TORCHAUDIO_VER}" --index-url "${TORCH_INDEX}"
echo "Installing ai-toolkit's requirements…"
printf 'torch==%s\ntorchvision==%s\ntorchaudio==%s\n' "${TORCH_VER}" "${TORCHVISION_VER}" "${TORCHAUDIO_VER}" > "${TMPDIR}/constraints.txt"
(cd "${DEST}" && "${VENV}/bin/pip" install -r requirements.txt -c "${TMPDIR}/constraints.txt")

echo "Checking the install…"
(cd "${DEST}" && "${VENV}/bin/python" -c "
import torch, diffusers
from extensions_built_in.diffusion_models.ideogram4 import Ideogram4Model  # noqa: F401
print('torch', torch.__version__, 'cuda', torch.cuda.is_available(), 'diffusers', diffusers.__version__)
")
echo "${AITK_COMMIT}" > "${DEST}/.installed_commit"
rm -rf "${TMPDIR}"
echo "ai-toolkit ${AITK_COMMIT:0:7} installed at ${DEST}."
