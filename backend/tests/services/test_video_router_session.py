"""Direct callers of the router get a GPU session around each clip."""
from backend.services import video_generation_router as vgr
from backend.services.comfyui_video_generator import VideoGenerationRequest, VideoGenerationResult


def test_router_wraps_generation_in_a_budgeted_session(monkeypatch):
    calls = {}

    class _Session:
        def __enter__(self):
            calls["entered"] = True
            return True

        def __exit__(self, *a):
            calls["exited"] = True
            return False

    def _gpu_session(kind, op_id, **kw):
        calls["kind"] = kind
        calls["op_id"] = op_id
        calls["kw"] = kw
        return _Session()

    import backend.services.gpu_resource_policy as grp
    monkeypatch.setattr(grp, "gpu_session", _gpu_session)

    class _Gen:
        def generate_video(self, request):
            assert calls.get("entered")
            return VideoGenerationResult(success=True, video_path="x.mp4")

    router = vgr.VideoGenerationRouter.__new__(vgr.VideoGenerationRouter)
    import threading
    router._gen_count_lock = threading.Lock()
    router._active_generation_count = 0
    router._cancel_idle_shutdown = lambda: None
    router._schedule_idle_shutdown = lambda: None
    router.get_active_generator = lambda: _Gen()

    result = router.generate_video(VideoGenerationRequest(model="minimax-h3-int8", metadata={"item_id": "it1"}))
    assert result.success
    assert calls["op_id"] == "router:minimax-h3-int8:it1"
    assert calls["kw"]["evict_ollama"] is True and calls["kw"]["free_comfyui"] is False
    assert calls["kw"]["on_busy"] == "register"  # a held gate degrades, never refuses the clip
    assert calls["kw"]["vram_estimate_mb"] == 11000
    assert calls["exited"] is True


def test_batch_item_workers_adopt_the_outer_session():
    import inspect
    from backend.services import batch_video_generator as bvg
    src = inspect.getsource(bvg.BatchVideoGenerator)
    assert "adopt_gpu_session" in src
    assert "_process_item_adopted" in src


# ---- Fix anatomy's readiness is read from disk, with ComfyUI up or down ----
def _status(monkeypatch, *, running, on_disk, loaded=False, model=True):
    import threading
    from backend.services import comfyui_video_generator as cvg
    from backend.services import video_model_registry as vmr

    monkeypatch.setattr(vmr, "is_plan_installed", lambda model_id: model)
    monkeypatch.setattr(vmr, "custom_node_on_disk", lambda name: on_disk)

    class _Gen:
        def comfy_node_available(self, class_type):
            return loaded

    monkeypatch.setattr(cvg, "ComfyUIVideoGenerator", _Gen)
    router = vgr.VideoGenerationRouter.__new__(vgr.VideoGenerationRouter)
    router._backend_pref = "auto"
    router._gen_count_lock = threading.Lock()
    router._active_generation_count = 0
    router._check_comfyui = lambda: running
    return router.get_status()


def test_face_restore_is_ready_with_comfyui_stopped_when_its_node_is_on_disk(monkeypatch):
    status = _status(monkeypatch, running=False, on_disk=True)
    assert status["face_restore_node_state"] == "on_disk"
    assert status["face_restore_node_available"] is True
    assert status["face_restore_model_ready"] is True and status["face_restore_available"] is True


def test_face_restore_node_states_name_what_a_start_or_restart_would_do(monkeypatch):
    assert _status(monkeypatch, running=False, on_disk=False)["face_restore_node_state"] == "missing"
    assert _status(monkeypatch, running=True, on_disk=False)["face_restore_node_state"] == "missing"
    not_loaded = _status(monkeypatch, running=True, on_disk=True)
    assert not_loaded["face_restore_node_state"] == "not_loaded"
    assert not_loaded["face_restore_node_available"] is False
    assert _status(monkeypatch, running=True, on_disk=True, loaded=True)["face_restore_node_state"] == "loaded"


def test_codeformer_missing_is_reported_while_comfyui_is_stopped(monkeypatch):
    status = _status(monkeypatch, running=False, on_disk=True, model=False)
    assert status["face_restore_model_ready"] is False and status["face_restore_available"] is False
