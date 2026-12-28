# backend/api/model_api.py
# Version 1.5: Added model unloading, caching, and memory management.

import gc
import logging
import threading
import time
from functools import lru_cache

import requests
from flask import Blueprint, current_app, request, jsonify, copy_current_request_context
from backend.utils.response_utils import success_response, error_response
from backend.socketio_instance import socketio

# Model list cache with TTL
_model_list_cache = {"models": None, "timestamp": 0}
MODEL_LIST_CACHE_TTL = 30  # seconds

# Outage tracker — log Ollama connection failures once per outage instead of
# on every poll. Without this, a 14-minute Ollama startup race fills the log
# with dozens of identical ERROR + connection-refused stacktraces.
_ollama_status_lock = threading.Lock()
_ollama_status = {"down_since": None, "logged_failure": False}


def _on_ollama_failure(err: Exception, op: str) -> None:
    with _ollama_status_lock:
        first = not _ollama_status["logged_failure"]
        _ollama_status["logged_failure"] = True
        if _ollama_status["down_since"] is None:
            _ollama_status["down_since"] = time.time()
    if first:
        logger.error(f"Could not connect to Ollama API ({op}): {err}")
    else:
        logger.debug(f"Ollama still down ({op}): {err}")


def _on_ollama_success() -> None:
    with _ollama_status_lock:
        if not _ollama_status["logged_failure"]:
            return
        outage_started = _ollama_status["down_since"]
        _ollama_status["down_since"] = None
        _ollama_status["logged_failure"] = False
    if outage_started is not None:
        outage_s = time.time() - outage_started
        logger.info(f"Ollama API recovered after {outage_s:.1f}s outage")

# --- LlamaIndex Imports ---
try:
    from llama_index.core import PromptTemplate, Settings
    # Import base engines for type checking if needed, not for creation here
    from llama_index.core.base.base_query_engine import BaseQueryEngine
    from llama_index.core.chat_engine.types import BaseChatEngine
    from llama_index.llms.ollama import Ollama

    llama_index_available = True
except ImportError:
    logging.getLogger(__name__).error(
        "LlamaIndex components not fully available in model_api."
    )
    Settings = PromptTemplate = Ollama = BaseQueryEngine = BaseChatEngine = None
    llama_index_available = False

# --- Local Imports ---
try:
    from backend.config import OLLAMA_BASE_URL  # Import base URL
    from backend.models import Setting, db  # Import Setting model
    from backend.utils import prompt_utils

    local_imports_ok = True
except ImportError as e:
    logging.getLogger(__name__).error(
        f"Failed to import local models/utils in model_api: {e}"
    )
    db = Setting = prompt_utils = None
    OLLAMA_BASE_URL = "http://127.0.0.1:11434"  # Fallback
    local_imports_ok = False

model_bp = Blueprint("model_api", __name__, url_prefix="/api/model")
logger = logging.getLogger(__name__)


def unload_model_from_ollama(model_name: str) -> bool:
    """
    Unload a model from Ollama's memory by sending a request with keep_alive=0.
    This frees up GPU/RAM memory held by the model.

    Args:
        model_name: The name of the model to unload (e.g., "llama3.2:latest")

    Returns:
        True if unload was successful, False otherwise
    """
    if not model_name:
        return False

    try:
        # Send a generate request with keep_alive=0 to unload the model.
        # Use num_ctx=1 to prevent Ollama from allocating a large KV cache
        # just to immediately discard the model.
        unload_url = f"{OLLAMA_BASE_URL}/api/generate"
        response = requests.post(
            unload_url,
            json={
                "model": model_name,
                "prompt": "",
                "keep_alive": 0,  # Unload immediately
                "options": {"num_ctx": 1}
            },
            timeout=30
        )

        if response.ok:
            logger.info(f"Successfully unloaded model '{model_name}' from Ollama memory")
            return True
        else:
            logger.warning(f"Failed to unload model '{model_name}': {response.status_code} {response.text}")
            return False

    except requests.exceptions.RequestException as e:
        logger.warning(f"Error unloading model '{model_name}': {e}")
        return False


def get_loaded_models() -> list:
    """
    Get list of currently loaded models from Ollama.

    Returns:
        List of model info dicts, or empty list on error
    """
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=3)
        if response.ok:
            _on_ollama_success()
            data = response.json()
            return data.get("models", [])
    except requests.exceptions.RequestException as e:
        _on_ollama_failure(e, "/api/ps")
    return []


def unload_all_except(keep_model: str = None) -> int:
    """
    Unload all loaded models except the specified one.

    Args:
        keep_model: Model name to keep loaded (optional)

    Returns:
        Number of models unloaded
    """
    loaded = get_loaded_models()
    unloaded_count = 0

    for model_info in loaded:
        model_name = model_info.get("name", "")
        if keep_model and model_name.lower() == keep_model.lower():
            continue
        if unload_model_from_ollama(model_name):
            unloaded_count += 1

    if unloaded_count > 0:
        logger.info(f"Unloaded {unloaded_count} models from Ollama memory")

    return unloaded_count


# Embedding-model names, for a model Ollama cannot describe.
_EMBEDDING_NAME_PATTERNS = ("embed", "nomic-embed", "all-minilm", "bge", "gte", "e5-", "mxbai-embed")


def _ollama_model_kind(name: str) -> str:
    """"chat", "embedding" or "decision" for an installed Ollama model.

    Ollama's capability list decides when it can describe the model, whatever
    the name: a llamacpp:<digest> alias of an embedding model is still an
    embedding model, and a decision model (capability "decision", e.g. nimble,
    tev1) answers with a label, not a chat reply. The name rules answer only
    when Ollama cannot describe it.
    """
    from backend.services.model_capabilities import capabilities_for, decides_by_name
    try:
        rec = capabilities_for(name, with_vision=False)
    except Exception:  # noqa: BLE001 - fall back to the name rules
        rec = None
    if rec is not None and rec.exists and rec.capabilities:
        if rec.embedding:
            return "embedding"
        return "decision" if rec.decision else "chat"
    lower = (name or "").lower()
    if any(pattern in lower for pattern in _EMBEDDING_NAME_PATTERNS):
        return "embedding"
    return "decision" if decides_by_name(name) else "chat"


def get_available_decision_models() -> list:
    """Installed decision-only models, as of the last chat-model listing
    (get_available_ollama_models keeps them out of that list)."""
    return list(_model_list_cache.get("decision_models") or [])


def get_available_ollama_models(use_cache: bool = True, force_refresh: bool = False):
    """
    Fetches the chat models from the Ollama API: embedding and decision-only
    models are left out (_ollama_model_kind). The decision models found are
    kept for get_available_decision_models. Uses caching to reduce API calls.

    Args:
        use_cache: Whether to use cached results (default True)
        force_refresh: Force a cache refresh (default False)
    """
    global _model_list_cache

    # Check cache validity
    cache_age = time.time() - _model_list_cache["timestamp"]
    if use_cache and not force_refresh and _model_list_cache["models"] is not None:
        if cache_age < MODEL_LIST_CACHE_TTL:
            logger.debug(f"Returning cached model list (age: {cache_age:.1f}s)")
            return _model_list_cache["models"]

    ollama_tags_url = f"{OLLAMA_BASE_URL}/api/tags"
    logger.info(f"Querying Ollama for available models at: {ollama_tags_url}")
    try:
        # Increased timeout for fine-tuned models which may take longer to enumerate
        response = requests.get(ollama_tags_url, timeout=30)
        response.raise_for_status()
        data = response.json()
        models = data.get("models", [])
        if not isinstance(models, list):
            logger.error(
                f"Unexpected format for 'models' in Ollama response: {type(models)}"
            )
            return {"error": "Invalid format received from Ollama API."}

        # Embedding and decision-only models cannot be used for chat.
        chat_models = []
        decision_models = []
        filtered_count = 0

        from backend.utils.ollama_resource_manager import listed_name_for_alias
        for model_item in models:
            name = model_item.get("name", "")
            # A llamacpp:<digest> alias listed beside its build's plain name is
            # the same model twice; offered, it gets picked and saved.
            if listed_name_for_alias(name, models) != name:
                continue
            kind = _ollama_model_kind(name)
            if kind == "chat":
                chat_models.append(model_item)
            elif kind == "decision":
                decision_models.append(model_item)
            else:
                filtered_count += 1
                logger.debug(f"Filtered out embedding model: {model_item.get('name')}")

        logger.info(
            f"Found {len(chat_models)} chat models from Ollama API (filtered {filtered_count} "
            f"embedding models, {len(decision_models)} decision models)."
        )

        # Add a simple id for frontend key prop if missing
        for i, model_item in enumerate(chat_models):
            if "id" not in model_item:
                model_item["id"] = f"ollama_model_{i}"
            if "name" not in model_item:
                model_item["name"] = "unknown:latest"
            model_item["full_name"] = model_item["name"]
        for model_item in decision_models:
            model_item["full_name"] = model_item.get("name", "")

        # Update cache
        _model_list_cache["models"] = chat_models
        _model_list_cache["decision_models"] = decision_models
        _model_list_cache["timestamp"] = time.time()

        return chat_models
    except requests.exceptions.RequestException as e:
        # Ollama plugin is off / unreachable. Distinguish from real processing
        # errors so the route can return 200 + empty list (no 502 console noise
        # on the Plugins page when the user has Ollama disabled). Real errors
        # (malformed JSON, schema mismatches, etc.) fall through to the
        # generic Exception block below and still surface as 502.
        logger.info(f"Ollama unreachable at {ollama_tags_url}: {e}")
        return {"error": f"Could not connect to Ollama API: {e}", "offline": True}
    except Exception as e:
        logger.error(f"Error processing Ollama API response: {e}", exc_info=True)
        return {"error": f"Failed to process Ollama API response: {e}"}


@model_bp.route("/list", methods=["GET"])
def list_models():
    """API endpoint to list available models from Ollama.

    ``models`` are the chat models; ``decision_models`` are the installed
    decision-only models (capability "decision"), which cannot chat.

    When Ollama is offline (plugin disabled / not running), returns a 200 with
    an empty model list and `ollama_offline: true` rather than a 502, so pages
    that load this on mount don't spam the console with 502 errors. Real
    Ollama errors (malformed responses, etc.) still return 502.
    """
    force_refresh = request.args.get('refresh', '').lower() == 'true'
    models_data = get_available_ollama_models(use_cache=True, force_refresh=force_refresh)
    if isinstance(models_data, dict) and models_data.get("error"):
        if models_data.get("offline"):
            return success_response({"models": [], "decision_models": [], "ollama_offline": True},
                                    "Ollama offline")
        return error_response(models_data["error"], 502, "OLLAMA_ERROR")
    logger.info(f"Returning {len(models_data)} available models from Ollama.")
    return success_response(
        {"models": models_data, "decision_models": get_available_decision_models()},
        "Models retrieved",
    )


@model_bp.route("/loaded", methods=["GET"])
def list_loaded_models():
    """API endpoint to list currently loaded models in Ollama memory."""
    loaded = get_loaded_models()
    return success_response({
        "models": loaded,
        "count": len(loaded)
    }, "Loaded models retrieved")


@model_bp.route("/unload", methods=["POST"])
def unload_models():
    """API endpoint to unload models from Ollama memory."""
    data = request.get_json() or {}
    model_name = data.get("model")
    unload_all = data.get("all", False)

    if unload_all:
        keep_model = data.get("keep")
        count = unload_all_except(keep_model)
        return success_response({"unloaded_count": count}, f"Unloaded {count} models")
    elif model_name:
        success = unload_model_from_ollama(model_name)
        if success:
            return success_response({"model": model_name}, f"Unloaded model {model_name}")
        else:
            return error_response(f"Failed to unload model {model_name}", 500, "UNLOAD_FAILED")
    else:
        return error_response("Specify 'model' name or 'all': true", 400, "INVALID_REQUEST")


@model_bp.route("/vision", methods=["GET"])
def list_vision_models():
    """API endpoint to list currently available vision models."""
    try:
        from backend.utils.chat_utils import get_available_vision_models, clear_vision_models_cache
        
        # Check if force refresh requested
        force_refresh = request.args.get('refresh', '').lower() == 'true'
        if force_refresh:
            clear_vision_models_cache()
            logger.info("Vision models cache cleared due to force refresh")
        
        vision_models = get_available_vision_models()
        
        logger.info(f"Returning {len(vision_models)} vision models")
        return success_response({
            "vision_models": vision_models,
            "count": len(vision_models),
            "cache_refreshed": force_refresh
        }, "Vision models retrieved")
        
    except Exception as e:
        logger.error(f"Error listing vision models: {e}", exc_info=True)
        return error_response(str(e), 500, "VISION_MODELS_ERROR")


@model_bp.route("/vision/check/<model_name>", methods=["GET"])
def check_vision_capability(model_name):
    """API endpoint to check if a specific model supports vision."""
    try:
        from backend.utils.chat_utils import is_vision_model
        
        is_vision_capable = is_vision_model(model_name)
        
        logger.debug(f"Vision capability check for '{model_name}': {is_vision_capable}")
        return success_response({
            "model_name": model_name,
            "is_vision_capable": is_vision_capable
        }, "Vision capability checked")
        
    except Exception as e:
        logger.error(f"Error checking vision capability for '{model_name}': {e}", exc_info=True)
        return error_response(str(e), 500, "VISION_CHECK_ERROR")


@model_bp.route("/", methods=["GET"])
def get_current_model():
    """API endpoint to get the currently active model name."""
    if not llama_index_available:
        return error_response("LlamaIndex components unavailable.", 503, "UNAVAILABLE")

    try:
        llm = Settings.llm
        if llm and hasattr(llm, "model"):
            model_name = getattr(llm, "model")
            logger.info(
                f"Returning current active model from LlamaIndex Settings: {model_name}"
            )
            return success_response({"model": model_name}, "Current model retrieved")
        else:
            llm_from_config = current_app.config.get("LLAMA_INDEX_LLM")
            if llm_from_config and hasattr(llm_from_config, "model"):
                model_name = getattr(llm_from_config, "model")
                logger.warning(
                    f"LLM not found in Settings, returning model from app config: {model_name}"
                )
                return success_response({"model": model_name}, "Current model retrieved")
            else:
                logger.error(
                    "Could not determine active model from Settings or app config."
                )
                return error_response("Active model not configured or found.", 500, "NOT_FOUND")
    except Exception as e:
        logger.error(f"Error retrieving current model: {e}", exc_info=True)
        return error_response("Failed to retrieve current model.", 500, "RETRIEVAL_ERROR")


@model_bp.route("/health", methods=["GET"])
def model_health():
    """Return active model name and availability from Ollama."""
    if not llama_index_available:
        return error_response("LlamaIndex components unavailable.", 503, "UNAVAILABLE")

    llm = Settings.llm or current_app.config.get("LLAMA_INDEX_LLM")
    model_name = getattr(llm, "model", None) if llm else None
    if not model_name:
        return error_response("Active model not configured", 503, "NOT_CONFIGURED")
    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/show", json={"name": model_name}, timeout=10
        )
        available = bool(resp.ok)
    except requests.RequestException as e:
        logger.error("Model health check failed: %s", e)
        return error_response(str(e), 503, "HEALTH_CHECK_FAILED")
    return success_response({"active_model": model_name, "available": available}, "Model health checked")


@model_bp.route("/status", methods=["GET"])
def model_status():
    """Return comprehensive model status including text, vision, and image generation models."""
    if not llama_index_available:
        return jsonify({"error": "LlamaIndex components unavailable."}), 503

    try:
        # Get current text model
        llm = Settings.llm or current_app.config.get("LLAMA_INDEX_LLM")
        text_model = getattr(llm, "model", None) if llm else None

        # Check if current text model has vision capabilities
        vision_model = text_model  # Default to text model
        vision_loaded = False
        
        if text_model:
            try:
                from backend.utils.chat_utils import is_vision_model
                
                # Check if the current text model supports vision
                if is_vision_model(text_model):
                    # Current model is vision-capable, check if it's loaded
                    try:
                        resp = requests.post(
                            f"{OLLAMA_BASE_URL}/api/show", json={"name": text_model}, timeout=5
                        )
                        vision_loaded = bool(resp.ok)
                        logger.debug(f"Text model '{text_model}' is vision-capable and loaded: {vision_loaded}")
                    except (requests.RequestException, requests.Timeout, ConnectionError) as e:
                        logger.debug(f"Vision model check failed for '{text_model}': {e}")
                        vision_loaded = False
                else:
                    # Text model doesn't support vision, check for separate vision models
                    vision_model = "llava"  # Fallback to separate vision model
                    try:
                        resp = requests.post(
                            f"{OLLAMA_BASE_URL}/api/show", json={"name": vision_model}, timeout=5
                        )
                        vision_loaded = bool(resp.ok)
                        logger.debug(f"Separate vision model '{vision_model}' loaded: {vision_loaded}")
                    except (requests.RequestException, requests.Timeout, ConnectionError) as e:
                        logger.debug(f"Separate vision model check failed: {e}")
                        vision_loaded = False
                        
            except ImportError as e:
                logger.warning(f"Could not import vision detection utilities: {e}")
                # Fallback to checking for llava
                vision_model = "llava"
                try:
                    resp = requests.post(
                        f"{OLLAMA_BASE_URL}/api/show", json={"name": vision_model}, timeout=5
                    )
                    vision_loaded = bool(resp.ok)
                except (requests.RequestException, requests.Timeout, ConnectionError) as e:
                    logger.debug(f"Fallback vision model check failed: {e}")
                    vision_loaded = False
        
        # Default image generation model (separate from vision)
        image_gen_model = "sdxl"

        # Check if image gen model is loaded (dummy check for now)
        image_gen_loaded = False
        try:
            # Try to check if sdxl is available
            resp = requests.post(
                f"{OLLAMA_BASE_URL}/api/show", json={"name": image_gen_model}, timeout=5
            )
            image_gen_loaded = bool(resp.ok)
        except (requests.RequestException, requests.Timeout, ConnectionError) as e:
            logger.debug(f"Image gen model check failed: {e}")
            image_gen_loaded = False

        status_data = {
            "text_model": text_model,
            "vision_model": vision_model,
            "vision_loaded": vision_loaded,
            "image_gen_model": image_gen_model,
            "image_gen_loaded": image_gen_loaded,
        }

        logger.info(f"Model status: {status_data}")
        return success_response(status_data, "Model status retrieved")

    except Exception as e:
        logger.error(f"Error getting model status: {e}", exc_info=True)
        return error_response("Failed to get model status", 500, "MODEL_STATUS_ERROR")


@model_bp.route("/resources", methods=["GET"])
def get_resources():
    """Return current GPU/RAM usage, loaded models, and available budget.

    Uses nvidia-smi and psutil directly (non-blocking). Avoids torch.cuda
    which can deadlock when Ollama holds the GPU.
    """
    import subprocess

    gpu_free = 0.0
    gpu_total = 0.0
    ram_free = 0.0
    ram_total = 0.0

    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total",
             "--format=csv,nounits,noheader"],
            timeout=5, text=True,
        )
        parts = out.strip().split(",")
        if len(parts) == 2:
            gpu_free = float(parts[0].strip())
            gpu_total = float(parts[1].strip())
    except Exception:
        pass

    try:
        import psutil
        vm = psutil.virtual_memory()
        ram_free = vm.available / (1024 * 1024)
        ram_total = vm.total / (1024 * 1024)
    except Exception:
        pass

    gpu_used = gpu_total - gpu_free
    # All RESOURCES: trace lines downgraded to DEBUG — this endpoint is
    # polled every ~15s by the dashboard and was producing ~7 INFO lines
    # per poll with no actionable content.
    logger.debug("RESOURCES: nvidia-smi done, calling get_loaded_models...")

    loaded = get_loaded_models()
    logger.debug("RESOURCES: get_loaded_models done, %d models", len(loaded))
    loaded_summary = [
        {
            "name": m.get("name", "unknown"),
            "vram_mb": round(m.get("size_vram", 0) / (1024 * 1024)),
            "ram_mb": round(m.get("size", 0) / (1024 * 1024)),
        }
        for m in loaded
    ]

    logger.debug("RESOURCES: building loaded_summary...")
    # Embedding model name — read from DB if available
    embed_model_name = None
    try:
        if db and Setting:
            logger.debug("RESOURCES: querying DB for embedding model...")
            setting = db.session.get(Setting, "active_embedding_model")
            if setting and setting.value:
                embed_model_name = setting.value
            logger.debug("RESOURCES: DB query done, model=%s", embed_model_name)
    except Exception as e:
        logger.debug("RESOURCES: DB query failed: %s", e)

    # Router stats — read cached state only (no lazy init). Downgraded from
    # INFO to DEBUG because this endpoint is polled every ~15s by the dashboard
    # and seven INFO lines per poll was drowning the log.
    router_stats = None
    logger.debug("RESOURCES: checking router...")
    try:
        from backend.utils.embedding_router import _embedding_router
        if _embedding_router is not None and _embedding_router._initialized:
            router_stats = {
                "hardware_profile": _embedding_router.hardware_profile.value,
                "gpu_enabled": _embedding_router.profile_config.get("gpu_enabled", False),
                "parallel_threshold": _embedding_router.profile_config.get("parallel_threshold", 0),
                "gpu_initialized": _embedding_router._gpu_embedding is not None,
                "cpu_initialized": _embedding_router._cpu_embedding is not None,
                "active_model": _embedding_router._active_model_name,
                "embed_dim": _embedding_router._embed_dim,
                "latency": _embedding_router.latency_tracker.get_stats(),
            }
    except Exception:
        pass
    logger.debug("RESOURCES: router check done (stats=%s)", "present" if router_stats else "none")

    return success_response({
        "gpu": {
            "total_mb": round(gpu_total),
            "used_mb": round(gpu_used),
            "free_mb": round(gpu_free),
            "utilization_pct": round(gpu_used / gpu_total * 100, 1) if gpu_total > 0 else 0,
        },
        "ram": {
            "total_mb": round(ram_total),
            "free_mb": round(ram_free),
        },
        "loaded_models": loaded_summary,
        "embedding_model": embed_model_name,
        "embedding_router": router_stats,
    }, "Resources retrieved")


@model_bp.route("/embedding/path", methods=["GET"])
def embedding_path():
    """Which path the indexer embeds through: the GPU Embedding plugin or its own Ollama path, and why."""
    try:
        from backend.utils.embedding_router import get_embedding_router
        router = get_embedding_router()
        gate = router.plugin_gate()
        if gate.enabled():
            # One real decision (and a probe the first time per model), so the
            # answer is the one the next indexing call would get.
            with router.lock:
                router._via_plugin_check()
        status = gate.status()
        status["model"] = router._model_name()
        status["path"] = "gpu_embedding_plugin" if status["in_use"] else (
            "ollama_gpu" if router.profile_config["gpu_enabled"] else "ollama_cpu")
        return success_response(status, "Embedding path")
    except Exception as e:
        return error_response(f"Could not read the embedding path: {e}", 500, "EMBEDDING_PATH_ERROR")


@model_bp.route("/embedding/list", methods=["GET"])
def list_embedding_models():
    """List available embedding models from Ollama."""
    try:
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=10)
        response.raise_for_status()
        all_models = response.json().get("models", [])
    except Exception as e:
        return error_response(f"Cannot reach Ollama: {e}", 502, "OLLAMA_ERROR")

    embedding_patterns = ["embed", "nomic-embed", "all-minilm", "bge", "gte", "e5-", "mxbai-embed"]
    embedding_models = []
    for m in all_models:
        name = m.get("name", "").lower()
        if any(p in name for p in embedding_patterns):
            # Get embedding dimensions from model details
            # Keys are architecture-prefixed, e.g. "bert.embedding_length"
            dims = None
            try:
                detail_resp = requests.post(
                    f"{OLLAMA_BASE_URL}/api/show",
                    json={"name": m.get("name")}, timeout=5
                )
                if detail_resp.ok:
                    show_data = detail_resp.json()
                    model_info = show_data.get("model_info", {})
                    widths = {key.rsplit(".", 1)[-1]: value for key, value in model_info.items()
                              if key.count(".") == 1}
                    # The vector width: embedding_length_out where the model projects
                    # its hidden state (gemma-embedding2: 512 hidden, 768 out).
                    dims = widths.get("embedding_length_out") or widths.get("embedding_length")
            except Exception:
                pass
            embedding_models.append({
                "name": m.get("name"),
                "size_mb": round(m.get("size", 0) / (1024 * 1024)),
                "dimensions": dims,
            })

    # Also get the currently active embedding model
    active_embed = None
    try:
        from backend.config import get_active_embedding_model
        active_embed = get_active_embedding_model()
    except Exception:
        pass

    return success_response({
        "models": embedding_models,
        "active": active_embed,
    }, "Embedding models retrieved")


def _embed_dim_of(embed_model) -> "int | None":
    """Vector width of an embed model already bound in app config, or None.

    RouterEmbeddingAdapter exposes ``embed_dim`` (backed by ``_cached_embed_dim``);
    a bare OllamaEmbedding has no stored width, so it is probed with one short
    string. The caller compares this with the incoming model's width to decide
    whether the index survives the switch.
    """
    if embed_model is None:
        return None
    # Stored widths first. The adapter's ``embed_dim`` property is consulted
    # last because it answers 4096 when nothing is cached, which would mask a
    # real change.
    for attr in ("_cached_embed_dim", "_embed_dim"):
        try:
            value = getattr(embed_model, attr, None)
        except Exception:
            value = None
        if isinstance(value, int) and value > 0:
            return value
    router = getattr(embed_model, "_router", None)
    if router is not None:
        try:
            value = router.embed_dim
            if isinstance(value, int) and value > 0:
                return value
        except Exception:
            pass
    try:
        return len(embed_model.get_text_embedding("dimension probe"))
    except Exception:
        pass
    try:
        value = getattr(embed_model, "embed_dim", None)
        if isinstance(value, int) and value > 0:
            return value
    except Exception:
        pass
    return None


@model_bp.route("/embedding/set", methods=["POST"])
def set_embedding_model():
    """Switch the active embedding model at runtime.

    Reinitializes the EmbeddingRouter singleton and the LlamaIndex embed model
    in app config. A different model makes the existing index unusable, whatever
    its width: two models' vectors are not comparable even when they have the
    same length. The JSON store is deleted (simple backend), the in-memory index
    is reset so pgvector binds the table for the new width, the tables of that
    width are emptied, and every document that was indexed is queued to be
    indexed again with the new model.
    """
    data = request.get_json() or {}
    model_name = data.get("model")
    if not model_name:
        return error_response("Missing 'model' in request body", 400, "INVALID_REQUEST")

    logger.info(f"Embedding model switch requested: {model_name}")

    # Verify model exists in Ollama
    try:
        resp = requests.post(
            f"{OLLAMA_BASE_URL}/api/show", json={"name": model_name}, timeout=10
        )
        if not resp.ok:
            return error_response(f"Model '{model_name}' not found in Ollama", 404, "NOT_FOUND")
    except Exception as e:
        return error_response(f"Cannot reach Ollama: {e}", 502, "OLLAMA_ERROR")

    try:
        from llama_index.embeddings.ollama import OllamaEmbedding

        # Test the embedding model
        test_embed = OllamaEmbedding(
            model_name=model_name,
            base_url=OLLAMA_BASE_URL,
        )
        test_vec = test_embed.get_text_embedding("test")
        embed_dim = len(test_vec)
        logger.info(f"Embedding model '{model_name}' produces {embed_dim}-dim vectors")

        # Read the outgoing model and its width BEFORE anything below replaces
        # them; reading them afterwards compares the new model with itself.
        prev_dim = _embed_dim_of(current_app.config.get("LLAMA_INDEX_EMBED_MODEL"))
        from backend.config import get_active_embedding_model
        prev_model = get_active_embedding_model()

        # Save the choice first: other processes follow it, and the router's
        # clients rebuild from it on their next call.
        try:
            setting = db.session.get(Setting, "active_embedding_model")
            if setting:
                setting.value = model_name
            else:
                setting = Setting(key="active_embedding_model", value=model_name)
                db.session.add(setting)
            db.session.commit()
        except Exception as e:
            logger.warning(f"Failed to persist embedding model to DB: {e}")

        try:
            from backend.utils.embedding_router import EmbeddingRouter, RouterEmbeddingAdapter
            router = EmbeddingRouter()
            router.use_model(model_name, embed_dim)
            adapter = RouterEmbeddingAdapter(router)
            current_app.config["LLAMA_INDEX_EMBED_MODEL"] = adapter
            logger.info(f"EmbeddingRouter updated with model: {model_name}")
        except Exception as router_err:
            logger.warning(f"EmbeddingRouter update failed, using direct OllamaEmbedding: {router_err}")
            current_app.config["LLAMA_INDEX_EMBED_MODEL"] = test_embed

        # Update LlamaIndex global Settings
        try:
            from llama_index.core import Settings as LISettings
            LISettings.embed_model = current_app.config["LLAMA_INDEX_EMBED_MODEL"]
        except Exception:
            pass

        # An unknown previous width is treated as changed: keeping an index of
        # unknown width would be the mixed-dimension store this guards against.
        dimension_changed = prev_dim is None or prev_dim != embed_dim
        model_changed = prev_model != model_name
        index_cleared = dimension_changed or model_changed
        requeued = {"queued": 0, "pending": 0}
        not_rebuilt = []
        if index_cleared:
            try:
                import os
                storage_dir = current_app.config.get("STORAGE_DIR",
                    os.path.join(os.environ.get("GUAARDVARK_ROOT", ""), "data"))
                cleared_files = []
                for fname in ("default__vector_store.json", "vector_store.json"):
                    fpath = os.path.join(storage_dir, fname)
                    if os.path.exists(fpath):
                        os.remove(fpath)
                        cleared_files.append(fname)
                if cleared_files:
                    logger.info(f"Cleared vector store files — dimension changed: {prev_dim} → {embed_dim}: {cleared_files}")
            except Exception as vs_err:
                logger.warning(f"Failed to clear vector store: {vs_err}")
            # Drop the in-memory index whatever the backend. pgvector names its
            # table by width, so a live index would keep writing to the old
            # table with the old width until the next process start.
            try:
                import backend.services.indexing_service as idx_svc
                idx_svc.index = None
                idx_svc.storage_context = None
                current_app.config.pop("INDEX_CACHE", None)
                # What the new index will not have until someone rebuilds it:
                # text that came from no document (corpus summaries, repository
                # summaries, entities), counted in the outgoing model's tables.
                not_rebuilt = idx_svc.rows_not_rebuilt(prev_dim or embed_dim)
                # The tables of the new width hold the old model's rows on a
                # same-width switch, or an earlier model's on a switch back;
                # either would be searched with the new model.
                idx_svc.empty_vector_tables(embed_dim)
                idx_svc._record_index_embedding_model()
                # The new model's width, so a fresh process finds it without
                # loading the model (#599).
                idx_svc._remember_embed_dim(model_name, embed_dim)
                # The new model's index starts empty: record the prompts a new index
                # uses for it before the documents are queued (config.EMBEDDING_PROMPTS).
                from backend.services.embedding_prompts import record_declared_prompts
                record_declared_prompts(model_name)
            except Exception as clear_err:
                logger.warning(f"Failed to clear the old model's vectors: {clear_err}")
            try:
                # Every document that belongs in the index, failed and waiting
                # ones included, not only those INDEXED a moment ago.
                from backend.api.indexing_api import requeue_documents_for_new_index
                requeued = requeue_documents_for_new_index()
            except Exception as queue_err:
                logger.warning(f"Could not queue documents for re-indexing: {queue_err}")
            logger.info(
                f"Embedding model changed {prev_model} ({prev_dim}d) → {model_name} ({embed_dim}d): "
                f"index cleared, {requeued['queued']} document(s) queued, {requeued['pending']} left pending"
            )
        else:
            logger.info(f"Embedding model unchanged ({model_name}, {embed_dim}d) — keeping existing index")

        return success_response({
            "model": model_name,
            "dimensions": embed_dim,
            "previous_dimensions": prev_dim,
            "previous_model": prev_model,
            "index_cleared": index_cleared,
            "reindex_queued": requeued["queued"],
            "reindex_pending": requeued["pending"],
            "reindex_by_status": requeued.get("by_status", {}),
            # Not rebuilt by the re-index: each kind, its row count and how to rebuild it.
            "not_rebuilt": not_rebuilt,
        }, f"Embedding model switched to {model_name}")

    except Exception as e:
        logger.error(f"Failed to switch embedding model: {e}", exc_info=True)
        return error_response(f"Failed to switch embedding model: {str(e)}", 500, "SWITCH_FAILED")


@model_bp.route("/embedding/prompts", methods=["GET"])
def embedding_prompts():
    """The prompts the index embeds with, against those a new index would use for
    the active model.

    ``reindex_suggested`` is true when a new index would use a document prompt this
    one was built without; only a re-index (POST /embedding/reindex) changes that.
    """
    try:
        from backend.services.embedding_prompts import prompt_status
        return success_response(prompt_status(), "Embedding prompts")
    except Exception as e:
        return error_response(f"Could not read the embedding prompts: {e}", 500, "EMBEDDING_PROMPTS_ERROR")


@model_bp.route("/embedding/reindex", methods=["POST"])
def reindex_with_model_prompts():
    """Index every document again with the prompts a new index uses for the active model.

    The prompts are recorded on the index first, so the indexer and every
    search use them from then on; the documents then go through the usual
    catch-up, with its progress in the footer. The tables are not emptied:
    each document's previous rows stay searchable until its new ones are in.
    Rows with no document behind them keep their vectors (``not_rebuilt``).
    """
    try:
        from backend.config import get_active_embedding_model
        from backend.services.embedding_prompts import prompt_status, record_declared_prompts
        import backend.services.indexing_service as idx_svc

        model = get_active_embedding_model()
        status = prompt_status(model)
        if not status["reindex_suggested"]:
            return error_response(
                f"The index already embeds with {model}'s document prompt", 409, "ALREADY_PROMPTED")
        query, document = record_declared_prompts(model)
        # This process's client and index handle; others follow on their next call.
        idx_svc._sync_embed_model(model)
        not_rebuilt = idx_svc.rows_not_rebuilt(idx_svc._active_embed_dim())

        from backend.api.indexing_api import requeue_documents_for_new_index
        requeued = requeue_documents_for_new_index()
        logger.info(
            "Re-index for %s's prompts (document %r, query %r): %d document(s) queued, %d left pending",
            model, document, query, requeued["queued"], requeued["pending"],
        )
        return success_response({
            "model": model,
            "query_prompt": query,
            "document_prompt": document,
            "reindex_queued": requeued["queued"],
            "reindex_pending": requeued["pending"],
            "reindex_by_status": requeued.get("by_status", {}),
            "not_rebuilt": not_rebuilt,
        }, f"Re-indexing for {model}'s prompts")
    except Exception as e:
        logger.error(f"Re-index for the embedding prompts failed: {e}", exc_info=True)
        return error_response(f"Could not start the re-index: {e}", 500, "REINDEX_FAILED")


def _listed_chat_model(requested: str, available_models) -> "str | None":
    """The chat-model list's name for ``requested``, or None when it is not listed.

    The match is exact in any case, a name without a tag reads as ``:latest``,
    and a ``llamacpp:<digest>`` alias gives its build's plain name. A part of a
    name ("e2b") matches nothing: the switch would run under that part.
    """
    from backend.utils.ollama_resource_manager import installed_name_for
    entries = [m for m in available_models if isinstance(m, dict)]
    return installed_name_for(requested, entries)


def _chat_model_block_reason(model_name: str) -> "str | None":
    """Why Commercial-safe models refuses switching chat to ``model_name``, or
    None. The license is the chat model catalog's; a model outside it has none
    on record."""
    from backend.services import ollama_model_catalog
    return ollama_model_catalog.commercial_block_reason(model_name)


def switch_active_model(new_model_name: str):
    """Switch the active LLM model without using the HTTP API."""
    if not llama_index_available or not local_imports_ok:
        raise RuntimeError("Core components unavailable.")

    # Get current model name for later unloading
    old_model_name = None
    current_llm = Settings.llm or current_app.config.get("LLAMA_INDEX_LLM")
    if current_llm and hasattr(current_llm, "model"):
        old_model_name = getattr(current_llm, "model", None)
        logger.info(f"Current model before switch: {old_model_name}")

    # Use cached model list to avoid slow re-fetch
    available_models_data = get_available_ollama_models(use_cache=True)
    if isinstance(available_models_data, dict) and available_models_data.get("error"):
        raise RuntimeError(
            f"Failed to validate model existence: {available_models_data['error']}"
        )

    listed = _listed_chat_model(new_model_name, available_models_data)
    if not listed:
        raise ValueError(
            f"Model '{new_model_name}' not found or available via Ollama API."
        )
    new_model_name = listed
    blocked = _chat_model_block_reason(new_model_name)
    if blocked:
        raise ValueError(blocked)

    # Compute context window
    try:
        from backend.utils.ollama_resource_manager import compute_optimal_num_ctx
        num_ctx = compute_optimal_num_ctx(new_model_name)
    except Exception as e:
        logger.warning(f"Failed to compute adaptive num_ctx: {e}, using 8192")
        num_ctx = 8192

    # Load NEW model FIRST — old model stays as fallback until new one is confirmed
    logger.info(f"Creating new Ollama instance for model: {new_model_name} (num_ctx={num_ctx})")
    from backend.utils.ollama_resource_manager import thinking_kwargs
    new_llm = Ollama(
        model=new_model_name,
        base_url=OLLAMA_BASE_URL,
        request_timeout=120.0,
        temperature=0.4,
        context_window=num_ctx,
        additional_kwargs={"num_ctx": num_ctx, "top_p": 0.8, "top_k": 30},
        **thinking_kwargs(new_model_name),
    )
    from backend.utils.ollama_resource_manager import warm_chat_model
    warm_chat_model(new_llm, keep_alive="30m")
    logger.info(f"Successfully created and tested Ollama instance for {new_model_name}")

    # New model confirmed — now unload the old one
    if old_model_name and old_model_name.lower() != new_model_name.lower():
        logger.info(f"Unloading old model '{old_model_name}' after new model confirmed")
        unload_model_from_ollama(old_model_name)
        gc.collect()

    logger.info("Updating global LlamaIndex Settings.llm...")
    Settings.llm = new_llm

    # Import database components once at function level for consistent access
    db = None
    Setting = None
    try:
        from backend.models import db, Setting
    except ImportError as e:
        logger.warning(f"Failed to import database models: {e}")

    index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
    if not index_instance:
        logger.warning("Index instance not found in app config. Attempting to continue without query engine recreation...")
        # Don't raise an error - allow model switching to continue
        # Query engine will be recreated when index is next loaded
        logger.info("Model switch will continue without query engine recreation - engines will be recreated when index is loaded")
    else:
        logger.debug(
            f"Fetching QA template for new model '{new_model_name}' to recreate engines."
        )

        # Import rule_utils for database-based rule fetching
        try:
            from backend import rule_utils

            # Fetch qa_default template from database via RulesPage
            qa_template_string, rule_id = rule_utils.get_active_qa_default_template(
                db.session, model_name=new_model_name
            )

            if rule_id:
                logger.info(f"Using qa_default rule ID {rule_id} from database for model '{new_model_name}'")
            else:
                logger.info(f"Using fallback qa_default template for model '{new_model_name}'")

        except ImportError as e:
            logger.error(f"Failed to import rule_utils for QA template: {e}")
            # Fallback to basic template
            qa_template_string = "{context_str}\n\n{query_str}"
        except Exception as e:
            logger.error(f"Error fetching QA template from database: {e}")
            # Fallback to basic template
            qa_template_string = "{context_str}\n\n{query_str}"

        if not qa_template_string or "{query_str}" not in qa_template_string:
            logger.error(
                "Failed to fetch a valid QA prompt template from database. Cannot recreate engines."
            )
            raise ValueError("Invalid QA prompt template fetched.")

        if "{rules_str}" not in qa_template_string:
            logger.warning(
                "QA template fetched for engine recreation missing {rules_str}. Adding."
            )
            qa_template_string = "{rules_str}\n\n" + qa_template_string

        try:
            current_format_args = {
                "rules_str": "",
                "context_str": "{context_str}",
                "query_str": "{query_str}",
                "show_reasoning_text_block": "",
                "show_reasoning": "",
            }
            if "{show_reasoning_text_block}" not in qa_template_string:
                current_format_args.pop("show_reasoning_text_block")
            if "{show_reasoning}" not in qa_template_string:
                current_format_args.pop("show_reasoning")

            formatted_template_for_engine = qa_template_string.format(**current_format_args)
            base_qa_template_obj = PromptTemplate(formatted_template_for_engine)

        except KeyError as fmt_err:
            logger.error(
                f"Failed to format base QA template for engine recreation: {fmt_err}. Template: '{qa_template_string[:200]}...'"
            )
            raise ValueError(
                f"Invalid QA prompt template structure (missing key '{fmt_err.args[0]}')."
            )

        logger.info("Re-creating query engine with new LLM settings...")
        new_query_engine = index_instance.as_query_engine(
            llm=new_llm,
            streaming=True,
            text_qa_template=base_qa_template_obj,
        )
        logger.info("Query engine re-created successfully.")

        logger.info("Updating Flask app context with new LlamaIndex components...")
        current_app.config["LLAMA_INDEX_QUERY_ENGINE"] = new_query_engine

    # Always update the LLM regardless of index availability
    current_app.config["LLAMA_INDEX_LLM"] = new_llm
    logger.info(f"Successfully updated runtime model to: {new_model_name}")

    # Persist to JSON file and database
    try:
        from backend.utils.llm_service import persist_active_model_name
        persist_active_model_name(new_model_name)
    except Exception as e:
        logger.warning("Failed to persist active model: %s", e)

    # Force garbage collection to free Python memory
    gc.collect()
    logger.debug("Garbage collection completed after model switch")


def _switch_model_background(app, new_model_name: str):
    """Background task to switch the active LLM model with SocketIO notifications.

    Strategy: load the NEW model FIRST, verify it works, THEN unload the old one.
    This way the old model stays available as a fallback if the new one fails to load.
    Trades brief higher VRAM usage for reliability.
    """
    with app.app_context():
        old_model_name = None
        try:
            # Get current model name for later unloading
            current_llm = Settings.llm or current_app.config.get("LLAMA_INDEX_LLM")
            if current_llm and hasattr(current_llm, "model"):
                old_model_name = getattr(current_llm, "model", None)
                logger.info(f"Current model before switch: {old_model_name}")

            # Emit started event
            socketio.emit("model_switch", {
                "status": "loading",
                "model": new_model_name,
                "message": f"Loading model {new_model_name}..."
            }, namespace="/")

            # Validate model exists (uses cached list)
            available_models_data = get_available_ollama_models(use_cache=True)
            if isinstance(available_models_data, dict) and available_models_data.get("error"):
                raise RuntimeError(f"Failed to validate model: {available_models_data['error']}")

            listed = _listed_chat_model(new_model_name, available_models_data)
            if not listed:
                raise ValueError(f"Model '{new_model_name}' not found in Ollama.")
            new_model_name = listed

            socketio.emit("model_switch", {
                "status": "loading",
                "model": new_model_name,
                "message": f"Creating LLM instance for {new_model_name}..."
            }, namespace="/")

            # Compute context window while old model is still loaded
            try:
                from backend.utils.ollama_resource_manager import compute_optimal_num_ctx
                num_ctx = compute_optimal_num_ctx(new_model_name)
            except Exception as e:
                logger.warning(f"Failed to compute adaptive num_ctx: {e}, using 8192")
                num_ctx = 8192

            # Tight-VRAM guard: the "load new first as fallback" strategy below keeps
            # the OLD model resident while the NEW one loads. On a single tight GPU
            # (e.g. 16GB) two ~6GB chat models + KV cache exceed VRAM and OOM the
            # Ollama runner mid-load → the client sees `EOF (status code: -1)`. If the
            # free VRAM can't hold the new model alongside the old, unload the old one
            # FIRST (accepting a brief no-fallback window) so the swap can't OOM.
            try:
                from backend.utils.ollama_resource_manager import (
                    get_system_resources, get_model_info, GPU_RESERVE_MB,
                )
                _res = get_system_resources()
                _gpu_free_mb = _res.get("gpu_free_mb", 0.0)
                _new_size_mb = (get_model_info(new_model_name) or {}).get("size_mb", 0) or 0
                _needs_mb = _new_size_mb + GPU_RESERVE_MB
                if (
                    _gpu_free_mb > 0 and _new_size_mb > 0 and _gpu_free_mb < _needs_mb
                    and old_model_name and old_model_name.lower() != new_model_name.lower()
                ):
                    logger.warning(
                        f"Tight VRAM: {_gpu_free_mb:.0f}MB free < {_needs_mb:.0f}MB needed for "
                        f"{new_model_name}; unloading {old_model_name} BEFORE load to avoid an "
                        f"OOM/EOF during the swap."
                    )
                    socketio.emit("model_switch", {
                        "status": "loading",
                        "model": new_model_name,
                        "message": f"Freeing VRAM (unloading {old_model_name})...",
                    }, namespace="/")
                    unload_model_from_ollama(old_model_name)
                    gc.collect()
                    old_model_name = None  # already unloaded; skip the post-load unload below
            except Exception as _vram_err:
                logger.warning(f"VRAM pre-check skipped (non-critical): {_vram_err}")

            # --- Load NEW model FIRST (old model stays as fallback) ---
            logger.info(f"Creating new Ollama instance for model: {new_model_name} (num_ctx={num_ctx})")
            from backend.utils.ollama_resource_manager import thinking_kwargs
            new_llm = Ollama(
                model=new_model_name,
                base_url=OLLAMA_BASE_URL,
                request_timeout=300.0,
                temperature=0.4,
                context_window=num_ctx,
                additional_kwargs={"num_ctx": num_ctx, "top_p": 0.8, "top_k": 30},
                **thinking_kwargs(new_model_name),
            )

            socketio.emit("model_switch", {
                "status": "loading",
                "model": new_model_name,
                "message": f"Warming up {new_model_name} (this may take a moment)..."
            }, namespace="/")

            # Raw /api/generate rather than the llama_index client, whose
            # default timeouts gave up on slow hardware mid-load.
            from backend.utils.ollama_resource_manager import warm_chat_model
            load_ns = warm_chat_model(new_llm, keep_alive="30m").get("load_duration", 0) or 0
            logger.info(
                f"Successfully warmed Ollama for {new_model_name} "
                f"(load={load_ns // 1_000_000_000}s)"
            )

            # --- New model confirmed working — NOW unload the old one ---
            if old_model_name and old_model_name.lower() != new_model_name.lower():
                socketio.emit("model_switch", {
                    "status": "loading",
                    "model": new_model_name,
                    "message": f"Unloading {old_model_name}..."
                }, namespace="/")
                unload_model_from_ollama(old_model_name)
                gc.collect()
                logger.info(f"Unloaded old model '{old_model_name}' after new model confirmed")

            # Update global settings
            Settings.llm = new_llm

            socketio.emit("model_switch", {
                "status": "loading",
                "model": new_model_name,
                "message": "Updating query engines..."
            }, namespace="/")

            # Update app config
            current_app.config["LLAMA_INDEX_LLM"] = new_llm

            # Recreate query engine if index exists
            index_instance = current_app.config.get("LLAMA_INDEX_INDEX")
            if index_instance:
                try:
                    from backend import rule_utils
                    from backend.models import db as db_instance

                    qa_template_string, rule_id = rule_utils.get_active_qa_default_template(
                        db_instance.session, model_name=new_model_name
                    )
                    if not qa_template_string or "{query_str}" not in qa_template_string:
                        qa_template_string = "{context_str}\n\n{query_str}"

                    if "{rules_str}" not in qa_template_string:
                        qa_template_string = "{rules_str}\n\n" + qa_template_string

                    current_format_args = {
                        "rules_str": "",
                        "context_str": "{context_str}",
                        "query_str": "{query_str}",
                        "show_reasoning_text_block": "",
                        "show_reasoning": "",
                    }
                    if "{show_reasoning_text_block}" not in qa_template_string:
                        current_format_args.pop("show_reasoning_text_block")
                    if "{show_reasoning}" not in qa_template_string:
                        current_format_args.pop("show_reasoning")

                    formatted_template = qa_template_string.format(**current_format_args)
                    base_qa_template_obj = PromptTemplate(formatted_template)

                    new_query_engine = index_instance.as_query_engine(
                        llm=new_llm,
                        streaming=True,
                        text_qa_template=base_qa_template_obj,
                    )
                    current_app.config["LLAMA_INDEX_QUERY_ENGINE"] = new_query_engine
                    logger.info("Query engine re-created successfully.")
                except Exception as e:
                    logger.warning(f"Failed to recreate query engine: {e}")

            # Persist to file and database
            try:
                from backend.utils.llm_service import persist_active_model_name
                persist_active_model_name(new_model_name)
            except Exception as e:
                logger.warning(f"Failed to persist model: {e}")

            # Force garbage collection
            gc.collect()

            # Kick BrainState so active_model and model_caps reflect the new
            # model. Without this, AgentBrain.process() keeps routing through
            # the OLD model's tier (e.g. firing _gemma4_direct after the user
            # switches to llama3) because self.state.active_model is cached.
            try:
                brain_state = getattr(current_app, "brain_state", None)
                if brain_state and getattr(brain_state, "_initialized", False):
                    brain_state.refresh()
                    logger.info("BrainState refreshed after model switch")
            except Exception as refresh_err:
                logger.warning(f"BrainState refresh failed (non-critical): {refresh_err}")

            # Emit success
            socketio.emit("model_switch", {
                "status": "complete",
                "model": new_model_name,
                "message": f"Successfully switched to {new_model_name}"
            }, namespace="/")
            logger.info(f"Model switch complete: {new_model_name}")

        except Exception as e:
            logger.error(f"Background model switch failed: {e}", exc_info=True)

            # No rollback retry loop. The warmup probe fails BEFORE Settings.llm is
            # reassigned (line 958 runs only after warmup succeeds), so the old
            # model is still bound and usable. The previous 3-attempt rollback
            # retried rollback_llm.complete("Hello") with a 300s timeout each — on
            # slow hardware that produced up to 15 min of background hang and
            # silently reverted the user's chosen model. Surface the failure
            # instead and let the user decide.

            socketio.emit("model_switch", {
                "status": "error",
                "model": new_model_name,
                "message": f"Failed to switch model: {str(e)}"
            }, namespace="/")
            gc.collect()


@model_bp.route("/set", methods=["POST"])
def set_current_model():
    """API endpoint to set the active LLM model (async with SocketIO notifications)."""
    logger.info("Received request for POST /api/model/set")
    if not llama_index_available or not local_imports_ok:
        logger.error("Cannot set model: LlamaIndex or local imports unavailable.")
        return jsonify({"error": "Core components unavailable."}), 503

    data = request.get_json()
    if not data or "model" not in data:
        return jsonify({"error": "Missing 'model' in request body"}), 400

    new_model_name = data["model"]
    logger.info(f"Starting async model switch to: {new_model_name}")

    # A fresh list (one local /api/tags call): a cached one would let a switch
    # start against an Ollama that stopped since, and fail in the background.
    available_models_data = get_available_ollama_models(use_cache=False)
    if isinstance(available_models_data, dict) and available_models_data.get("offline"):
        return jsonify({
            "error": "Ollama isn't running. Start it from the chat model list in Settings, or in Plugins → Ollama.",
            "code": "ollama_offline",
        }), 503
    if isinstance(available_models_data, dict) and available_models_data.get("error"):
        return jsonify({"error": f"Cannot verify model: {available_models_data['error']}"}), 500

    listed = _listed_chat_model(new_model_name, available_models_data)
    if not listed:
        return jsonify({"error": f"Model '{new_model_name}' not found in Ollama"}), 404
    new_model_name = listed
    blocked = _chat_model_block_reason(new_model_name)
    if blocked:
        from backend.services.model_license import refusal_details
        return jsonify({"error": str(blocked), "code": "license_not_commercial",
                        "license": refusal_details(blocked)}), 409

    # Start background thread for model switching
    app = current_app._get_current_object()
    thread = threading.Thread(
        target=_switch_model_background,
        args=(app, new_model_name),
        daemon=True
    )
    thread.start()

    # Return immediately - frontend will get updates via SocketIO
    return jsonify({
        "message": f"Model switch to {new_model_name} started",
        "status": "switching"
    }), 202
