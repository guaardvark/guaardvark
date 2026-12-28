import pytest

from backend.services import hardware_policy as hp


def _nv(cap, driver=None):
    gpu = {"vendor": "nvidia", "compute_cap": cap}
    if driver is not None:
        gpu["driver"] = driver
    return gpu


def test_torch_channel_cuda13_driver_takes_cu132_from_turing_up():
    for cap in ("7.5", "8.6", "8.9", "9.0", "12.0"):
        assert hp.torch_channel(_nv(cap, "580.65.06")) == "cu132", cap


def test_torch_channel_cuda12_driver_takes_cu126():
    for cap in ("7.5", "8.9", "9.0"):
        assert hp.torch_channel(_nv(cap, "550.120")) == "cu126", cap


def test_torch_channel_blackwell_without_cuda13_driver_is_cu128():
    assert hp.torch_channel(_nv("12.0", "575.51.03")) == "cu128"
    assert hp.torch_channel(_nv("10.0")) == "cu128"


def test_torch_channel_pascal_volta_stay_on_cu126():
    # CUDA 13 wheels have no sm_60/sm_70 kernels, whatever the driver.
    assert hp.torch_channel(_nv("6.1", "595.99.02")) == "cu126"
    assert hp.torch_channel(_nv("7.0", "595.99.02")) == "cu126"


def test_torch_channel_old_driver_is_cu118():
    assert hp.torch_channel(_nv("6.1", "470.256.02")) == "cu118"
    assert hp.torch_channel(_nv("8.6", "520.61.05")) == "cu118"


def test_torch_channel_unknown_driver_is_cu126():
    assert hp.torch_channel(_nv("8.9")) == "cu126"
    assert hp.torch_channel(_nv("8.9", "N/A")) == "cu126"


def test_torch_channel_pre_pascal_is_cpu():
    assert hp.torch_channel({"vendor": "nvidia", "compute_cap": "5.2"}) == "cpu"


def test_torch_channel_amd_is_rocm():
    assert hp.torch_channel({"vendor": "amd"}) == "rocm6.3"


def test_torch_channel_amd_honors_rocm_override():
    # The rocm_whl override is the function's main value-add over a constant.
    assert hp.torch_channel({"vendor": "amd"}, rocm_whl="rocm6.2") == "rocm6.2"


def test_torch_channel_malformed_compute_cap_is_cpu():
    # Module contract promises safe degradation (never crash) on bad input.
    assert hp.torch_channel({"vendor": "nvidia", "compute_cap": "bogus"}) == "cpu"
    assert hp.torch_channel({"vendor": "nvidia", "compute_cap": ""}) == "cpu"


def test_torch_channel_no_gpu_is_cpu():
    assert hp.torch_channel({"vendor": "none"}) == "cpu"


def test_torch_channel_missing_compute_cap_is_cpu():
    # Unknown capability must degrade safely, never crash.
    assert hp.torch_channel({"vendor": "nvidia"}) == "cpu"


def test_ollama_tuning_16gb_is_single_slot_with_two_models_resident():
    t = hp.ollama_tuning({"vendor": "nvidia", "vram_mb": 16311})
    assert t["NUM_PARALLEL"] == 1
    assert t["MAX_LOADED_MODELS"] == 2
    assert t["KV_CACHE_TYPE"] == "f16"
    assert t["FLASH_ATTENTION"] == 1
    assert t["KEEP_ALIVE"] == "15m"


def test_ollama_tuning_24gb_allows_two_slots():
    t = hp.ollama_tuning({"vendor": "nvidia", "vram_mb": 24564})
    assert t["NUM_PARALLEL"] == 2
    assert t["MAX_LOADED_MODELS"] == 2
    assert t["KV_CACHE_TYPE"] == "f16"  # constant must hold on the high-VRAM branch too


def test_ollama_tuning_nvidia_forces_cuda_over_vulkan():
    # Preserve the force-CUDA hardening through the rendered drop-in path.
    assert hp.ollama_tuning({"vendor": "nvidia", "vram_mb": 16311})["VULKAN"] == 0


def test_ollama_tuning_amd_keeps_vulkan():
    assert hp.ollama_tuning({"vendor": "amd", "vram_mb": 24000})["VULKAN"] == 1


def test_ollama_tuning_no_gpu_disables_gpu_knobs():
    t = hp.ollama_tuning({"vendor": "none"})
    assert t["NUM_PARALLEL"] == 1
    assert t["FLASH_ATTENTION"] == 0
    assert t["MAX_LOADED_MODELS"] == 1
    assert t["VULKAN"] == 0
    assert "IGPU_ENABLE" not in t


def test_guaardvark_chat_without_a_card_keeps_the_embedding_model_loaded():
    none = {"vendor": "none"}
    assert hp.ollama_tuning(none, ram_gb=16, chat_install=True)["MAX_LOADED_MODELS"] == 2
    assert hp.ollama_tuning(none, ram_gb=7.6, chat_install=True)["MAX_LOADED_MODELS"] == 2
    assert hp.ollama_tuning(none, ram_gb=4, chat_install=True)["MAX_LOADED_MODELS"] == 1
    assert hp.ollama_tuning(none, chat_install=True)["MAX_LOADED_MODELS"] == 1
    assert hp.ollama_tuning(none, ram_gb=16)["MAX_LOADED_MODELS"] == 1
    card = {"vendor": "nvidia", "vram_mb": 12288}
    assert hp.ollama_tuning(card, ram_gb=16, chat_install=True) == hp.ollama_tuning(card)


def _sysfs(tmp_path, siblings, fast=None):
    cpu = tmp_path / "system" / "cpu"
    for n, shared in enumerate(siblings):
        (cpu / f"cpu{n}" / "topology").mkdir(parents=True)
        (cpu / f"cpu{n}" / "topology" / "thread_siblings_list").write_text(shared + "\n")
    (cpu / "online").write_text(f"0-{len(siblings) - 1}\n")
    if fast:
        (tmp_path / "cpu_core").mkdir()
        (tmp_path / "cpu_core" / "cpus").write_text(fast + "\n")
    return str(tmp_path)


def test_work_cores_counts_physical_fast_cores(tmp_path):
    assert hp.work_cores(_sysfs(tmp_path / "plain", ["0", "1", "2", "3"])) == 4
    assert hp.work_cores(_sysfs(tmp_path / "smt", ["0,2", "1,3", "0,2", "1,3"])) == 2
    # Two fast cores with two threads each, four slow ones.
    mixed = ["0-1", "0-1", "2-3", "2-3", "4", "5", "6", "7"]
    assert hp.work_cores(_sysfs(tmp_path / "mixed", mixed, fast="0-3")) == 2
    assert hp.work_cores(str(tmp_path / "missing")) == 0


@pytest.mark.parametrize("cores, threads", [(0, 0), (1, 0), (2, 0), (4, 3), (6, 5)])
def test_one_core_stays_free_for_other_programs(cores, threads):
    assert hp.cpu_threads(cores) == threads


@pytest.mark.parametrize("install_set, vendor, printed", [
    ("chat", "none", True), ("chat", "nvidia", False), ("", "none", False)])
def test_the_thread_count_is_for_guaardvark_chat_on_the_processor(monkeypatch, capsys, install_set, vendor, printed):
    gpu = {"vendor": vendor, "vram_mb": 16311 if vendor == "nvidia" else None}
    monkeypatch.setattr(hp, "_load_hardware", lambda: {"gpu": gpu, "ram": {"total_gb": 16}})
    monkeypatch.setattr(hp, "work_cores", lambda: 6)
    monkeypatch.setenv("GUAARDVARK_INSTALL_SET", install_set)
    assert hp.main(["ollama_env"]) == 0
    assert ('Environment="LLAMA_ARG_THREADS=5"' in capsys.readouterr().out) is printed


_INTEL_IGPU = {"vendor": "none", "integrated": {"vendor": "intel", "vulkan": True}}


def test_ollama_tuning_intel_igpu_turns_on_vulkan():
    t = hp.ollama_tuning(_INTEL_IGPU)
    assert t["VULKAN"] == 1
    assert t["IGPU_ENABLE"] == 1
    # Everything else stays on the CPU-machine values.
    assert t["NUM_PARALLEL"] == 1
    assert t["FLASH_ATTENTION"] == 0
    assert t["MAX_LOADED_MODELS"] == 1


def test_ollama_tuning_intel_igpu_also_when_intel_gpu_top_named_it():
    gpu = {"vendor": "intel", "vram_mb": None, "integrated": {"vendor": "intel", "vulkan": True}}
    assert hp.ollama_tuning(gpu)["IGPU_ENABLE"] == 1


def test_ollama_tuning_intel_igpu_without_vulkan_driver_stays_cpu():
    t = hp.ollama_tuning({"vendor": "none", "integrated": {"vendor": "intel", "vulkan": False}})
    assert t["VULKAN"] == 0
    assert "IGPU_ENABLE" not in t


def test_ollama_tuning_intel_igpu_opt_out():
    t = hp.ollama_tuning(_INTEL_IGPU, igpu=False)
    assert t["VULKAN"] == 0
    assert "IGPU_ENABLE" not in t


def test_ollama_tuning_nvidia_output_unchanged_by_igpu_support():
    # An NVIDIA box never carries IGPU_ENABLE, even with an `integrated` entry.
    gpu = {"vendor": "nvidia", "vram_mb": 16311, "integrated": {"vendor": "intel", "vulkan": True}}
    assert hp.ollama_tuning(gpu) == {
        "NUM_PARALLEL": 1, "KV_CACHE_TYPE": "f16", "FLASH_ATTENTION": 1,
        "MAX_LOADED_MODELS": 2, "KEEP_ALIVE": "15m", "VULKAN": 0,
    }


def test_ollama_env_cli_honours_the_opt_out(monkeypatch, capsys):
    monkeypatch.setattr(hp, "_load_hardware", lambda: {"gpu": dict(_INTEL_IGPU)})
    monkeypatch.setenv("GUAARDVARK_OLLAMA_IGPU", "0")
    assert hp.main(["ollama_env"]) == 0
    out = capsys.readouterr().out
    assert 'Environment="OLLAMA_VULKAN=0"' in out
    assert "IGPU_ENABLE" not in out
    monkeypatch.delenv("GUAARDVARK_OLLAMA_IGPU")
    assert hp.main(["ollama_env"]) == 0
    out = capsys.readouterr().out
    assert 'Environment="OLLAMA_VULKAN=1"' in out
    assert 'Environment="OLLAMA_IGPU_ENABLE=1"' in out


def test_ollama_tuning_nvidia_zero_vram_degrades():
    # A misconfigured detector reporting vram_mb=0 must hit the degraded path.
    t = hp.ollama_tuning({"vendor": "nvidia", "vram_mb": 0})
    assert t["FLASH_ATTENTION"] == 0
    assert t["NUM_PARALLEL"] == 1


def test_model_tier_small_for_low_ram():
    t = hp.model_tier(ram_gb=6, gpu={"vendor": "none"}, arch="x86_64")
    assert t["chat"] == "qwen3.5:4b"
    assert t["embed"] == "nomic-embed-text"


def test_model_tier_tiny_for_four_gb_boards():
    assert hp.model_tier(ram_gb=3.8, gpu={"vendor": "none"}, arch="aarch64")["chat"] == "qwen3.5:2b"


def test_model_tier_small_for_aarch64():
    t = hp.model_tier(ram_gb=32, gpu={"vendor": "none"}, arch="aarch64")
    assert t["chat"] == "qwen3.5:4b"


def test_model_tier_arm_wins_even_with_high_ram():
    # ARM forces the small tier regardless of RAM (proves the guard is unconditional).
    t = hp.model_tier(ram_gb=128, gpu={"vendor": "none"}, arch="aarch64")
    assert t["chat"] == "qwen3.5:4b"


GB10 = {"vendor": "nvidia", "vram_mb": None, "compute_cap": "12.1", "unified_memory_gb": 119.7}


def test_model_tier_standard_for_arm_with_nvidia_gpu():
    # GB10 / DGX Spark: aarch64 with an NVIDIA GPU is not a Raspberry Pi.
    assert hp.model_tier(ram_gb=119.7, gpu=GB10, arch="aarch64")["chat"] == "gemma4:12b"


def test_model_tier_small_arm_nvidia_board_stays_small():
    # A Jetson-class board with 8 GB still gets the small model, by its memory.
    jetson = {"vendor": "nvidia", "vram_mb": None, "unified_memory_gb": 7.4}
    assert hp.model_tier(ram_gb=7.4, gpu=jetson, arch="aarch64")["chat"] == "qwen3.5:4b"


def test_ollama_tuning_uses_unified_memory_when_vram_unreported():
    t = hp.ollama_tuning(GB10)
    assert t["FLASH_ATTENTION"] == 1
    assert t["NUM_PARALLEL"] == 2 and t["MAX_LOADED_MODELS"] == 2
    assert hp.gpu_memory_mb(GB10) == int(119.7 * 1024)


def test_model_tier_standard_for_normal_box():
    t = hp.model_tier(ram_gb=125, gpu={"vendor": "nvidia", "vram_mb": 16311}, arch="x86_64")
    assert t["chat"] == "gemma4:12b"
    assert t["embed"] == "nomic-embed-text"


def test_model_tier_small_when_the_card_has_no_room():
    # An 8 GB card, or no GPU, on a big machine: the standard model would not fit.
    assert hp.model_tier(ram_gb=32, gpu={"vendor": "nvidia", "vram_mb": 8188}, arch="x86_64")["chat"] == "qwen3.5:4b"
    assert hp.model_tier(ram_gb=32, gpu={"vendor": "none"}, arch="x86_64")["chat"] == "qwen3.5:4b"


def test_model_tier_apple_silicon_by_memory():
    mac = {"vendor": "apple", "accel": "mps", "vram_mb": None}
    assert hp.model_tier(ram_gb=16, gpu=mac, arch="arm64")["chat"] == "gemma4:12b"
    assert hp.model_tier(ram_gb=8, gpu=mac, arch="arm64")["chat"] == "qwen3.5:4b"


def test_is_stale_profile_flags_nvidia_without_compute_cap():
    # The exact failure on this box: an old cache lacking gpu.compute_cap.
    stale = {"gpu": {"vendor": "nvidia", "vram_mb": 16311}}  # no compute_cap
    assert hp._is_stale_profile(stale) is True


def test_is_stale_profile_flags_nvidia_without_driver():
    stale = {"gpu": {"vendor": "nvidia", "vram_mb": 16311, "compute_cap": "12.0"}}
    assert hp._is_stale_profile(stale) is True


def test_is_stale_profile_accepts_current_nvidia():
    current = {"gpu": {"vendor": "nvidia", "vram_mb": 16311, "compute_cap": "12.0",
                       "driver": "595.99.02"}}
    assert hp._is_stale_profile(current) is False


def test_is_stale_profile_accepts_non_nvidia():
    # AMD/none profiles don't depend on compute_cap, so they're never stale here.
    assert hp._is_stale_profile({"gpu": {"vendor": "amd", "vram_mb": 24000}}) is False
    assert hp._is_stale_profile({"gpu": {"vendor": "none"}}) is False


def test_load_hardware_redetects_when_cache_stale(monkeypatch, tmp_path):
    import json
    from backend.services import hardware_policy as _hp
    stale = tmp_path / "hardware.json"
    stale.write_text(json.dumps({"gpu": {"vendor": "nvidia", "vram_mb": 16311}}))
    monkeypatch.setenv("GUAARDVARK_HARDWARE_JSON", str(stale))
    sentinel = {"gpu": {"vendor": "nvidia", "vram_mb": 16311, "compute_cap": "12.0"}}
    from backend.services.hardware_detector import HardwareDetector
    monkeypatch.setattr(HardwareDetector, "detect", lambda self: sentinel)
    # Stale cache must be rejected in favor of the live detect() result.
    assert _hp._load_hardware() == sentinel


def test_load_hardware_detects_when_no_cache_file(monkeypatch, tmp_path):
    from backend.services import hardware_policy as _hp
    monkeypatch.setenv("GUAARDVARK_HARDWARE_JSON", str(tmp_path / "does_not_exist.json"))
    sentinel = {"gpu": {"vendor": "nvidia", "vram_mb": 16311, "compute_cap": "12.0"}}
    from backend.services.hardware_detector import HardwareDetector
    monkeypatch.setattr(HardwareDetector, "detect", lambda self: sentinel)
    assert _hp._load_hardware() == sentinel


def test_policy_fingerprint_stable_and_sensitive():
    hw_a = {"arch": "x86_64", "gpu": {"vendor": "nvidia", "compute_cap": "12.0", "vram_mb": 16311}}
    hw_b = {"arch": "x86_64", "gpu": {"vendor": "nvidia", "compute_cap": "8.9", "vram_mb": 16311}}
    fp_a1 = hp.policy_fingerprint(hw_a)
    fp_a2 = hp.policy_fingerprint(dict(hw_a))
    assert fp_a1 == fp_a2                 # stable for identical hardware
    assert hp.policy_fingerprint(hw_b) != fp_a1   # different compute_cap -> different channel -> different fp


def test_ollama_tuning_12gb_holds_one_model():
    t = hp.ollama_tuning({"vendor": "nvidia", "vram_mb": 12288})
    assert t["NUM_PARALLEL"] == 1
    assert t["MAX_LOADED_MODELS"] == 1


# ---- training_fit: Settings > Training libraries ---------------------------------

NVIDIA_16GB = {"vendor": "nvidia", "vram_mb": 16311, "compute_cap": "12.0"}


def test_training_is_practical_on_a_16gb_nvidia_card_with_ram():
    fit = hp.training_fit(64, NVIDIA_16GB, "x86_64")
    assert fit["practical"] is True
    assert "16 GB" in fit["reason"]


def test_training_is_practical_at_the_8gb_floor():
    assert hp.training_fit(32, {"vendor": "nvidia", "vram_mb": 7680}, "x86_64")["practical"] is True


def test_training_is_not_practical_without_a_gpu():
    fit = hp.training_fit(64, {"vendor": "none"}, "x86_64")
    assert fit["practical"] is False
    assert "No GPU" in fit["reason"]


def test_training_is_not_practical_on_a_raspberry_pi():
    assert hp.training_fit(8, {"vendor": "none"}, "aarch64")["practical"] is False


def test_training_is_not_practical_on_a_card_under_8gb():
    fit = hp.training_fit(32, {"vendor": "nvidia", "vram_mb": 6144}, "x86_64")
    assert fit["practical"] is False
    assert "6.0 GB" in fit["reason"]


def test_training_is_not_practical_when_the_gpu_memory_is_unknown():
    assert hp.training_fit(32, {"vendor": "nvidia", "vram_mb": None}, "x86_64")["practical"] is False


def test_training_is_not_practical_with_8gb_of_ram_even_on_a_big_card():
    fit = hp.training_fit(8, NVIDIA_16GB, "x86_64")
    assert fit["practical"] is False
    assert "8 GB of memory" in fit["reason"]


def test_training_names_the_gpu_vendor_it_is_not_set_up_for():
    for vendor, word in (("amd", "AMD"), ("apple", "Apple"), ("intel", "Intel")):
        fit = hp.training_fit(64, {"vendor": vendor, "vram_mb": 24576}, "x86_64")
        assert fit["practical"] is False
        assert word in fit["reason"]


def test_training_fit_tolerates_a_missing_gpu_dict():
    assert hp.training_fit(0, None, "")["practical"] is False


# ---- GPUs on the machine's own memory (GB10 / DGX Spark) -------------------

GB10 = {"vendor": "nvidia", "model": "NVIDIA GB10", "vram_mb": None, "unified_memory_gb": 119.7}


def test_shares_system_memory_only_for_an_nvidia_gpu_without_vram():
    assert hp.shares_system_memory(GB10) is True
    assert hp.shares_system_memory({"vendor": "nvidia", "vram_mb": 16376}) is False
    assert hp.shares_system_memory({"vendor": "nvidia", "vram_mb": None}) is False
    assert hp.shares_system_memory({"vendor": "apple", "unified_memory_gb": 32}) is False


def test_training_fit_reads_the_unified_pool():
    fit = hp.training_fit(119.7, GB10, "aarch64")
    assert fit["practical"] is True
    assert "sharing the machine's 120 GB" in fit["reason"]
    # A discrete card is judged exactly as before.
    assert hp.training_fit(62, {"vendor": "nvidia", "vram_mb": 16376}, "x86_64")["reason"] == \
        "NVIDIA GPU with 16 GB of memory."
    assert hp.training_fit(32, {"vendor": "nvidia", "vram_mb": None}, "x86_64")["practical"] is False


def test_unified_pool_mb_is_zero_for_a_discrete_card(monkeypatch):
    monkeypatch.setattr(hp, "_load_hardware", lambda: {"gpu": {"vendor": "nvidia", "vram_mb": 16376}})
    hp.unified_pool_mb.cache_clear()
    try:
        assert hp.unified_pool_mb() == 0
        monkeypatch.setattr(hp, "_load_hardware", lambda: {"gpu": GB10})
        hp.unified_pool_mb.cache_clear()
        assert hp.unified_pool_mb() == int(119.7 * 1024)
    finally:
        hp.unified_pool_mb.cache_clear()
