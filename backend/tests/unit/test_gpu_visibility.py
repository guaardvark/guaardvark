"""The import-time GPU probe keeps an AMD card visible.

indexing_service.py and llama_index_local_config.py set CUDA_VISIBLE_DEVICES in the Flask
process. Without nvidia-smi they set it to '', and ROCm reads it too: on an AMD machine
every process Flask started saw no GPU (the ACE-Step 1.5 environment build's check
reported "no usable GPU"). The ROCm driver's topology is faked here.
"""
from __future__ import annotations

from backend.utils import gpu_visibility as gv


def _kfd(tmp_path, versions):
    for node, version in enumerate(versions):
        (tmp_path / str(node)).mkdir()
        (tmp_path / str(node) / "properties").write_text(f"cpu_cores_count 0\ngfx_target_version {version}\n")
    return str(tmp_path)


def test_a_gpu_node_in_the_rocm_topology_is_an_amd_gpu(tmp_path):
    assert gv.amd_gpu_present(_kfd(tmp_path, [0, 110000, 110003]))


def test_only_a_cpu_node_or_no_driver_is_no_amd_gpu(tmp_path):
    cpu_only = tmp_path / "cpu"
    cpu_only.mkdir()
    assert not gv.amd_gpu_present(_kfd(cpu_only, [0]))
    assert not gv.amd_gpu_present(str(tmp_path / "absent"))


def test_nvidia_pins_card_0_amd_stays_visible_and_none_hides(monkeypatch, tmp_path):
    amd = _kfd(tmp_path, [0, 110000])
    monkeypatch.setattr(gv, "nvidia_gpu_present", lambda: True)
    assert gv.import_time_cuda_visible_devices() == "0"
    monkeypatch.setattr(gv, "nvidia_gpu_present", lambda: False)
    monkeypatch.setenv("GUAARDVARK_KFD_NODES", amd)
    assert gv.import_time_cuda_visible_devices() is None
    monkeypatch.setenv("GUAARDVARK_KFD_NODES", str(tmp_path / "absent"))
    assert gv.import_time_cuda_visible_devices() == ""


def test_both_probes_use_it():
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    for rel in ("backend/services/indexing_service.py", "backend/utils/llama_index_local_config.py"):
        text = (root / rel).read_text()
        assert "import_time_cuda_visible_devices()" in text
        assert "subprocess.run(['nvidia-smi']" not in text
