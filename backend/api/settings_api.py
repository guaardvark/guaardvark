import logging
import os
from datetime import datetime

from flask import Blueprint, current_app, jsonify, request

try:
    from loguru import logger as loguru_logger
except Exception:  # pragma: no cover - optional dependency
    loguru_logger = logging.getLogger(__name__)
from backend.models import Setting, SystemSetting, db
from backend.utils.response_utils import error_response, success_response
from backend.utils.password_validation import validate_password_strength
from backend.utils.settings_utils import get_web_access, redact_exception

settings_bp = Blueprint("settings_api", __name__, url_prefix="/api/settings")


_ADV_HANDLER_ID = None


def _set_logging_level(enabled: bool) -> None:
    """Adjust root logger levels and manage loguru debug file."""
    global _ADV_HANDLER_ID
    level = logging.DEBUG if enabled else logging.INFO
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    for handler in root_logger.handlers:
        handler.setLevel(level)

    if enabled and _ADV_HANDLER_ID is None:
        log_file = os.path.join(
            current_app.config.get("LOG_DIR", "logs"),
            f"debug_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log",
        )
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        _ADV_HANDLER_ID = loguru_logger.add(
            log_file, level="DEBUG", format="{time} {level} {message}", serialize=False
        )
        loguru_logger.debug("Advanced debug logging enabled")
    elif not enabled and _ADV_HANDLER_ID is not None:
        loguru_logger.remove(_ADV_HANDLER_ID)
        loguru_logger.debug("Advanced debug logging disabled")
        _ADV_HANDLER_ID = None


@settings_bp.route("/network_access", methods=["GET"])
def get_network_access_route():
    """Network Access: the mode, its sub-options as stored, and what is in
    effect (backend/utils/network_access.py snapshot())."""
    from backend.utils import network_access

    return success_response(network_access.snapshot())


_NETWORK_ACCESS_BOOLS = ("web_search", "model_code_network", "trust_local_network")


@settings_bp.route("/network_access", methods=["POST"])
def set_network_access_route():
    """Change any of {"mode", "web_search", "model_code_network",
    "trust_local_network"}; answers with the new snapshot. Protected: this
    machine or the key (auth_guard.NETWORK_CONTROL_MUTATION_PREFIXES)."""
    from backend.services.trust_local_network_service import TrustLocalNetworkRefused
    from backend.utils import network_access as na

    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json(silent=True) or {}
    mode = data.get("mode")
    if mode is not None and mode not in na.MODES:
        return error_response(f"mode is one of {', '.join(na.MODES)}.", status_code=400)
    for key in _NETWORK_ACCESS_BOOLS:
        if key in data and not isinstance(data[key], bool):
            return error_response(f"{key} is true or false.", status_code=400)
    if mode is None and not any(key in data for key in _NETWORK_ACCESS_BOOLS):
        return error_response("Send mode, web_search, model_code_network or trust_local_network.",
                              status_code=400)

    web_before = na.web_search_allowed()
    web_stored = data["web_search"] if "web_search" in data else na.web_search_setting()
    web_after = (mode or na.get_mode()) == na.INTERNET and web_stored
    if web_after and not web_before and _screen_agent_running():
        return error_response(
            "Web search can't be turned on while the screen agent is running a task. "
            "Stop the agent first.",
            status_code=409,
        )
    if data.get("model_code_network") and not web_stored:
        return error_response(
            "Turn on Web search first: internet for code the assistant runs is part of it.",
            status_code=409,
        )
    try:
        if "web_search" in data:
            na.set_web_search(data["web_search"])
        if "model_code_network" in data:
            na.set_model_code_network(data["model_code_network"])
        if "trust_local_network" in data:
            na.set_trust_local_network(data["trust_local_network"])
        if mode is not None:
            na.set_mode(mode)
    except (TrustLocalNetworkRefused, na.NetworkAccessNotManageable) as e:
        return error_response(e.message, status_code=409)
    except Exception as e:
        current_app.logger.error(f"Failed to update Network Access: {e}", exc_info=True)
        return error_response("Could not save Network Access", status_code=500)
    snapshot = na.snapshot()
    if snapshot["effective"]["web_search"] != web_before:
        from backend.utils.agent_web_gate import enforce

        snapshot["agent_browser"] = enforce(snapshot["effective"]["web_search"], "Settings: Network Access")
    return success_response(snapshot)


@settings_bp.route("/web_access", methods=["GET"])
def get_web_access_route():
    """Web search, the older route: allow_web_search is whether it may run now
    (stored on and Network Access set to Internet); stored is the switch."""
    from backend.utils.network_access import get_mode, web_search_setting

    allow = get_web_access()
    return success_response({
        "allow_web_search": allow,
        "stored": web_search_setting(),
        "network_access_mode": get_mode(),
    })


def _screen_agent_running() -> bool:
    try:
        from backend.services.agent_control_service import get_agent_control_service
        return bool(getattr(get_agent_control_service(), "_active", False))
    except Exception:
        return False


@settings_bp.route("/web_access", methods=["POST"])
def set_web_access():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    allow = bool(data.get("allow_web_search"))
    if allow and _screen_agent_running():
        # The agent's browser can open this app's own Settings page, and with
        # web access off its first move was to go there (2026-10-03). Turning
        # web access on is for a person, with the agent idle.
        return error_response(
            "Web access can't be turned on while the screen agent is running a task. "
            "Stop the agent first.",
            status_code=409,
        )
    try:
        _put_bool_setting("allow_web_search", allow)
        # "Code it runs" is a sub-option of Web access. Turning Web access off
        # clears it, so turning Web access back on later does not quietly
        # give model-run code the internet again.
        if not allow:
            _put_bool_setting("model_code_network", False)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update web access setting: {e}")
        return error_response("Failed to update setting", status_code=500)
    # The screen agent's browser follows the setting too; without this it
    # kept reaching any site with web access off.
    from backend.utils.agent_web_gate import enforce
    from backend.utils.network_access import get_mode

    effective = get_web_access()
    agent_browser = enforce(effective, "Settings: web access")
    payload = {"allow_web_search": effective, "stored": allow,
               "network_access_mode": get_mode(), "agent_browser": agent_browser}
    if not allow:
        payload["model_code_network"] = False
    return success_response(payload)


def _put_bool_setting(key: str, value: bool) -> None:
    """Stage a "true"/"false" Setting row; the caller commits."""
    setting = db.session.get(Setting, key)
    if setting:
        setting.value = "true" if value else "false"
    else:
        db.session.add(Setting(key=key, value="true" if value else "false"))


@settings_bp.route("/address_provider", methods=["GET"])
def get_address_provider():
    """Address-suggestion provider status. The key itself is never returned."""
    from backend.services import address_lookup

    return success_response(
        {
            "provider": address_lookup.provider_name(),
            "has_key": bool(address_lookup.api_key()),
            "available": address_lookup.is_configured(),
            "unavailable_reason": address_lookup.unavailable_reason(),
            "attribution": address_lookup.ATTRIBUTION,
        }
    )


@settings_bp.route("/address_provider", methods=["POST"])
def set_address_provider():
    """Store the provider name and/or key. An empty key clears it.

    Address fields keep working from on-file addresses either way; this only
    controls the optional third-party source.
    """
    from backend.services import address_lookup

    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json() or {}
    updates = {}
    if "provider" in data:
        updates[address_lookup.PROVIDER_SETTING] = (
            str(data.get("provider") or "").strip().lower()
            or address_lookup.DEFAULT_PROVIDER
        )
    if "api_key" in data:
        updates[address_lookup.API_KEY_SETTING] = str(data.get("api_key") or "").strip()
    if not updates:
        return error_response("Nothing to update")
    try:
        for key, value in updates.items():
            setting = db.session.get(Setting, key)
            if setting:
                setting.value = value
            else:
                db.session.add(Setting(key=key, value=value))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            "Failed to update address provider setting: %s",
            redact_exception(e, *updates),
        )
        return error_response("Failed to update setting", status_code=500)
    return success_response(
        {
            "provider": address_lookup.provider_name(),
            "has_key": bool(address_lookup.api_key()),
            "available": address_lookup.is_configured(),
            "unavailable_reason": address_lookup.unavailable_reason(),
        }
    )


@settings_bp.route("/verbatim_prompts", methods=["GET"])
def get_verbatim_prompts():
    """Whether image/video prompts go to the model verbatim (director-LLM rewrite OFF).

    ``enabled`` is the effective value the generators use. ``stored`` is the
    toggle's own value; ``forced_by_env`` says VERBATIM_PROMPTS overrides it.
    """
    from backend.services.media_director import verbatim_prompts_env_forced

    try:
        row = db.session.get(SystemSetting, "verbatim_prompts")
        stored = bool(row and str(row.value).lower() == "true")
    except Exception:
        stored = False
    forced = verbatim_prompts_env_forced()
    return success_response({"enabled": stored or forced, "stored": stored, "forced_by_env": forced})


@settings_bp.route("/chat_image_model", methods=["GET"])
def get_chat_image_model_route():
    """Persisted Stable Diffusion / image-edit model for chat (/imagemodel, generate_image, edit_image)."""
    from backend.utils.settings_utils import get_chat_image_model

    return success_response({"model": get_chat_image_model()})


@settings_bp.route("/chat_image_model", methods=["POST"])
def set_chat_image_model_route():
    """Set the chat image model (e.g. auto, zimage-turbo, sd-xl, kontext)."""
    if not request.is_json:
        return error_response("Request must be JSON")
    model = (request.get_json().get("model") or "auto").strip() or "auto"
    try:
        from backend.utils.settings_utils import save_setting

        save_setting("chat_image_model", model)
    except Exception as e:
        current_app.logger.error(f"Failed to update chat_image_model setting: {e}")
        return error_response("Failed to update setting", status_code=500)
    return success_response({"model": model})


@settings_bp.route("/active_video_model", methods=["GET"])
def get_active_video_model_route():
    """Persisted video-model default plus the resolved t2v/i2v/scene ids."""
    from backend.utils.settings_utils import get_active_video_model, get_active_video_model_overrides
    from backend.services.video_model_registry import resolve_active_video_model

    overrides = get_active_video_model_overrides()
    resolved = {}
    for role in ("t2v", "i2v", "scene"):
        mid, err = resolve_active_video_model(role, comfyui_down_ok=True)
        resolved[role] = {"model": mid, "error": err}
    return success_response({
        "model": get_active_video_model(),
        "i2v": overrides["i2v"],
        "music_video": overrides["music_video"],
        "film_crew": overrides["film_crew"],
        "resolved": resolved,
    })


@settings_bp.route("/active_video_model", methods=["POST"])
def set_active_video_model_route():
    """Set the global video model and optional per-pipeline overrides.

    Empty string clears a field (inherit / hardware fallback). An id that is
    unknown or not installed is refused.
    """
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json() or {}
    from backend.utils.settings_utils import save_setting
    from backend.services.video_model_registry import preflight_video_model, VIDEO_MODEL_REGISTRY

    mapping = {
        "model": "active_video_model",
        "i2v": "active_video_model_i2v",
        "music_video": "active_video_model_music_video",
        "film_crew": "active_video_model_film_crew",
    }
    saved = {}
    for field, key in mapping.items():
        if field not in data:
            continue
        value = (data.get(field) or "").strip()
        if value:
            if value not in VIDEO_MODEL_REGISTRY:
                return error_response(f"Unknown video model '{value}'", 400)
            ready, err = preflight_video_model(value)
            if not ready:
                return error_response(err or f"{value} is not installed", 400)
        try:
            save_setting(key, value)
        except Exception as e:
            current_app.logger.error(f"Failed to update {key}: {e}")
            return error_response("Failed to update setting", status_code=500)
        saved[field] = value
    return success_response(saved)


@settings_bp.route("/media_models", methods=["GET"])
def get_media_models():
    """Stills / cast-train / max-quality model registry + current selections.

    Same philosophy as the Ollama model picker: one registry, Settings chooses
    defaults, Cast/Image Gen honor them. Z-Image Turbo is the product default;
    FLUX is max-quality; SDXL is legacy only.
    """
    try:
        from backend.services.media_model_registry import public_settings_payload
        return success_response(public_settings_payload())
    except Exception as e:
        current_app.logger.error(f"Failed to read media models: {e}")
        return error_response("Failed to read media models", status_code=500)


@settings_bp.route("/media_models", methods=["POST"])
def set_media_models():
    """Update media model defaults. Body may include any of:
    stills_model, cast_train_base, max_quality_model,
    character_lora_strength_zimage / _sdxl / _flux.
    """
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json() or {}
    try:
        from backend.services import media_model_registry as mmr
        out = {}
        if "stills_model" in data and data["stills_model"] is not None:
            out["stills_model"] = mmr.set_stills_model_setting(str(data["stills_model"]))
        if "cast_train_base" in data and data["cast_train_base"] is not None:
            out["cast_train_base"] = mmr.set_cast_train_base_setting(str(data["cast_train_base"]))
        if "max_quality_model" in data and data["max_quality_model"] is not None:
            out["max_quality_model"] = mmr.set_max_quality_model_setting(str(data["max_quality_model"]))
        for fam_key, fam in (
            ("character_lora_strength_zimage", "zimage"),
            ("character_lora_strength_sdxl", "sdxl"),
            ("character_lora_strength_flux", "flux"),
        ):
            if fam_key in data and data[fam_key] is not None:
                out[fam_key] = mmr.set_character_lora_strength(fam, float(data[fam_key]))
        payload = mmr.public_settings_payload()
        payload["updated"] = out
        return success_response(payload)
    except ValueError as e:
        return error_response(str(e), status_code=400)
    except Exception as e:
        current_app.logger.error(f"Failed to update media models: {e}")
        return error_response("Failed to update media models", status_code=500)


@settings_bp.route("/verbatim_prompts", methods=["POST"])
def set_verbatim_prompts():
    """Toggle 'verbatim prompts' — when ON, the user's EXACT words go straight to the
    image/video model with no gemma enrichment/softening. Off by default. (env
    VERBATIM_PROMPTS=1 force-enables regardless, for a guaranteed-on live demo.)"""
    if not request.is_json:
        return error_response("Request must be JSON")
    enabled = bool(request.get_json().get("enabled"))
    try:
        row = db.session.get(SystemSetting, "verbatim_prompts")
        if row:
            row.value = "true" if enabled else "false"
        else:
            db.session.add(SystemSetting(key="verbatim_prompts", value="true" if enabled else "false"))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update verbatim_prompts setting: {e}")
        return error_response("Failed to update setting", status_code=500)
    from backend.services.media_director import verbatim_prompts_env_forced

    forced = verbatim_prompts_env_forced()
    return success_response({"enabled": enabled or forced, "stored": enabled, "forced_by_env": forced})


@settings_bp.route("/image_keep_loaded", methods=["GET"])
def get_image_keep_loaded():
    """Minutes an image model stays loaded after a batch (0 = unload at once)."""
    from backend.utils.settings_utils import (
        IMAGE_KEEP_LOADED_MAX_MINUTES,
        get_image_keep_loaded_minutes,
    )

    return success_response({
        "minutes": get_image_keep_loaded_minutes(),
        "max_minutes": IMAGE_KEEP_LOADED_MAX_MINUTES,
    })


@settings_bp.route("/image_keep_loaded", methods=["POST"])
def set_image_keep_loaded():
    """Set how long an image model stays loaded after a batch. Applies from the
    next batch's end; turning it off unloads a model being kept now."""
    if not request.is_json:
        return error_response("Request must be JSON")
    from backend.utils.settings_utils import set_image_keep_loaded_minutes

    minutes = set_image_keep_loaded_minutes((request.get_json() or {}).get("minutes"))
    if minutes == 0:
        try:
            from backend.services import offline_image_generator as oig
            gen = oig._generator_instance
            if gen is not None:
                gen.release_kept_pipeline()
        except Exception as e:
            current_app.logger.warning(f"Could not unload the kept image model: {e}")
    return success_response({"minutes": minutes})


@settings_bp.route("/advanced_debug", methods=["GET"])
def get_advanced_debug():
    enabled = False
    try:
        setting = db.session.get(Setting, "advanced_debug")
        if setting and setting.value == "true":
            enabled = True
    except Exception as e:
        current_app.logger.error(f"Failed to read advanced debug setting: {e}")
    return success_response({"advanced_debug": enabled})


@settings_bp.route("/advanced_debug", methods=["POST"])
def set_advanced_debug():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    enabled = bool(data.get("advanced_debug"))
    try:
        setting = db.session.get(Setting, "advanced_debug")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            setting = Setting(
                key="advanced_debug", value="true" if enabled else "false"
            )
            db.session.add(setting)
        db.session.commit()
        _set_logging_level(enabled)
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            f"Failed to update advanced debug setting: {e}", exc_info=True
        )
        return error_response("Failed to update setting", status_code=500)
    return success_response({"advanced_debug": enabled})


@settings_bp.route("/confine_tool_paths", methods=["GET"])
def get_confine_tool_paths_route():
    from backend.utils.settings_utils import get_confine_tool_paths

    return success_response({"confine_tool_paths": get_confine_tool_paths()})


@settings_bp.route("/confine_tool_paths", methods=["POST"])
def set_confine_tool_paths_route():
    if not request.is_json:
        return error_response("Request must be JSON")
    from backend.utils.settings_utils import get_confine_tool_paths, set_confine_tool_paths

    set_confine_tool_paths(bool(request.get_json().get("confine_tool_paths")))
    return success_response({"confine_tool_paths": get_confine_tool_paths()})


@settings_bp.route("/job_priority", methods=["GET"])
def get_job_priority_route():
    """Job order (services/job_arbiter.py): fifo, balanced or interactive."""
    return success_response(_job_order_payload())


def _job_order_payload() -> dict:
    from backend.utils.settings_utils import JOB_ORDER_MODES, get_job_order_mode

    mode = get_job_order_mode()
    return {"job_order_mode": mode, "job_priority_enabled": mode != "fifo", "modes": list(JOB_ORDER_MODES)}


@settings_bp.route("/job_priority", methods=["POST"])
def set_job_priority_route():
    """Send {"job_order_mode": "fifo" | "balanced" | "interactive"}, or the older
    {"job_priority_enabled": true | false} (true is interactive, false is fifo)."""
    from backend.utils.settings_utils import JOB_ORDER_MODES, set_job_order_mode

    payload = request.get_json(silent=True) or {}
    mode = payload.get("job_order_mode")
    if mode is None and isinstance(payload.get("job_priority_enabled"), bool):
        mode = "interactive" if payload["job_priority_enabled"] else "fifo"
    if mode not in JOB_ORDER_MODES:
        return error_response(f'Send {{"job_order_mode": one of {", ".join(JOB_ORDER_MODES)}}}.', 400)
    set_job_order_mode(mode)
    return success_response(_job_order_payload())


def _commercial_safe_payload() -> dict:
    """The switch and the licenses acknowledged so far, newest first."""
    from backend.services import model_license

    acks = [{"key": key, **value} for key, value in model_license.acknowledged().items()]
    acks.sort(key=lambda a: str(a.get("at") or ""), reverse=True)
    return {"commercial_safe_models": model_license.commercial_safe_enabled(), "acknowledged": acks}


@settings_bp.route("/commercial_safe_models", methods=["GET"])
def get_commercial_safe_models_route():
    """Commercial-safe models: whether only commercially licensed models install and run,
    and which licenses with conditions the person has acknowledged (services/model_license.py)."""
    return success_response(_commercial_safe_payload())


@settings_bp.route("/commercial_safe_models", methods=["POST"])
def set_commercial_safe_models_route():
    payload = request.get_json(silent=True) or {}
    enabled = payload.get("commercial_safe_models")
    if not isinstance(enabled, bool):
        return error_response('Send {"commercial_safe_models": true} or false.', 400)
    from backend.services.model_license import set_commercial_safe_enabled

    set_commercial_safe_enabled(enabled)
    return success_response(_commercial_safe_payload())


@settings_bp.route("/commercial_safe_models/acknowledge", methods=["POST"])
def acknowledge_commercial_license_route():
    """Record "I meet these conditions" (or "I've checked this license") for one
    license. Body: {key}, as a refusal or a model row names it. The key must be
    one a model on this install carries with a license that can be acknowledged;
    what is stored about it is the server's own license record."""
    payload = request.get_json(silent=True) or {}
    from backend.services import model_license

    try:
        model_license.acknowledge(payload.get("key"))
    except model_license.NotAcknowledgeable as e:
        return error_response(str(e), 400)
    return success_response(_commercial_safe_payload())


@settings_bp.route("/commercial_safe_models/revoke", methods=["POST"])
def revoke_commercial_license_route():
    """Withdraw one acknowledgement. Body: {key}."""
    payload = request.get_json(silent=True) or {}
    key = payload.get("key")
    if not isinstance(key, str) or not key.strip():
        return error_response("A license key is required.", 400)
    from backend.services import model_license

    model_license.revoke(key)
    return success_response(_commercial_safe_payload())


@settings_bp.route("/install_counter", methods=["GET"])
def get_install_counter_route():
    """The opt-in install counter (services/install_counter.py): the switch, the
    last outcome and the exact body a count sends."""
    from backend.services import install_counter

    return success_response(install_counter.status())


@settings_bp.route("/install_counter", methods=["POST"])
def set_install_counter_route():
    """Turn counting on (today's count is sent at once) or off. Body: {"enabled": true} or false."""
    payload = request.get_json(silent=True) or {}
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        return error_response('Send {"enabled": true} or false.', status_code=400)
    from backend.services import install_counter

    return success_response(install_counter.set_enabled(enabled))


@settings_bp.route("/install_counter/forget", methods=["POST"])
def forget_install_counter_route():
    """Turn counting off and ask the server to delete this install's counts. Takes no body."""
    from backend.services import install_counter

    return success_response(install_counter.forget())


def _outside_agents_payload() -> dict:
    from backend.mcp import config as mcp_config

    return {"switches": mcp_config.outside_agents(),
            "tools": {switch: list(tools) for switch, tools in mcp_config.OUTSIDE_AGENT_SWITCHES.items()}}


@settings_bp.route("/outside_agents", methods=["GET"])
def get_outside_agents_route():
    """What outside agents (MCP clients) may do beyond the default tools: the
    three switches, all off on a new install, and the tools each one offers
    (backend/mcp/config.py OUTSIDE_AGENT_SWITCHES)."""
    return success_response(_outside_agents_payload())


@settings_bp.route("/outside_agents", methods=["POST"])
def set_outside_agents_route():
    """Turn switches on or off. Body: any of {"chat", "self_improvement",
    "agent_tasks"}, each true or false. Kept in data/config/mcp.json; an MCP
    client sees the change when its server next starts. Protected: this machine
    or the key (auth_guard.MUTATION_PROTECTED_PREFIXES)."""
    from backend.mcp import config as mcp_config

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return error_response("Send chat, self_improvement or agent_tasks, each true or false.", status_code=400)
    try:
        mcp_config.set_outside_agents(data)
    except ValueError as e:
        return error_response(str(e), status_code=400)
    return success_response(_outside_agents_payload())


@settings_bp.route("/llm_debug", methods=["GET"])
def get_llm_debug():
    enabled = False
    try:
        setting = db.session.get(Setting, "llm_debug")
        if setting and setting.value == "true":
            enabled = True
    except Exception as e:
        current_app.logger.error(f"Failed to read llm_debug setting: {e}")
    return success_response({"llm_debug": enabled})


@settings_bp.route("/llm_debug", methods=["POST"])
def set_llm_debug():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    enabled = bool(data.get("llm_debug"))
    try:
        setting = db.session.get(Setting, "llm_debug")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            setting = Setting(
                key="llm_debug", value="true" if enabled else "false"
            )
            db.session.add(setting)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            f"Failed to update llm_debug setting: {e}", exc_info=True
        )
        return error_response("Failed to update setting", status_code=500)
    import backend.utils.settings_utils as settings_utils
    settings_utils._llm_debug_seen = enabled
    return success_response({"llm_debug": enabled})


@settings_bp.route("/rules_enabled", methods=["GET"])
def get_rules_enabled():
    """Global chat-rules toggle. When off, chat engines skip RulesPage
    lookups and use the hardcoded default prompt. Default: off."""
    enabled = False
    try:
        setting = db.session.get(Setting, "rules_enabled")
        if setting and (setting.value or "").lower() in ("true", "1", "yes"):
            enabled = True
    except Exception as e:
        current_app.logger.error(f"Failed to read rules_enabled setting: {e}")
    return success_response({"rules_enabled": enabled})


@settings_bp.route("/rules_enabled", methods=["POST"])
def set_rules_enabled():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    enabled = bool(data.get("rules_enabled"))
    try:
        setting = db.session.get(Setting, "rules_enabled")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            setting = Setting(
                key="rules_enabled", value="true" if enabled else "false"
            )
            db.session.add(setting)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            f"Failed to update rules_enabled setting: {e}", exc_info=True
        )
        return error_response("Failed to update setting", status_code=500)
    # The switch gates the persona and rules block baked into the chat prompt.
    from backend.services.brain_state import refresh_chat_prompts
    refresh_chat_prompts()
    return success_response({"rules_enabled": enabled})


def _save_settings(values: dict) -> None:
    for key, value in values.items():
        row = db.session.get(Setting, key)
        if row:
            row.value = value
        else:
            db.session.add(Setting(key=key, value=value))
    db.session.commit()


def _context_cards_state() -> dict:
    from backend.services import context_cards, page_store

    context_cards.forget_settings()
    page_store._setting_cache.clear()
    return {"enabled": context_cards.enabled(), "page_store": page_store.enabled(),
            "about_you": context_cards.about_text(), "about_max": context_cards.ABOUT_CHARS}


@settings_bp.route("/context_cards", methods=["GET"])
def get_context_cards():
    """The chat's cards (About you, Project Now, Index) and its lookup over earlier chats and outputs, and
    the About-you text. Default: off."""
    return success_response(_context_cards_state())


@settings_bp.route("/context_cards", methods=["POST"])
def set_context_cards():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json() or {}
    from backend.services import context_cards

    values = {}
    if "enabled" in data:
        on = bool(data.get("enabled"))
        values[context_cards.SETTING] = "true" if on else "false"
        if on:
            # The Index card and the lookup read the page store.
            values["context_page_store"] = "true"
    if "about_you" in data:
        values[context_cards.ABOUT_SETTING] = str(data.get("about_you") or "").strip()[:context_cards.ABOUT_CHARS]
    if not values:
        return error_response("Nothing to change: send enabled or about_you")
    try:
        _save_settings(values)
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to save context cards settings: {e}", exc_info=True)
        return error_response("Failed to update setting", status_code=500)
    return success_response(_context_cards_state())


@settings_bp.route("/plan_mode_default", methods=["GET"])
def get_plan_mode_default():
    """Whether new chats start in plan mode (research first, act on an
    approved plan). Per-chat /plan overrides it. Default: off."""
    from backend.services.plan_mode import default_plan_mode
    return success_response({"plan_mode_default": default_plan_mode()})


@settings_bp.route("/plan_mode_default", methods=["POST"])
def set_plan_mode_default():
    if not request.is_json:
        return error_response("Request must be JSON")
    enabled = bool(request.get_json().get("plan_mode_default"))
    try:
        setting = db.session.get(Setting, "plan_mode_default")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            db.session.add(Setting(key="plan_mode_default", value="true" if enabled else "false"))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update plan_mode_default setting: {e}", exc_info=True)
        return error_response("Could not save the setting", 500)
    return success_response({"plan_mode_default": enabled})


@settings_bp.route("/model_code_network", methods=["GET"])
def get_model_code_network():
    """Whether code the chat model writes and runs (execute_python,
    execute_javascript) may use the network: a sub-option of Web access that
    counts only while Web access is on. Default: off."""
    from backend.services.code_sandbox import network_allowed
    return success_response({"model_code_network": network_allowed()})


@settings_bp.route("/model_code_network", methods=["POST"])
def set_model_code_network():
    if not request.is_json:
        return error_response("Request must be JSON")
    enabled = bool(request.get_json().get("model_code_network"))
    if enabled and not get_web_access():
        from backend.utils.network_access import INTERNET, blocked_message, get_mode

        mode = get_mode()
        if mode != INTERNET:
            return error_response(blocked_message("", mode, INTERNET), status_code=409)
        return error_response(
            "Turn on Web access first: internet for code the assistant runs is part of it.",
            status_code=409,
        )
    try:
        _put_bool_setting("model_code_network", enabled)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update model_code_network setting: {e}", exc_info=True)
        return error_response("Could not save the setting", 500)
    return success_response({"model_code_network": enabled})


@settings_bp.route("/chat_thinking_default", methods=["GET"])
def get_chat_thinking_default():
    """Global default for whether thinking-capable models (gemma4:12b, qwen3, ...)
    use chain-of-thought in chat. Off = faster replies. Per-chat /thinking on|off
    overrides this. Default: off."""
    enabled = False
    try:
        setting = db.session.get(Setting, "chat_thinking_default")
        if setting and (setting.value or "").lower() in ("true", "1", "yes"):
            enabled = True
    except Exception as e:
        current_app.logger.error(f"Failed to read chat_thinking_default setting: {e}")
    return success_response({"chat_thinking_default": enabled})


@settings_bp.route("/chat_thinking_default", methods=["POST"])
def set_chat_thinking_default():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    enabled = bool(data.get("chat_thinking_default"))
    try:
        setting = db.session.get(Setting, "chat_thinking_default")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            setting = Setting(
                key="chat_thinking_default", value="true" if enabled else "false"
            )
            db.session.add(setting)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            f"Failed to update chat_thinking_default setting: {e}", exc_info=True
        )
        return error_response("Failed to update setting", status_code=500)
    return success_response({"chat_thinking_default": enabled})


@settings_bp.route("/chat_model_while_rendering", methods=["GET"])
def get_chat_model_while_rendering():
    """The model chat answers with while a render or training job holds the
    GPU: the saved choice, the installed models offered for it and what the
    automatic choice resolves to."""
    from backend.services import render_time_chat
    return success_response(render_time_chat.settings_state())


@settings_bp.route("/chat_model_while_rendering", methods=["POST"])
def set_chat_model_while_rendering():
    """Body: {"choice": "auto" | "same" | "<one of the offered model names>"}."""
    from backend.services import render_time_chat
    data = request.get_json(silent=True) or {}
    choice = str(data.get("choice") or "").strip()
    if choice not in (render_time_chat.AUTO, render_time_chat.SAME) and choice not in {
            row["name"] for row in render_time_chat.offered()}:
        return error_response(
            'Send {"choice": "auto"}, {"choice": "same"} or one of the offered model names.', 400)
    try:
        setting = db.session.get(Setting, render_time_chat.SETTING_KEY)
        if setting:
            setting.value = choice
        else:
            db.session.add(Setting(key=render_time_chat.SETTING_KEY, value=choice))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update {render_time_chat.SETTING_KEY}: {e}", exc_info=True)
        return error_response("Failed to update setting", status_code=500)
    return success_response(render_time_chat.settings_state())


@settings_bp.route("/chat_tools_always_approved", methods=["GET"])
def get_chat_tools_always_approved():
    """Tools chat runs without an approval card or file card."""
    from backend.services.tool_approval_prefs import always_approved
    return success_response({"tools": sorted(always_approved())})


@settings_bp.route("/chat_tools_always_approved", methods=["POST"])
def set_chat_tools_always_approved():
    """Body: {"add": [...]}, {"remove": [...]} or {"tools": [...]} to replace."""
    from backend.services import tool_approval_prefs as prefs
    data = request.get_json(silent=True) or {}
    try:
        if isinstance(data.get("tools"), list):
            stored = prefs.set_always_approved(data["tools"])
        else:
            if isinstance(data.get("add"), list):
                prefs.allow_always(data["add"])
            if isinstance(data.get("remove"), list):
                prefs.ask_again(data["remove"])
            stored = sorted(prefs.always_approved())
    except Exception as e:
        current_app.logger.error(f"Failed to update always-approved tools: {e}", exc_info=True)
        return error_response("Failed to update setting", status_code=500)
    return success_response({"tools": stored})


@settings_bp.route("/agent_taint_approval", methods=["GET"])
def get_agent_taint_approval():
    """Whether a run that read outside content asks before each change (run_taint)."""
    from backend.services import run_taint
    return success_response({"agent_taint_approval": run_taint.enabled()})


@settings_bp.route("/agent_taint_approval", methods=["POST"])
def set_agent_taint_approval():
    """Body: {"agent_taint_approval": bool}."""
    from backend.services import run_taint
    data = request.get_json(silent=True) or {}
    if not isinstance(data.get("agent_taint_approval"), bool):
        return error_response("agent_taint_approval must be true or false")
    try:
        run_taint.set_enabled(data["agent_taint_approval"])
    except Exception as e:
        current_app.logger.error(f"Failed to save agent_taint_approval: {e}", exc_info=True)
        return error_response("Failed to update setting", status_code=500)
    return success_response({"agent_taint_approval": run_taint.enabled()})


@settings_bp.route("/behavior_learning", methods=["GET"])
def get_behavior_learning():
    enabled = False
    try:
        setting = db.session.get(Setting, "behavior_learning_enabled")
        if setting and setting.value == "true":
            enabled = True
    except Exception as e:
        current_app.logger.error(f"Failed to read behavior learning setting: {e}")
    return success_response({"behavior_learning_enabled": enabled})


@settings_bp.route("/behavior_learning", methods=["POST"])
def set_behavior_learning():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    enabled = bool(data.get("behavior_learning_enabled"))
    try:
        setting = db.session.get(Setting, "behavior_learning_enabled")
        if setting:
            setting.value = "true" if enabled else "false"
        else:
            setting = Setting(
                key="behavior_learning_enabled", value="true" if enabled else "false"
            )
            db.session.add(setting)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(
            f"Failed to update behavior learning setting: {e}", exc_info=True
        )
        return error_response("Failed to update setting", status_code=500)
    return success_response({"behavior_learning_enabled": enabled})


@settings_bp.route("/branding", methods=["GET"])
def get_branding():
    """Return system branding settings."""
    name = None
    logo = None
    try:
        name_row = db.session.get(SystemSetting, "system_name")
        logo_row = db.session.get(SystemSetting, "logo_path")
        if name_row:
            name = name_row.value
        if logo_row:
            logo = logo_row.value
    except Exception as e:
        current_app.logger.error(f"Failed to read system settings: {e}")
    # No logo set stays empty: the frontend then draws the built-in mark. The
    # system/profile-default.png this used to name ships with no install.
    # The active profile rides on this response: it is the only config fetch
    # the frontend makes at startup. DB branding wins over the profile's brand.
    from backend import profiles as P
    profile = P.active_profile()
    if not name and profile.brand.get("app_name"):
        name = profile.brand["app_name"]
    # Saving the answer is protected, so the first-run question goes only to
    # a browser that can save it: this machine, one signed in with the key,
    # or any local device while network access is on.
    from backend.utils.auth_guard import caller_is_authorized
    return success_response({
        "system_name": name,
        "logo_path": logo,
        "profile": profile.public_dict(),
        "profile_first_run": not P.profile_chosen() and caller_is_authorized(),
    })


@settings_bp.route("/profile", methods=["GET"])
def get_profile():
    """The running profile, the one .env names for the next start, and the choices."""
    from backend import profiles as P
    active = P.active_profile()
    available = []
    for name, (source, path) in P.available_profiles().items():
        try:
            loaded = P.load_profile(name)
            available.append({"name": name, "label": loaded.label, "description": loaded.description, "source": source})
        except Exception:  # pragma: no cover - load_profile never raises
            available.append({"name": name, "label": name, "description": "", "source": source})
    from backend import extensions as X
    return success_response({
        "active": active.public_dict(),
        "configured": P.configured_name() or P.DEFAULT_PROFILE,
        "named": P.configured_name() is not None,
        "available": available,
        "env_writable": P.env_file_writable(),
        "extensions": X.load_report(),
    })


@settings_bp.route("/profile", methods=["POST"])
def set_profile():
    """Persist a profile choice to .env. Applies on the next start: feature
    flags are read once at boot, so a live switch would half-apply."""
    from backend import profiles as P
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()
    try:
        P.set_configured_name(name)
        P.mark_profile_chosen()
    except ValueError as e:
        return error_response(str(e), 400)
    except OSError as e:
        return error_response(f"could not write .env: {e}", 500)
    # Applying the running profile again changes nothing; only a different one needs a restart.
    return success_response({"name": name, "restart_required": name != P.active_profile().name})


OLLAMA_KEEP_ENV = "GUAARDVARK_OLLAMA_KEEP_RUNNING"
OLLAMA_EXTERNAL_ENV = "GUAARDVARK_OLLAMA_EXTERNAL"


def _env_flag(value) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


@settings_bp.route("/ollama_lifecycle", methods=["GET"])
def get_ollama_lifecycle():
    """How stop.sh and start.sh treat Ollama, as recorded in .env.

    "external" comes from the plugin manager's own reader, so the card shows
    the switch the manager enforces (in a container with no .env, the
    exported variable).
    """
    from backend import profiles as P
    from backend.plugins.plugin_manager import ollama_is_external
    return success_response({
        "keep_running": _env_flag(P.read_env_value(OLLAMA_KEEP_ENV)),
        "external": ollama_is_external(),
        "env_writable": P.env_file_writable(),
    })


@settings_bp.route("/ollama_lifecycle", methods=["POST"])
def set_ollama_lifecycle():
    """Persist the Ollama policy to .env. stop.sh reads it on every stop, start.sh on
    every start, so no restart is needed."""
    from backend import profiles as P
    payload = request.get_json(silent=True) or {}
    try:
        if "keep_running" in payload:
            P.set_env_value(OLLAMA_KEEP_ENV, "1" if _env_flag(payload["keep_running"]) else None)
        if "external" in payload:
            P.set_env_value(OLLAMA_EXTERNAL_ENV, "1" if _env_flag(payload["external"]) else None)
    except ValueError as e:
        return error_response(str(e), 400)
    except OSError as e:
        return error_response(f"could not write .env: {e}", 500)
    from backend.plugins.plugin_manager import ollama_is_external
    return success_response({
        "keep_running": _env_flag(P.read_env_value(OLLAMA_KEEP_ENV)),
        "external": ollama_is_external(),
    })


@settings_bp.route("/comfyui_lifecycle", methods=["GET"])
def get_comfyui_lifecycle():
    """The ComfyUI card's "I run ComfyUI myself" switch, read the way the
    plugin manager enforces it."""
    from backend import profiles as P
    from backend.plugins.plugin_manager import comfyui_is_external
    return success_response({
        "external": comfyui_is_external(),
        "env_writable": P.env_file_writable(),
    })


@settings_bp.route("/comfyui_lifecycle", methods=["POST"])
def set_comfyui_lifecycle():
    """Persist the switch to .env. The backend reads it on every action and
    stop.sh/start.sh on their next run, so no restart is needed."""
    from backend import profiles as P
    from backend.plugins.plugin_manager import COMFYUI_EXTERNAL_ENV, comfyui_is_external
    payload = request.get_json(silent=True) or {}
    try:
        if "external" in payload:
            P.set_env_value(COMFYUI_EXTERNAL_ENV, "1" if _env_flag(payload["external"]) else None)
    except ValueError as e:
        return error_response(str(e), 400)
    except OSError as e:
        return error_response(f"could not write .env: {e}", 500)
    # The card's Running state depends on the switch (no instance check on
    # the user's own server), so pages showing it get a fresh snapshot.
    try:
        from backend.services.plugin_status_emitter import emit_plugins_snapshot
        emit_plugins_snapshot("comfyui:external")
    except Exception:  # noqa: BLE001 - the switch is saved either way
        pass
    return success_response({"external": comfyui_is_external()})


@settings_bp.route("/chat_keep_ready", methods=["GET"])
def get_chat_keep_ready():
    """Keep ready: whether it is on and what it is doing now."""
    from backend.services import chat_keep_ready
    from backend import profiles as P
    state = chat_keep_ready.status()
    state["env_writable"] = P.env_file_writable()
    return success_response(state)


@settings_bp.route("/chat_keep_ready", methods=["POST"])
def set_chat_keep_ready():
    """Turn Keep ready on or off for this machine. Applies at once."""
    from backend.services import chat_keep_ready
    payload = request.get_json(silent=True) or {}
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        return error_response('Send {"enabled": true} or {"enabled": false}.', 400)
    try:
        chat_keep_ready.set_keep_ready(enabled)
    except chat_keep_ready.KeepReadyRefused as e:
        return error_response(e.message, 409)
    except OSError as e:
        return error_response(f"could not write .env: {e}", 500)
    if enabled:
        # Start the orchestrator's loop if nothing has yet, and check now
        # rather than at its next pass.
        from backend.services.gpu_memory_orchestrator import get_orchestrator
        get_orchestrator()
        chat_keep_ready.keep_ready_pass()
    return success_response(chat_keep_ready.status())


@settings_bp.route("/branding", methods=["POST"])
def set_branding():
    """Update system name and/or logo."""
    name = request.form.get("system_name")
    file = request.files.get("logo")
    logo_rel = None
    try:
        if name is not None:
            row = db.session.get(SystemSetting, "system_name")
            if row:
                row.value = name
            else:
                db.session.add(SystemSetting(key="system_name", value=name))
        if file:
            # Validate file is an image
            if not file.filename or '.' not in file.filename:
                return error_response("Invalid file: must be an image file", status_code=400)
            
            # Get file extension
            file_ext = file.filename.rsplit('.', 1)[1].lower()
            if file_ext not in ['png', 'jpg', 'jpeg', 'gif', 'webp']:
                return error_response("Invalid file type: must be PNG, JPG, JPEG, GIF, or WEBP", status_code=400)
            
            upload_dir = os.path.join(
                current_app.config.get("UPLOAD_FOLDER", "uploads"), "system"
            )
            os.makedirs(upload_dir, exist_ok=True)
            
            # Keep original filename and extension
            from werkzeug.utils import secure_filename
            safe_filename = secure_filename(file.filename)
            logo_rel = os.path.join("system", safe_filename)
            save_path = os.path.join(upload_dir, safe_filename)
            
            file.save(save_path)
            current_app.logger.info(f"Logo saved to: {save_path}")
            current_app.logger.info(f"Logo relative path: {logo_rel}")
            current_app.logger.info(f"Uploads folder: {current_app.config.get('UPLOAD_FOLDER', 'uploads')}")
            current_app.logger.info(f"File exists check: {os.path.exists(save_path)}")
            
            row = db.session.get(SystemSetting, "logo_path")
            if row:
                row.value = logo_rel
            else:
                db.session.add(SystemSetting(key="logo_path", value=logo_rel))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update branding: {e}", exc_info=True)
        return error_response("Failed to update branding", status_code=500)
    return success_response({"system_name": name, "logo_path": logo_rel})


@settings_bp.route("/rag-features", methods=["GET"])
def get_rag_features():
    """Get all RAG-related feature settings"""
    try:
        from backend.config import ENHANCED_CONTEXT_ENABLED, ADVANCED_RAG_ENABLED
        
        # Get database settings (runtime overrides)
        enhanced_context = ENHANCED_CONTEXT_ENABLED
        advanced_rag = ADVANCED_RAG_ENABLED
        
        # Check for database overrides
        try:
            context_setting = db.session.get(Setting, "enhanced_context_enabled")
            if context_setting:
                enhanced_context = context_setting.value == "true"
                
            rag_setting = db.session.get(Setting, "advanced_rag_enabled")
            if rag_setting:
                advanced_rag = rag_setting.value == "true"
                
        except Exception as db_error:
            current_app.logger.warning(f"Failed to read RAG settings from database: {db_error}")
        
        return success_response({
            "enhanced_context": enhanced_context,
            "advanced_rag": advanced_rag,
        })
        
    except Exception as e:
        current_app.logger.error(f"Failed to get RAG features: {e}", exc_info=True)
        return error_response("Failed to get RAG features", status_code=500)


@settings_bp.route("/rag-features", methods=["PUT", "POST"])
def update_rag_features():
    """Update RAG-related feature settings"""
    if not request.is_json:
        return error_response("Request must be JSON")
    
    data = request.get_json()
    
    try:
        # Update settings that are provided
        settings_to_update = {
            "enhanced_context_enabled": data.get("enhanced_context"),
            "advanced_rag_enabled": data.get("advanced_rag"),
        }
        
        updated_settings = {}
        
        for key, value in settings_to_update.items():
            if value is not None:  # Only update if explicitly provided
                bool_value = bool(value)
                str_value = "true" if bool_value else "false"
                
                setting = db.session.get(Setting, key)
                if setting:
                    setting.value = str_value
                else:
                    setting = Setting(key=key, value=str_value)
                    db.session.add(setting)
                
                # Map back to response format
                response_key = key.replace("_enabled", "").replace("_", "_")
                if key == "enhanced_context_enabled":
                    updated_settings["enhanced_context"] = bool_value
                elif key == "advanced_rag_enabled":
                    updated_settings["advanced_rag"] = bool_value
        
        db.session.commit()
        
        return success_response({
            "message": "RAG features updated successfully",
            "updated": updated_settings
        })
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update RAG features: {e}", exc_info=True)
        return error_response("Failed to update RAG features", status_code=500)


@settings_bp.route("/clear_behavior_log", methods=["POST"])
def clear_behavior_log():
    """Clear the user behavior log file."""
    try:
        import os

        from backend.utils.chat_utils import USER_BEHAVIOR_LOG_PATH
        
        if os.path.exists(USER_BEHAVIOR_LOG_PATH):
            # Clear the file by opening it in write mode
            with open(USER_BEHAVIOR_LOG_PATH, "w", encoding="utf-8") as f:
                f.write("")  # Write empty string to clear the file
            current_app.logger.info("User behavior log cleared successfully")
            return success_response(
                {"message": "User behavior log cleared successfully"}
            )
        else:
            return success_response(
                {"message": "User behavior log file does not exist"}
            )
    except Exception as e:
        current_app.logger.error(
            f"Failed to clear user behavior log: {e}", exc_info=True
        )
        return error_response(f"Failed to clear user behavior log: {e}")


@settings_bp.route("/password/validate", methods=["POST"])
def validate_password():
    """Validate password strength according to security requirements."""
    current_app.logger.info("API: Received POST /api/settings/password/validate request")
    
    try:
        data = request.get_json()
        if not data:
            return error_response("No data provided", status_code=400)
        
        password = data.get("password")
        username = data.get("username")
        strict = data.get("strict", True)
        
        if not password:
            return error_response("Password is required", status_code=400)
        
        validation_result = validate_password_strength(password, username, strict)
        
        return success_response({
            "valid": validation_result["is_valid"],
            "errors": validation_result["errors"],
            "requirements": validation_result["requirements"],
            "strength_level": validation_result["strength_level"]
        })
        
    except Exception as e:
        current_app.logger.error(f"Failed to validate password: {e}", exc_info=True)
        return error_response(f"Failed to validate password: {e}")


@settings_bp.route("/password/requirements", methods=["GET"])
def get_password_requirements():
    """Get password requirements for the application."""
    current_app.logger.info("API: Received GET /api/settings/password/requirements request")
    
    try:
        from backend.utils.password_validation import default_password_validator
        
        requirements = default_password_validator.generate_password_requirements_text()
        
        return success_response({
            "requirements": requirements,
            "min_length": default_password_validator.min_length,
            "require_uppercase": default_password_validator.require_uppercase,
            "require_lowercase": default_password_validator.require_lowercase,
            "require_digits": default_password_validator.require_digits,
            "require_special": default_password_validator.require_special,
            "min_special_count": default_password_validator.min_special_count,
            "max_repeating_chars": default_password_validator.max_repeating_chars,
            "forbid_common_passwords": default_password_validator.forbid_common_passwords
        })
        
    except Exception as e:
        current_app.logger.error(f"Failed to get password requirements: {e}", exc_info=True)
        return error_response(f"Failed to get password requirements: {e}")


@settings_bp.route("/security/check", methods=["GET"])
def security_check():
    """What this install exposes and what guards it: the API key (set or not,
    never the key), tool-endpoint protection, the Host and origin checks, debug
    mode, web access, tool file access, and the addresses the backend, web UI,
    Redis, PostgreSQL and each plugin listen on. Read-only
    (backend/services/security_summary.py)."""
    try:
        from backend.services.security_summary import security_summary

        return success_response(security_summary(debug=current_app.debug))
    except Exception as e:
        current_app.logger.error(f"Failed to run security check: {e}", exc_info=True)
        return error_response(f"Failed to run security check: {e}")


@settings_bp.route("/music_directory", methods=["GET"])
def get_music_directory():
    value = ""
    try:
        setting = db.session.get(Setting, "music_directory")
        if setting and setting.value:
            value = setting.value
    except Exception as e:
        current_app.logger.error(f"Failed to read music_directory setting: {e}")
    return success_response({"music_directory": value})


@settings_bp.route("/music_directory", methods=["POST"])
def set_music_directory():
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json()
    path = data.get("music_directory", "").strip()
    try:
        setting = db.session.get(Setting, "music_directory")
        if setting:
            setting.value = path
        else:
            setting = Setting(key="music_directory", value=path)
            db.session.add(setting)
        db.session.commit()
        return success_response({"music_directory": path})
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update music_directory setting: {e}")
        return error_response(f"Failed to update setting: {e}", status_code=500)


@settings_bp.route("/index_profiles", methods=["GET"])
def get_index_profiles():
    """List index profiles, their activation state, and each projection's real size."""
    try:
        from backend.services.index_profiles import load_profiles, retire_unbuilt
        retire_unbuilt()
        profiles = load_profiles()
    except Exception as e:
        current_app.logger.error(f"Failed to load index profiles: {e}")
        return error_response("Failed to load index profiles", status_code=500)

    from backend.services.index_profiles import BASE_PROFILE, CONSUMERS, build_state, profile_for
    out = []
    for p in profiles:
        entry = p.to_dict()
        entry["base"] = p.name == BASE_PROFILE
        # Report what the projection actually holds rather than whether it is
        # configured: a profile can be active and still have nothing indexed.
        try:
            from backend.services.indexing_service import vector_store_stats
            entry["projection"] = vector_store_stats(profile=p.name)
        except Exception as e:
            entry["projection"] = {"error": str(e)[:160]}
        build = build_state(p.name)
        entry["build"] = {k: v for k, v in build.items() if k not in ("generation", "chain")}
        # Who reads this projection right now (chat, mcp); the base serves
        # every consumer whose own profile is off or not built yet.
        entry["read_by"] = [c for c, name in CONSUMERS.items()
                            if (profile_for(c) or BASE_PROFILE) == p.name]
        entry["reader_of"] = [c for c, name in CONSUMERS.items() if name == p.name]
        out.append(entry)
    return success_response({"profiles": out})


@settings_bp.route("/index_profiles", methods=["POST"])
def set_index_profiles():
    """Activate a set of profiles, and optionally update one profile's settings.

    Body: {"active": ["default", "mcp"]} and/or {"profile": {...}}
    """
    if not request.is_json:
        return error_response("Request must be JSON")
    data = request.get_json() or {}

    try:
        from backend.services.index_profiles import (
            IndexProfile, load_profiles, save_profiles, set_active,
        )

        if isinstance(data.get("profile"), dict):
            incoming = IndexProfile.from_dict(data["profile"])
            if not incoming.name:
                return error_response("profile.name is required")
            profiles = load_profiles()
            for i, existing in enumerate(profiles):
                if existing.name == incoming.name:
                    # Activation is owned by the "active" field below, so an edit
                    # cannot silently switch a projection on.
                    incoming.active = existing.active
                    incoming.embed_dim = existing.embed_dim
                    profiles[i] = incoming
                    break
            else:
                profiles.append(incoming)
            save_profiles(profiles)

        refused = {}
        if isinstance(data.get("active"), list):
            from backend.services.index_profile_builds import BuildRefused, start_build, stop_build
            known = {p.name for p in load_profiles()}
            before = {p.name for p in load_profiles() if p.active}
            wanted = {str(n) for n in data["active"]} & known
            # Switching a profile on builds it (its build record exists before
            # the profile reads as on); switching it off stops keeping it.
            for name in sorted(wanted - before):
                try:
                    start_build(name)
                except BuildRefused as e:
                    refused[name] = str(e)
            set_active(sorted(wanted - set(refused)))
            after = {p.name for p in load_profiles() if p.active}
            for name in sorted(before - after):
                stop_build(name)

        from backend.services.index_profiles import load_profiles as reload_profiles
        body = {"profiles": [p.to_dict() for p in reload_profiles()]}
        if refused:
            return error_response(" ".join(refused.values()), status_code=409, data={**body, "refused": refused})
        return success_response(body)
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Failed to update index profiles: {e}", exc_info=True)
        return error_response(f"Failed to update index profiles: {e}", status_code=500)


@settings_bp.route("/index_profiles/<name>/rebuild", methods=["POST"])
def rebuild_index_profile(name):
    """Drop a profile's projection so it can be rebuilt from the Document registry.

    Deletion happens at the projection, never at the registry: the registry is the
    source of truth and dropping a derived table must not remove a document.
    """
    try:
        from backend.services.index_profiles import BASE_PROFILE, get_profile
        profile = get_profile(name)
        if profile is None:
            return error_response(f"Unknown profile '{name}'", status_code=404)
        if name != BASE_PROFILE and profile.active:
            # A profile that is on is rebuilt from the registry at once.
            from backend.services.index_profile_builds import BuildRefused, start_build
            try:
                start_build(name)
            except BuildRefused as e:
                return error_response(str(e), status_code=409)
            return success_response({"profile": name, "dropped": True, "building": True,
                                     "note": "Projection cleared and being rebuilt from the registry."})
        from backend.services.indexing_service import drop_vector_store
        result = drop_vector_store(profile=name)
        if name != BASE_PROFILE:
            from backend.services.index_profiles import update_build
            update_build(name, status="off", generation=None)
        if result.get("error"):
            return error_response(f"Could not drop projection: {result['error']}", status_code=500)
        return success_response({
            "profile": name,
            "dropped": result.get("dropped", False),
            "table": result.get("table"),
            "note": ("Projection cleared. Re-index documents to rebuild it." if name == BASE_PROFILE
                     else "Projection cleared. Switch the profile on to build it again."),
        })
    except Exception as e:
        current_app.logger.error(f"Failed to rebuild profile {name}: {e}", exc_info=True)
        return error_response(f"Failed to rebuild profile: {e}", status_code=500)


@settings_bp.route("/model-library", methods=["GET"])
def get_model_library():
    """Every model the app can install, with its state, size on disk, who shares
    its files, and the free space on each disk (backend/services/model_library.py)."""
    from backend.services import model_library
    try:
        return success_response(model_library.library())
    except Exception as e:
        current_app.logger.error("Model library failed: %s", e, exc_info=True)
        return error_response(f"Could not list the models: {e}", status_code=500)


@settings_bp.route("/model-library/<kind>/<path:model_id>", methods=["GET", "DELETE"])
def model_library_entry(kind, model_id):
    """GET: what Remove would delete (paths, bytes, which models keep a shared
    file) and whether the model is busy. DELETE: delete exactly that; with the
    plan's ``fingerprint`` it is refused when the plan has changed since."""
    from backend.services import model_library
    try:
        if request.method == "DELETE":
            return success_response(model_library.remove(kind, model_id, request.args.get("fingerprint")))
        return success_response(model_library.removal_plan(kind, model_id))
    except model_library.RemovalRefused as e:
        return error_response(str(e), status_code=e.status, error_code=e.code)
    except Exception as e:
        current_app.logger.error("Model library %s %s/%s failed: %s", request.method, kind, model_id, e, exc_info=True)
        return error_response(str(e), status_code=500)
