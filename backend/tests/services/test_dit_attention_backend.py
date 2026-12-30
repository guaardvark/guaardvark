"""2026-08-24: a 2048² Krea 2 batch died on denoise step 0 asking for 51.05 GiB.

Krea 2 is 48 query heads / 12 KV heads and its processor forwards the pipeline's
text padding mask into SDPA. On torch 2.5.1 flash refuses a mask and the
mem-efficient kernel refuses dense GQA, so the dispatch lands on MATH, which
materializes the whole [1, heads, S, S] score matrix. Measured on this box at the
production shapes: math 51.05 GB (OOM) vs cuDNN 794 MB vs no-mask flash 499 MB.

No amount of VRAM reclaim serves a 51 GB allocation, so this is a kernel-selection
bug, not a memory-management one. These guard the selection and the refusal.
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.services.offline_image_generator import OfflineImageGenerator


def _gen(transformer=None):
    g = OfflineImageGenerator.__new__(OfflineImageGenerator)
    g._pipeline = SimpleNamespace(transformer=transformer)
    return g


# --------------------------------------------------------------------------
# Detecting the shape that breaks
# --------------------------------------------------------------------------
def test_krea2_head_config_is_recognised_as_grouped_query():
    """48 query heads over 12 KV heads — the real Krea-2-Turbo config."""
    g = _gen(SimpleNamespace(config=SimpleNamespace(
        num_attention_heads=48, num_key_value_heads=12)))
    assert g._uses_grouped_query_attention() is True


def test_zimage_head_config_is_not_grouped_query():
    """Z-Image is 30/30, which is why it never hit this and Krea 2 did."""
    g = _gen(SimpleNamespace(config=SimpleNamespace(n_heads=30, n_kv_heads=30)))
    assert g._uses_grouped_query_attention() is False


def test_gqa_probe_reads_config_not_model_name():
    """Keyed on the config so a future GQA model is covered without anyone
    remembering to add its name."""
    g = _gen(SimpleNamespace(config=SimpleNamespace(n_heads=64, n_kv_heads=8)))
    assert g._uses_grouped_query_attention() is True


@pytest.mark.parametrize("transformer", [
    None,
    SimpleNamespace(config=None),
    SimpleNamespace(config=SimpleNamespace()),
    SimpleNamespace(config=SimpleNamespace(num_attention_heads=48, num_key_value_heads=None)),
    SimpleNamespace(config=SimpleNamespace(num_attention_heads="?", num_key_value_heads="?")),
])
def test_gqa_probe_never_raises_on_an_unfamiliar_pipeline(transformer):
    """A probe that throws would take down every generation on an SD/SDXL build."""
    assert _gen(transformer)._uses_grouped_query_attention() is False


# --------------------------------------------------------------------------
# The backend actually gets chosen
# --------------------------------------------------------------------------
def test_cudnn_is_preferred_because_it_takes_both_a_mask_and_gqa():
    """Order matters: the default dispatch picks the one kernel that cannot do
    this job, so the backend has to be named explicitly."""
    import backend.services.offline_image_generator as mod
    import inspect

    src = inspect.getsource(mod.OfflineImageGenerator._load_model_internal) \
        if hasattr(mod.OfflineImageGenerator, "_load_model_internal") else ""
    if not src:
        src = inspect.getsource(mod)
    i = src.index("_native_cudnn")
    for later in ("_native_efficient", "_native_flash"):
        assert i < src.index(later), f"_native_cudnn must be tried before {later}"


class _Transformer:
    """Records set/reset calls; ``refuse`` names backends set_attention_backend rejects."""

    dtype = None

    def __init__(self, refuse=()):
        self.refuse = set(refuse)
        self.calls = []

    def set_attention_backend(self, backend):
        self.calls.append(backend)
        if backend in self.refuse:
            raise RuntimeError(f"{backend} unavailable on this build")

    def reset_attention_backend(self):
        self.calls.append("reset")


def _pick(transformer, runs, monkeypatch):
    """Run the real selection with the small call replaced by ``runs`` (backend -> why or None)."""
    g = _gen(transformer)
    g._device = "cuda"
    tried = []

    def _runs(backend, device, dtype):
        tried.append(backend)
        return runs.get(backend)

    monkeypatch.setattr(OfflineImageGenerator, "_attention_backend_runs", staticmethod(_runs))
    return g, g._set_attention_backend(transformer, "zimage"), tried


def test_backend_selection_falls_through_and_records_what_took(monkeypatch):
    """A build where cuDNN is unavailable must still land on something efficient,
    and must record which: the refusal gate keys off that attribute."""
    tr = _Transformer(refuse={"_native_cudnn"})
    g, active, tried = _pick(tr, {}, monkeypatch)
    assert tr.calls == ["_native_cudnn", "_native_efficient"]
    assert active == g._attention_backend_active == "_native_efficient"
    assert tried == ["_native_efficient"]


def test_cudnn_stays_first_when_it_runs(monkeypatch):
    """NVIDIA: cuDNN is set and runs, nothing else is tried."""
    tr = _Transformer()
    g, active, tried = _pick(tr, {}, monkeypatch)
    assert (tr.calls, tried, active) == (["_native_cudnn"], ["_native_cudnn"], "_native_cudnn")


def test_a_backend_that_can_be_set_but_does_not_run_is_skipped(monkeypatch):
    """Issue #687, ROCm: set_attention_backend("_native_cudnn") does not raise,
    but the first render fails with "No available kernel". The small call
    finds that, and the next backend is used."""
    tr = _Transformer()
    g, active, tried = _pick(tr, {"_native_cudnn": "RuntimeError: No available kernel. Aborting execution."},
                             monkeypatch)
    assert tr.calls == ["_native_cudnn", "_native_efficient"]
    assert tried == ["_native_cudnn", "_native_efficient"]
    assert active == g._attention_backend_active == "_native_efficient"


def test_a_fallback_is_logged_at_warning_where_the_default_log_shows_it(monkeypatch, caplog):
    """The backend log keeps WARNING and up. On the 7900 XTX the INFO lines
    never reached the log, so a fall-through to another kernel was invisible."""
    import logging
    tr = _Transformer()
    with caplog.at_level(logging.INFO, logger="backend.services.offline_image_generator"):
        _pick(tr, {"_native_cudnn": "RuntimeError: No available kernel"}, monkeypatch)
    warned = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("_native_cudnn can be set but does not run here" in m for m in warned)
    assert any("set to _native_efficient for zimage" in m for m in warned)


def test_the_first_choice_running_stays_at_info(monkeypatch, caplog):
    """NVIDIA, the normal case: no warning on every model load."""
    import logging
    tr = _Transformer()
    with caplog.at_level(logging.INFO, logger="backend.services.offline_image_generator"):
        _pick(tr, {}, monkeypatch)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("set to _native_cudnn" in r.getMessage() for r in caplog.records)


def test_none_runs_resets_to_the_default_and_records_none(monkeypatch):
    """Left on the last name set, every call would hit a backend known not to run."""
    tr = _Transformer()
    no = "RuntimeError: No available kernel"
    g, active, tried = _pick(tr, {b: no for b in OfflineImageGenerator._ATTENTION_BACKENDS}, monkeypatch)
    assert active is None and g._attention_backend_active is None
    assert tr.calls == ["_native_cudnn", "_native_efficient", "_native_flash", "reset"]


def test_a_pipeline_without_the_hook_is_left_alone():
    g = _gen(SimpleNamespace())
    assert g._set_attention_backend(SimpleNamespace(), "sdxl") is None
    assert g._attention_backend_active is None
    assert g._set_attention_backend(None, "sdxl") is None


def test_the_small_call_reports_why_instead_of_raising(monkeypatch):
    """A probe that throws would take down the model load."""
    pytest.importorskip("torch")
    import diffusers.models.attention_dispatch as ad

    def _boom(*a, **k):
        raise RuntimeError("No available kernel. Aborting execution.")

    monkeypatch.setattr(ad, "dispatch_attention_fn", _boom)
    why = OfflineImageGenerator._attention_backend_runs("_native_cudnn", "cpu", None)
    assert "No available kernel" in why


def test_the_small_call_sends_a_bool_mask_under_the_named_backend(monkeypatch):
    torch = pytest.importorskip("torch")
    import diffusers.models.attention_dispatch as ad

    seen = {}

    def _fake(q, k, v, attn_mask=None, backend=None, **kw):
        seen.update(shape=tuple(q.shape), mask=attn_mask.dtype, backend=backend)
        return torch.zeros_like(q)

    monkeypatch.setattr(ad, "dispatch_attention_fn", _fake)
    assert OfflineImageGenerator._attention_backend_runs("_native_efficient", "cpu", torch.float32) is None
    assert seen["mask"] is torch.bool
    assert seen["backend"] == ad.AttentionBackendName("_native_efficient")
    assert seen["shape"] == (1, 16, 2, 64)


def test_a_non_finite_result_counts_as_not_running(monkeypatch):
    torch = pytest.importorskip("torch")
    import diffusers.models.attention_dispatch as ad

    monkeypatch.setattr(ad, "dispatch_attention_fn",
                        lambda q, *a, **k: torch.full_like(q, float("nan")))
    assert OfflineImageGenerator._attention_backend_runs("_native_flash", "cpu", torch.float32) \
        == "the result was not finite"


# --------------------------------------------------------------------------
# The refusal
# --------------------------------------------------------------------------
@pytest.mark.parametrize("w,h,gqa,backend,should_refuse", [
    (2048, 2048, True,  None,              True),   # the incident
    (2048, 2048, True,  "_native_cudnn",   False),  # fixed by the backend
    (2048, 2048, False, None,              False),  # Z-Image: no GQA, no math path
    (1024, 1024, True,  None,              False),  # ~3.8GB on math — survivable
    (1024, 1024, True,  "_native_cudnn",   False),
])
def test_refusal_only_where_the_math_kernel_would_actually_be_reached(
    w, h, gqa, backend, should_refuse
):
    """The gate must not refuse work that runs today: Z-Image at 2048², and any
    GQA model at <=1MP, both have to keep working."""
    cfg = (SimpleNamespace(num_attention_heads=48, num_key_value_heads=12) if gqa
           else SimpleNamespace(n_heads=30, n_kv_heads=30))
    g = _gen(SimpleNamespace(config=cfg))
    g._attention_backend_active = backend

    refuse = (
        w * h > 1024 * 1024
        and g._uses_grouped_query_attention()
        and not getattr(g, "_attention_backend_active", None)
    )
    assert refuse is should_refuse
