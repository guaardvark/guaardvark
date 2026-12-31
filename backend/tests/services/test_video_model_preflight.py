import pytest

from backend.services import video_model_registry as vmr


@pytest.fixture(autouse=True)
def _a_machine_with_a_card(monkeypatch):
    """These models are asked for on a machine that has a graphics card, whatever runs the tests."""
    from backend.services import video_model_registry
    monkeypatch.setattr(video_model_registry, "_no_gpu_hardware", lambda: False)


def test_preflight_unknown_model():
    ok, err = vmr.preflight_video_model("not-a-model")
    assert ok is False
    assert "Unknown" in err


def test_preflight_wan_requires_install(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: False)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    ok, err = vmr.preflight_video_model("wan22-5b")
    assert ok is False
    assert "not installed" in err.lower()


def test_preflight_wan_requires_comfy(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: False)
    ok, err = vmr.preflight_video_model("wan22-5b")
    assert ok is False
    assert "comfyui" in err.lower()


def test_preflight_wan_ok(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    ok, err = vmr.preflight_video_model("wan22-5b")
    assert ok is True
    assert err == ""


def test_default_models_are_wan_5b():
    assert vmr.DEFAULT_T2V_MODEL == "wan22-5b"
    assert vmr.DEFAULT_I2V_MODEL == "wan22-5b"


def test_preflight_ltx25_requires_install(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: False)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    ok, err = vmr.preflight_video_model("ltx25-distilled-int8")
    assert ok is False
    assert "not installed" in err.lower()


def test_preflight_ltx25_requires_companion(monkeypatch):
    def _installed(mid):
        return mid == "ltx25-distilled-int8"

    monkeypatch.setattr(vmr, "is_model_installed", _installed)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    ok, err = vmr.preflight_video_model("ltx25-distilled-int8")
    assert ok is False
    assert "companion" in err.lower()


def test_preflight_ltx25_requires_comfy32(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: False)
    ok, err = vmr.preflight_video_model("ltx25-distilled-int8")
    assert ok is False
    assert "0.32" in err


def test_preflight_ltx23_comfy_message_unchanged(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: False)
    ok, err = vmr.preflight_video_model("ltx23-distilled-fp8")
    assert ok is False
    assert "2.3" in err
    assert "0.32" not in err


def test_preflight_ltx25_ok(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    ok, err = vmr.preflight_video_model("ltx25-distilled-int8")
    assert ok is True
    assert err == ""

# ---- prepare_video_model: start ComfyUI when that is all that is missing ----
@pytest.fixture
def bridge(monkeypatch):
    from backend.services import plugin_bridge

    calls = []
    state = {"up": False}
    monkeypatch.setattr(plugin_bridge, "auto_orchestrator_enabled", lambda: True)

    def ensure(context, stage, **kw):
        calls.append((context, stage))
        state["up"] = True

    monkeypatch.setattr(plugin_bridge, "ensure_plugins_for_stage", ensure)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: state["up"])
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    return plugin_bridge, calls, state


def test_prepare_starts_comfyui_and_passes(bridge):
    _, calls, _ = bridge
    ok, err = vmr.prepare_video_model("wan22-14b")
    assert ok is True and err == ""
    assert calls == [("video", "generating")]


def test_prepare_says_there_is_no_card_before_asking_for_an_install(bridge, monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: False)
    monkeypatch.setattr(vmr, "_no_gpu_hardware", lambda: True)
    ready, err = vmr.prepare_video_model("wan22-5b")
    assert not ready and str(err) == vmr.NO_VIDEO_GPU_MESSAGE
    assert "not installed" not in err


def test_prepare_does_nothing_when_ready(bridge):
    _, calls, state = bridge
    state["up"] = True
    assert vmr.prepare_video_model("wan22-14b") == (True, "")
    assert calls == []


def test_prepare_never_starts_for_a_missing_model(bridge, monkeypatch):
    _, calls, _ = bridge
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: False)
    ok, err = vmr.prepare_video_model("wan22-14b")
    assert ok is False and "not installed" in err.lower()
    assert calls == []


def test_prepare_respects_the_orchestrator_switch(bridge, monkeypatch):
    plugin_bridge, calls, _ = bridge
    monkeypatch.setattr(plugin_bridge, "auto_orchestrator_enabled", lambda: False)
    ok, err = vmr.prepare_video_model("wan22-14b")
    assert ok is False and "Start the ComfyUI plugin" in err
    assert calls == []


def test_prepare_reports_a_refused_start(bridge, monkeypatch):
    plugin_bridge, _, _ = bridge

    def refuse(context, stage, **kw):
        raise plugin_bridge.PluginUnavailable("plugin 'comfyui' is user-disabled")

    monkeypatch.setattr(plugin_bridge, "ensure_plugins_for_stage", refuse)
    ok, err = vmr.prepare_video_model("wan22-14b")
    assert ok is False and "user-disabled" in err


def test_prepare_refuses_without_a_start_when_comfyui_is_not_installed(bridge, monkeypatch):
    from backend.services import comfyui_update_service as cus
    from backend.services.job_types import RenderErrorKind, describe_failure, failure_kind
    _, calls, _ = bridge
    missing = {"code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
               "installable": True, "installing": False}
    monkeypatch.setattr(cus, "not_installed", lambda **kw: missing)

    ok, err = vmr.prepare_video_model("wan22-14b")

    assert ok is False and str(err) == cus.NOT_INSTALLED_MESSAGE
    assert calls == []
    # Still COMFYUI_DOWN for every reader of the kind; the record says a start or a wait cannot help.
    assert failure_kind(err) == RenderErrorKind.COMFYUI_DOWN
    record = describe_failure(failure_kind(err), err)
    assert (record["label"], record["action"], record["retryable"]) == ("ComfyUI not installed", "", False)
    assert record["code"] == cus.NOT_INSTALLED_CODE and record["installable"] is True


def test_a_stopped_comfyui_keeps_its_own_record():
    from backend.services.job_types import RenderErrorKind, RenderFailure, describe_failure
    record = describe_failure(RenderErrorKind.COMFYUI_DOWN, RenderFailure(RenderErrorKind.COMFYUI_DOWN, "down"))
    assert record["label"] == "ComfyUI not running" and record["retryable"] is True and "code" not in record


# ---- frame interpolation needs the RIFE weights, a plain render does not ----
@pytest.mark.real_rife_check
def test_interpolation_without_rife_is_refused_before_the_render(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: m != vmr.RIFE_ENTRY)
    assert vmr.interpolation_refusal(1) is None
    refused = vmr.interpolation_refusal(2)
    assert refused and "RIFE" in str(refused) and "Manage Video Models" in str(refused)


@pytest.mark.real_rife_check
def test_interpolation_with_rife_installed_is_allowed(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    assert vmr.interpolation_refusal(2) is None


# ---- the 2x upscale needs its model, a plain render does not ----
@pytest.mark.real_rife_check
def test_upscale_without_its_model_is_refused_before_the_render(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: m != vmr.UPSCALER_ENTRY)
    assert vmr.upscale_refusal(False) is None
    refused = vmr.upscale_refusal(True)
    assert refused and "Real-ESRGAN" in str(refused) and "Manage Video Models" in str(refused)


@pytest.mark.real_rife_check
def test_upscale_with_its_model_installed_is_allowed(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    assert vmr.upscale_refusal(True) is None


# ---- Fix anatomy needs CodeFormer and its node, a plain render does not ----
def test_face_restore_without_codeformer_is_refused_before_the_render(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: m != "facerestore-facedetection")
    monkeypatch.setattr(vmr, "custom_node_on_disk", lambda name: True)
    assert vmr.face_restore_refusal(False) is None
    refused = vmr.face_restore_refusal(True)
    assert refused and "CodeFormer" in str(refused) and "Manage Video Models" in str(refused)
    assert refused.kind.value == "model_not_installed"


def test_face_restore_without_its_node_names_the_step(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    monkeypatch.setattr(vmr, "custom_node_on_disk", lambda name: False)
    refused = vmr.face_restore_refusal(True)
    assert refused and "facerestore_cf" in str(refused) and "restart the ComfyUI plugin" in str(refused)
    assert refused.kind.value == "node_missing"


def test_face_restore_with_everything_installed_is_allowed(monkeypatch):
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: True)
    monkeypatch.setattr(vmr, "custom_node_on_disk", lambda name: True)
    assert vmr.face_restore_refusal(True) is None


def test_prepare_refuses_face_restore_before_comfyui_is_started(monkeypatch):
    monkeypatch.setattr(vmr, "preflight_video_model", lambda m: (True, ""))
    monkeypatch.setattr(vmr, "is_model_installed", lambda m: m != vmr.FACE_RESTORE_ENTRY)
    ready, why = vmr.prepare_video_model("wan22-5b", face_restore=True)
    assert ready is False and "CodeFormer" in str(why)
    assert vmr.prepare_video_model("wan22-5b") == (True, "")


def test_every_video_model_install_brings_the_upscaler():
    for model_id, entry in vmr.VIDEO_MODEL_REGISTRY.items():
        if entry.get("type") in vmr.GENERATION_TYPES:
            assert vmr.UPSCALER_ENTRY in vmr.download_plan(model_id), model_id
            assert vmr.UPSCALER_ENTRY not in vmr.install_plan(model_id), model_id


def test_a_missing_comfyui_keeps_its_own_failure_through_the_stopped_service_wording():
    """comfyui_down_failure rewrites a stopped ComfyUI's sentence; the failure
    for a ComfyUI that is not installed already names the Install and carries
    the code a page acts on, so it passes through as it is."""
    from backend.services import video_model_registry as vmr
    missing = {"code": "COMFYUI_NOT_INSTALLED", "installable": True, "installing": False,
               "message": "ComfyUI is not installed yet. Install it with the Install button."}
    failure = vmr.comfyui_not_installed_failure(missing)
    out = vmr.comfyui_down_failure(failure, "audio")
    assert out is failure
    assert str(out) == missing["message"]
    assert out.comfyui["code"] == "COMFYUI_NOT_INSTALLED"


_MISSING = {"code": "COMFYUI_NOT_INSTALLED", "installable": True, "installing": False,
            "message": "ComfyUI is not installed yet. Install it with the Install button."}


def test_a_stopped_comfyui_error_names_the_install_and_carries_the_code_when_there_is_no_comfyui(monkeypatch):
    """A route that only preflights (job-service start off) gets the plain
    "Start the ComfyUI plugin" error; with no ComfyUI to start, the sentence
    every tool gives becomes the not-installed failure a page can act on."""
    from backend.services import comfyui_update_service as cus
    from backend.services.job_types import RenderErrorKind, RenderFailure
    monkeypatch.setattr(cus, "not_installed", lambda **kw: dict(_MISSING))
    stopped = RenderFailure(RenderErrorKind.COMFYUI_DOWN, "Wan 2.2 5B requires ComfyUI. Start the ComfyUI plugin, then retry.")
    out = vmr.comfyui_down_failure(stopped, "audio")
    assert str(out) == _MISSING["message"]
    assert out.comfyui["code"] == "COMFYUI_NOT_INSTALLED" and out.kind == RenderErrorKind.COMFYUI_DOWN


def test_comfyui_missing_for_asks_only_for_a_model_that_is_ready_but_for_comfyui(monkeypatch):
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cus, "not_installed", lambda **kw: dict(_MISSING))
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: False)
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    assert vmr.comfyui_missing_for("wan22-5b")["code"] == "COMFYUI_NOT_INSTALLED"
    # A model that is not installed is refused by its own install hint, not by this.
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: False)
    assert vmr.comfyui_missing_for("wan22-5b") is None
    # ComfyUI is here and only stopped: nothing is missing.
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(cus, "not_installed", lambda **kw: None)
    assert vmr.comfyui_missing_for("wan22-5b") is None


def test_the_video_routes_answer_a_missing_comfyui_with_409_and_other_refusals_with_400():
    from flask import Flask
    from backend.api.batch_video_generation_api import _failure_response
    with Flask(__name__).app_context():
        response, status = _failure_response(vmr.comfyui_not_installed_failure(_MISSING))
        assert status == 409 and response.get_json()["error"]["code"] == "COMFYUI_NOT_INSTALLED"
        assert response.get_json()["error"]["details"]["failure"]["installable"] is True
        assert _failure_response("The clip needs a prompt.")[1] == 400


def test_a_missing_comfyui_is_named_before_an_extra_that_runs_in_it(monkeypatch):
    """On a fresh install both ComfyUI and the RIFE weights are missing: the
    smoothing weights are no use without ComfyUI, so ComfyUI is the first
    refusal. With ComfyUI installed and only stopped, the extra is still
    refused before ComfyUI is started for nothing."""
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(vmr, "is_model_installed", lambda _m: True)
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: False)
    monkeypatch.setattr(vmr, "interpolation_refusal", lambda multiplier: "Smoother motion needs the RIFE weights.")
    monkeypatch.setattr(cus, "not_installed", lambda **kw: dict(_MISSING))
    ready, err = vmr.prepare_video_model("wan22-5b", interpolation=2)
    assert ready is False and err.comfyui["code"] == "COMFYUI_NOT_INSTALLED"

    monkeypatch.setattr(cus, "not_installed", lambda **kw: None)
    assert vmr.prepare_video_model("wan22-5b", interpolation=2) == (False, "Smoother motion needs the RIFE weights.")
    # ComfyUI running: its install state is not even asked.
    monkeypatch.setattr(vmr, "_comfyui_reachable", lambda: True)
    monkeypatch.setattr(cus, "not_installed", lambda **kw: pytest.fail("not asked while ComfyUI answers"))
    assert vmr.prepare_video_model("wan22-5b", interpolation=2) == (False, "Smoother motion needs the RIFE weights.")

