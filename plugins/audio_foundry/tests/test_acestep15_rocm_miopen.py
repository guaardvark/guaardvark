"""ACE-Step 1.5 on ROCm runs its convolutions without MIOpen.

Through MIOpen the VAE took minutes per song on an RX 7900 XTX; PyTorch's own
kernels take seconds with the same result. CUDA keeps cuDNN. No GPU here: torch is
faked.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("run_acestep15_miopen_under_test", PLUGIN_ROOT / "scripts" / "run_acestep15.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


def _torch(hip):
    return SimpleNamespace(version=SimpleNamespace(hip=hip), backends=SimpleNamespace(cudnn=SimpleNamespace(enabled=True)))


def test_rocm_turns_miopen_off():
    torch = _torch("7.1.25424")
    assert runner._skip_miopen(torch) is True
    assert torch.backends.cudnn.enabled is False


def test_cuda_keeps_cudnn():
    torch = _torch(None)
    assert runner._skip_miopen(torch) is False
    assert torch.backends.cudnn.enabled is True
