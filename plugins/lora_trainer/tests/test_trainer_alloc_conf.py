"""The trainer subprocess gets expandable_segments off on ROCm and WSL.

On an RX 7900 XTX (torch 2.14.1+rocm7.2) a Z-Image LoRA run went to loss=nan
from step 51 with PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True, and kept a
number at every step without it. backend/utils/alloc_conf.py already turns the
option off for the backend's own processes; the trainer set its own value.
"""
import pytest

from backend.utils import alloc_conf
from plugins.lora_trainer.real_trainer import RealLoraTrainer

VAR = "PYTORCH_CUDA_ALLOC_CONF"


@pytest.fixture
def machine(monkeypatch):
    def set_to(rocm=False, wsl=False):
        monkeypatch.setattr(alloc_conf, "torch_is_rocm", lambda: rocm)
        monkeypatch.setattr(alloc_conf, "on_wsl", lambda: wsl)
    return set_to


def test_cuda_keeps_expandable_segments(machine, monkeypatch):
    machine()
    monkeypatch.delenv(VAR, raising=False)
    assert RealLoraTrainer._gpu_env()[VAR] == "expandable_segments:True"


@pytest.mark.parametrize("where", [{"rocm": True}, {"wsl": True}])
def test_rocm_and_wsl_turn_it_off(machine, monkeypatch, where):
    machine(**where)
    monkeypatch.delenv(VAR, raising=False)
    assert RealLoraTrainer._gpu_env()[VAR] == "expandable_segments:False"


def test_a_value_from_the_parent_is_kept_without_the_bad_option(machine, monkeypatch):
    machine(rocm=True)
    monkeypatch.setenv(VAR, "expandable_segments:True,max_split_size_mb:512")
    assert RealLoraTrainer._gpu_env()[VAR] == "expandable_segments:False,max_split_size_mb:512"


def test_the_parents_own_environment_is_left_alone(machine, monkeypatch):
    machine(rocm=True)
    monkeypatch.setenv(VAR, "expandable_segments:True")
    RealLoraTrainer._gpu_env()
    import os
    assert os.environ[VAR] == "expandable_segments:True"
