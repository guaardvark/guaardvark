"""The ComfyUI-GGUF patch for the LTX-2.5 Gemma 4 text encoder (#534).

Stock ComfyUI-GGUF at the manifest revision rejects the encoder GGUF with
"Unexpected text model architecture type in GGUF file: 'gemma4'". The patch
is a git diff against that revision, applied by install_deps.sh like the
PuLID-Flux one.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "plugins" / "comfyui"
PATCH = PLUGIN / "custom_nodes.patches" / "ComfyUI-GGUF.patch"
REVISION = "6ea2651e7df66d7585f6ffee804b20e92fb38b8a"


def _manifest():
    rows = {}
    for line in (PLUGIN / "custom_nodes.manifest").read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            name, url, rev = line.split("|")
            rows[name] = (url, rev)
    return rows


def test_patch_is_named_after_a_pinned_node_at_the_revision_it_was_made_against():
    # install_deps.sh applies custom_nodes.patches/<node>.patch to custom_nodes/<node>.
    assert _manifest()["ComfyUI-GGUF"][1] == REVISION


def test_patch_changes_only_loader_py():
    files = [line.split(" b/")[-1] for line in PATCH.read_text().splitlines()
             if line.startswith("diff --git ")]
    assert files == ["loader.py"]


def test_patch_registers_gemma4_and_decodes_the_ltx_bf16_parameters():
    added = [line[1:] for line in PATCH.read_text().splitlines()
             if line.startswith("+") and not line.startswith("+++")]
    arch = next(line for line in added if line.startswith("TXT_ARCH_LIST"))
    assert '"gemma4"' in arch and '"gemma3"' in arch
    body = "\n".join(added)
    for name in ("audio_embeddings_connector.learnable_registers",
                 "keyframes_abs_pos_embedding",
                 "video_embeddings_connector.learnable_registers"):
        assert f'"{name}"' in body


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_patch_parses_as_a_git_diff(tmp_path):
    # --stat reads the patch without needing the node's files.
    out = subprocess.run(["git", "apply", "--stat", str(PATCH)], cwd=tmp_path,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "loader.py" in out.stdout
