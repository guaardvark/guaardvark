"""scripts/install_pytorch.sh on an AMD machine: which ROCm torch a venv gets (#460).

The -rocm image is built with torch 2.14.1 from the rocm7.2 index, but plugin venvs
built inside the container fell back to rocm6.3 (torch 2.9.1), below Audio Foundry's
torch>=2.10.0, so pip swapped in the PyPI CUDA wheel. The image now exports its
channel as GUAARDVARK_ROCM_WHL; rocm7.2 installs the image's pins plus TorchCodec
from the CPU index, and an old pytorch-triton-rocm is removed beside triton-rocm.
Bare metal defaults to rocm7.2 as well (#419); rocm6.3 stays as an override.
pip, python and rocm-smi are faked; nothing is downloaded.
"""
from __future__ import annotations

import importlib
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "install_pytorch.sh"


def _fake(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _run(tmp_path: Path, rocm_whl: str | None, freeze: str = "") -> tuple[subprocess.CompletedProcess, list[str]]:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, repo / "scripts" / SCRIPT.name)
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    log = tmp_path / "pip.log"
    _fake(venv / "bin" / "pip", """
echo "$*" >> "$FAKE_LOG"
case "$1" in
  freeze) printf '%s\\n' $FAKE_FREEZE ;;
  show) echo "Version: 13.0.0" ;;
esac
exit 0
""")
    # "-": the already-installed check (no torch here, so not current); the policy probe
    # prints no channel; the verification reads a script from stdin and passes.
    _fake(venv / "bin" / "python", """
[ "$1" = "-" ] && { cat >/dev/null; exit 1; }
[ "$1" = "-m" ] && exit 0
cat >/dev/null
exit 0
""")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake(bin_dir / "rocm-smi", "exit 0\n")
    # The script takes its Darwin branch before it looks for rocm-smi, so a macOS runner
    # must see Linux too; bin_dir is first on PATH.
    _fake(bin_dir / "uname", 'if [ "$1" = "-m" ]; then echo x86_64; else echo Linux; fi\n')
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path),
           "FAKE_LOG": str(log), "FAKE_FREEZE": freeze}
    if rocm_whl is not None:
        env["GUAARDVARK_ROCM_WHL"] = rocm_whl
    result = subprocess.run(["bash", str(repo / "scripts" / SCRIPT.name), "--venv", str(venv)],
                            capture_output=True, text=True, env=env)
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def test_the_image_channel_rocm72_installs_the_images_torch_and_torchcodec(tmp_path):
    result, calls = _run(tmp_path, "rocm7.2")
    assert result.returncode == 0, result.stdout + result.stderr
    download = next(c for c in calls if c.startswith("download "))
    assert download.endswith("--index-url https://download.pytorch.org/whl/rocm7.2 "
                             "torch==2.14.1 torchvision==0.29.1 torchaudio==2.11.0")
    install = next(c for c in calls if c.startswith("install --upgrade --force-reinstall"))
    assert install.endswith("torch==2.14.1 torchvision==0.29.1 torchaudio==2.11.0")
    assert "install --no-deps --index-url https://download.pytorch.org/whl/cpu torchcodec==0.17.0" in calls


def test_without_the_variable_bare_metal_gets_the_images_rocm72_torch(tmp_path):
    result, calls = _run(tmp_path, None)
    assert result.returncode == 0, result.stdout + result.stderr
    download = next(c for c in calls if c.startswith("download "))
    assert download.endswith("--index-url https://download.pytorch.org/whl/rocm7.2 "
                             "torch==2.14.1 torchvision==0.29.1 torchaudio==2.11.0")
    install = next(c for c in calls if c.startswith("install --upgrade --force-reinstall"))
    assert install.endswith("torch==2.14.1 torchvision==0.29.1 torchaudio==2.11.0")
    assert "install --no-deps --index-url https://download.pytorch.org/whl/cpu torchcodec==0.17.0" in calls


def test_the_rocm63_override_still_installs_that_channel(tmp_path):
    result, calls = _run(tmp_path, "rocm6.3")
    assert result.returncode == 0, result.stdout + result.stderr
    download = next(c for c in calls if c.startswith("download "))
    assert download.endswith("--index-url https://download.pytorch.org/whl/rocm6.3 torch torchvision torchaudio")
    assert "install --no-deps --index-url https://download.pytorch.org/whl/cpu torchcodec==0.9.1" in calls


def test_a_cuda_images_channel_in_the_variable_is_not_taken_for_rocm(tmp_path):
    result, calls = _run(tmp_path, "cu132")
    assert result.returncode == 0, result.stdout + result.stderr
    assert any("/whl/rocm7.2 " in c for c in calls if c.startswith("download "))
    assert not any("cu132" in c for c in calls)


def test_an_old_pytorch_triton_rocm_is_removed_with_the_cuda_triton(tmp_path):
    freeze = "torch==2.15.0 triton==3.9.0 pytorch-triton-rocm==3.5.1 numpy==1.26.4"
    result, calls = _run(tmp_path, "rocm7.2", freeze=freeze)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "uninstall -y triton" in calls
    assert "uninstall -y pytorch-triton-rocm" in calls
    staged = calls.index(next(c for c in calls if c.startswith("install --upgrade --force-reinstall")))
    assert calls.index("uninstall -y pytorch-triton-rocm") < staged


def test_the_policy_reports_the_same_channel(monkeypatch):
    from backend.services import hardware_policy as hp

    try:
        monkeypatch.setenv("GUAARDVARK_ROCM_WHL", "rocm7.2")
        assert importlib.reload(hp).torch_channel({"vendor": "amd"}) == "rocm7.2"
        monkeypatch.setenv("GUAARDVARK_ROCM_WHL", "cu132")
        assert importlib.reload(hp).torch_channel({"vendor": "amd"}) == "rocm7.2"
        monkeypatch.setenv("GUAARDVARK_ROCM_WHL", "rocm6.3")
        assert importlib.reload(hp).torch_channel({"vendor": "amd"}) == "rocm6.3"
        monkeypatch.delenv("GUAARDVARK_ROCM_WHL")
        assert importlib.reload(hp).torch_channel({"vendor": "amd"}) == "rocm7.2"
    finally:
        monkeypatch.delenv("GUAARDVARK_ROCM_WHL", raising=False)
        importlib.reload(hp)


def test_the_rocm_image_exports_its_channel():
    dockerfile = (ROOT / "docker" / "Dockerfile.backend").read_text()
    arg = dockerfile.index("ARG TORCH_CHANNEL=")
    assert "ENV GUAARDVARK_ROCM_WHL=${TORCH_CHANNEL}" in dockerfile[arg:]
