"""
GPU Orchestrator API — REST endpoints for GPU memory management.

Provides:
    GET  /api/gpu/memory/status   — VRAM usage, loaded models, tier, eviction queue
    POST /api/gpu/memory/intent   — Frontend signals route navigation intent, or a Start click (user_start)
    GET  /api/gpu/memory/tier     — Get current quality tier
    POST /api/gpu/memory/tier     — Set quality tier (speed/balanced/quality)
    POST /api/gpu/memory/evict    — Force-evict a specific model
    POST /api/gpu/memory/release-kept-image — Unload an image model kept after a batch
    POST /api/gpu/memory/release-auxiliary — Unload reranker/docling/whisper for a worker's job
    POST /api/gpu/memory/preload  — Manually preload a model
    POST /api/gpu/memory/begin-use — Pin a registered slot while it is in use
    POST /api/gpu/memory/end-use  — Drop one pin taken with begin-use
    GET  /api/gpu/memory/holder   — Who holds the GPU exclusively now, if anyone

Auto-discovered by blueprint_discovery.py.
Note: /api/gpu is already used by gpu_api.py (coordinator), so this uses /api/gpu/memory.
"""

import logging
from flask import Blueprint, jsonify, request

from backend.services.gpu_memory_orchestrator import GpuShortError

logger = logging.getLogger(__name__)

gpu_orchestrator_bp = Blueprint("gpu_orchestrator_bp", __name__, url_prefix="/api/gpu/memory")


def _get_orch():
    from backend.services.gpu_memory_orchestrator import get_orchestrator
    return get_orchestrator()


@gpu_orchestrator_bp.route("/status", methods=["GET"])
def gpu_status():
    """Full GPU memory status snapshot."""
    try:
        snapshot = _get_orch().get_registry_snapshot()
        return jsonify(snapshot), 200
    except Exception as e:
        logger.error(f"GPU status error: {e}")
        return jsonify({"error": str(e)}), 500


@gpu_orchestrator_bp.route("/holder", methods=["GET"])
def gpu_holder():
    """Who holds the GPU for an exclusive job (a video render, training), if anyone.

    Reads the in-process job gate and the cross-process lease file, the two
    places a render or training run claims the card. A plugin in its own
    process (Audio Foundry) asks before loading a model, so it waits for the
    job instead of loading beside it and running out of memory.
    """
    from backend.services.gpu_resource_policy import gpu_holder_now
    holder = gpu_holder_now()
    return jsonify({"held": holder is not None, "holder": holder}), 200


@gpu_orchestrator_bp.route("/intent", methods=["POST"])
def gpu_intent():
    """Receive navigation intent from frontend. Triggers predictive model management.

    ``user_start: true`` means a person clicked Start for the route's plugins:
    their earlier disable is lifted and the reply carries ``success``,
    ``error`` and ``started`` (see plugin_bridge.start_route_plugins).
    """
    data = request.get_json(silent=True) or {}
    route = data.get("route", "/")

    try:
        if data.get("user_start") is True:
            from backend.services.plugin_bridge import start_route_plugins
            result = start_route_plugins(route, prepare=_get_orch().prepare_for_route)
        else:
            result = _get_orch().prepare_for_route(route)
        return jsonify(result), 200
    except Exception as e:
        logger.error(f"GPU intent error: {e}")
        return jsonify({"error": str(e)}), 500


@gpu_orchestrator_bp.route("/tier", methods=["GET"])
def get_tier():
    """Get the current quality tier and its config."""
    orch = _get_orch()
    return jsonify({
        "tier": orch.get_quality_tier(),
        "config": orch.get_tier_config(),
    }), 200


@gpu_orchestrator_bp.route("/tier", methods=["POST"])
def set_tier():
    """Set the quality tier (speed / balanced / quality)."""
    data = request.get_json(silent=True) or {}
    tier = data.get("tier", "").strip().lower()

    if not tier:
        return jsonify({"error": "Missing 'tier' field"}), 400

    result = _get_orch().set_quality_tier(tier)
    status_code = 200 if result.get("success") else 400
    return jsonify(result), status_code


@gpu_orchestrator_bp.route("/evict", methods=["POST"])
def gpu_evict():
    """Force-evict a specific model from GPU memory."""
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400

    success = _get_orch().force_evict(slot_id)
    if success:
        return jsonify({"success": True, "slot_id": slot_id}), 200
    else:
        return jsonify({"success": False, "error": f"Could not evict {slot_id} (not loaded or eviction failed)"}), 404


@gpu_orchestrator_bp.route("/release-kept-image", methods=["POST"])
def gpu_release_kept_image():
    """Unload an image model kept loaded after a batch. GPU jobs in worker
    processes call this before they start (gpu_resource_policy)."""
    import sys
    from backend.services.gpu_resource_policy import kept_image_pipeline_marker

    mod = sys.modules.get("backend.services.offline_image_generator")
    gen = getattr(mod, "_generator_instance", None) if mod else None
    released = bool(gen.release_kept_pipeline()) if gen is not None else False
    if gen is None or gen.kept_model() is None:
        # Nothing is kept here, so a marker left by an earlier backend is stale.
        kept_image_pipeline_marker().unlink(missing_ok=True)
    return jsonify({"success": True, "released": released}), 200


@gpu_orchestrator_bp.route("/release-auxiliary", methods=["POST"])
def gpu_release_auxiliary():
    """Unload the reranker, docling and faster-whisper from this process and empty
    its CUDA cache. GPU jobs in worker processes call this when a booking is
    still short after their own reclaim (gpu_resource_policy). A model in use
    stays. Answers with the MB this process gave back."""
    from backend.services.gpu_resource_policy import release_auxiliary_models_here

    freed_mb = release_auxiliary_models_here()
    if freed_mb:
        # WARNING so it reaches backend.log, which keeps WARNING and up.
        logger.warning("Reclaim: gave back ~%sMB of GPU memory for a job in another process", freed_mb)
    return jsonify({"success": True, "freed_mb": freed_mb}), 200


@gpu_orchestrator_bp.route("/preload", methods=["POST"])
def gpu_preload():
    """Request preloading a model. Registers intent but actual loading is up to the caller.

    Accepts `exclusive: bool` in the body — when true, evicts ALL other
    registered models AND force-unloads any Ollama models the orchestrator
    doesn't know about (the polish flow warms Ollama via direct HTTP, which
    bypasses the orchestrator's registry, so a registry-only eviction can
    leave a hot Ollama model camping 8-10 GB of VRAM).
    """
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()
    priority = data.get("priority", 50)
    exclusive = bool(data.get("exclusive", False))

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400
    vram_mb = data.get("vram_mb")
    if vram_mb is None:
        vram_mb = _default_vram_mb(slot_id)

    try:
        # When the caller wants exclusive VRAM, drop any unregistered Ollama
        # models off the GPU first. Best-effort — failures here just log and
        # we proceed to request_model, which handles its own registry.
        if exclusive:
            _force_unload_ollama_models()

        def _request():
            return _get_orch().request_model(
                slot_id,
                vram_estimate_mb=vram_mb,
                priority=priority,
                exclusive=exclusive,
            )

        try:
            slot = _request()
        except GpuShortError:
            # The refusal is raised inside request_model, whose own reclaim does
            # not reach the models ComfyUI kept from an earlier render. Free
            # those when nothing is using them and ask once more.
            if not (exclusive and _free_idle_comfyui_if_short(int(vram_mb))):
                raise
            slot = _request()
        if exclusive:
            _free_idle_comfyui_if_short(int(vram_mb))
        return jsonify({"success": True, "slot": slot.to_dict()}), 200
    except GpuShortError as e:
        # 409, not 500: the caller must not load. No slot was registered.
        logger.info("GPU preload refused for %s: %s", slot_id, e)
        return jsonify({"error": str(e), "refused": True}), 409
    except Exception as e:
        logger.error(f"GPU preload error: {e}")
        return jsonify({"error": str(e)}), 500


def _free_idle_comfyui_if_short(vram_mb: int) -> bool:
    """Unload ComfyUI's resident models when a whole-card request finds the card
    short and no job is using them. Returns True when ComfyUI was asked.

    An exclusive request evicts the registry and Ollama; models ComfyUI kept
    from an earlier render are in neither. Never raises.
    """
    try:
        from backend.services.gpu_resource_policy import free_comfyui_vram, gpu_holder_now
        from backend.utils.gpu_check import comfyui_generating

        vram = _get_orch()._get_vram_info()
        if not vram.get("success") or vram.get("available_mb", 0) >= vram_mb:
            return False
        if gpu_holder_now() is not None or comfyui_generating():
            return False
        return free_comfyui_vram(timeout=3.0)
    except Exception as e:  # noqa: BLE001
        logger.debug("idle ComfyUI free skipped: %s", e)
        return False


def _default_vram_mb(slot_id: str) -> int:
    """VRAM to plan for when a preload names no size.

    An Ollama slot ("ollama:<model>") plans for the model's weights as Ollama
    reports them, so a caller holding a model it has not loaded yet need not
    know its size. Anything else, or an Ollama that cannot say, plans for 4000 MB.
    """
    if slot_id.lower().startswith("ollama:"):
        try:
            from backend.utils.ollama_resource_manager import get_model_info
            info = get_model_info(slot_id.split(":", 1)[1])
            if info and info.get("size_mb"):
                return int(info["size_mb"])
        except Exception as e:  # noqa: BLE001
            logger.debug("No size for %s from Ollama (%s); planning 4000 MB", slot_id, e)
    return 4000


def _force_unload_ollama_models() -> None:
    """Unload every model Ollama is currently holding.

    Ollama's `/api/ps` lists loaded models; sending a `keep_alive=0` chat
    request to each is its documented way to drop a model immediately. The
    orchestrator's normal eviction path can't do this because Ollama models
    warmed via direct HTTP (e.g. our music-prompt rewriter) don't get
    registered in the orchestrator's slot registry.

    All errors are swallowed and logged — this is a best-effort assist for
    callers asking for exclusive VRAM, not a critical correctness path.
    """
    try:
        import requests
        from backend.config import OLLAMA_BASE_URL
    except Exception as e:
        logger.warning("Force-unload Ollama: imports failed (%s); skipping", e)
        return

    try:
        ps = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=3)
        ps.raise_for_status()
        loaded = [m.get("name") for m in (ps.json() or {}).get("models", []) if m.get("name")]
    except Exception as e:
        logger.warning("Force-unload Ollama: /api/ps failed (%s); nothing to unload", e)
        return

    if not loaded:
        logger.info("Force-unload Ollama: no models currently loaded")
        return

    logger.info("Force-unload Ollama: dropping %d model(s): %s", len(loaded), ", ".join(loaded))
    for name in loaded:
        try:
            # `keep_alive: 0` evicts immediately. Empty messages keeps the call
            # cheap (no actual generation work), and stream=false makes the
            # call synchronous so we know the eviction has registered before
            # we move on to load the heavy model.
            requests.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={"model": name, "messages": [], "keep_alive": 0, "stream": False},
                timeout=10,
            )
        except Exception as e:
            logger.warning("Force-unload Ollama: %s drop failed (%s)", name, e)


@gpu_orchestrator_bp.route("/mark-loaded", methods=["POST"])
def gpu_mark_loaded():
    """Transition a slot from LOADING to LOADED — call after the model finished loading.

    Out-of-process callers (audio_foundry, future plugin services) need this
    because they ran request_model() over HTTP, ran their own load() locally,
    and now have to tell the orchestrator the load is complete.
    """
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400

    _get_orch().mark_model_loaded(slot_id)
    return jsonify({"success": True, "slot_id": slot_id}), 200


@gpu_orchestrator_bp.route("/release", methods=["POST"])
def gpu_release():
    """Mark a model as no longer in active use. Does not unload — starts the eviction timer."""
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400

    _get_orch().release_model(slot_id)
    return jsonify({"success": True, "slot_id": slot_id}), 200


@gpu_orchestrator_bp.route("/begin-use", methods=["POST"])
def gpu_begin_use():
    """Pin a registered slot while an out-of-process caller is using it.

    A pinned slot is not idle-evicted and the orchestrator refuses to unload
    it to make room. Every begin-use is paired with an end-use; the swarm
    plugin pins the Ollama model a local agent runs for as long as the agent
    runs. 404 when the slot is not registered: preload it first.
    """
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400

    if not _get_orch().begin_use(slot_id):
        return jsonify({"success": False, "error": f"{slot_id} is not registered; preload it first"}), 404
    if slot_id.lower().startswith("ollama:"):
        # With job order on, GPU jobs that would unload Ollama wait for this
        # hold (or the person's Run now) instead of evicting the agent's model.
        from backend.services import job_arbiter
        job_arbiter.record_hold(slot_id, holder=(data.get("holder") or None))
    return jsonify({"success": True, "slot_id": slot_id}), 200


@gpu_orchestrator_bp.route("/end-use", methods=["POST"])
def gpu_end_use():
    """Drop one pin taken with begin-use."""
    data = request.get_json(silent=True) or {}
    slot_id = data.get("slot_id", "").strip()

    if not slot_id:
        return jsonify({"error": "Missing 'slot_id' field"}), 400

    orch = _get_orch()
    orch.end_use(slot_id)
    if slot_id.lower().startswith("ollama:") and orch.pins(slot_id) == 0:
        from backend.services import job_arbiter
        job_arbiter.drop_hold(slot_id)
    return jsonify({"success": True, "slot_id": slot_id}), 200
