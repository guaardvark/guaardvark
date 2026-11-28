"""The upscaling service does not run with expandable_segments on ROCm.

With PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True a tiled upscale on ROCm
returns the first tile clean and every later tile NaN, then the GPU aborts
(RX 7900 XTX, torch 2.14.1+rocm7.2). plugins/upscaling/scripts/start.sh picks
the setting through alloc_conf.sh, which these tests run in bash.
"""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "plugins" / "upscaling" / "scripts"


def _bash(snippet: str, env=None) -> str:
    return subprocess.run(
        ["bash", "-c", f'source "{SCRIPTS / "alloc_conf.sh"}"; {snippet}'],
        capture_output=True, text=True, check=True, env=env,
    ).stdout.strip()


def test_rocm_turns_expandable_segments_off():
    assert _bash("upscaling_alloc_conf 1") == "expandable_segments:False"


def test_cuda_keeps_expandable_segments():
    assert _bash("upscaling_alloc_conf 0") == "expandable_segments:True"


def test_a_python_without_torch_counts_as_not_rocm(tmp_path):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 1\n")
    fake.chmod(0o755)
    assert _bash("upscaling_torch_is_rocm", env={"PATH": f"{tmp_path}:/usr/bin:/bin"}) == "0"


def test_a_rocm_torch_is_detected(tmp_path):
    fake = tmp_path / "python"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    assert _bash("upscaling_torch_is_rocm", env={"PATH": f"{tmp_path}:/usr/bin:/bin"}) == "1"


def test_start_sh_launches_with_the_chosen_setting_not_a_fixed_one():
    text = (SCRIPTS / "start.sh").read_text()
    assert 'source "$SCRIPT_DIR/alloc_conf.sh"' in text
    assert 'PYTORCH_CUDA_ALLOC_CONF="$ALLOC_CONF"' in text
    assert 'PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True"' not in text
