# backend/api/infographic_api.py
# REST endpoints for the infographic generator.
#
#   POST /api/infographic/generate
#       body: {title, scene, footer?, hashtags?, callouts?, style?, aspect?,
#              raw_prompt?, seed?, model?}
#       returns: {filename, image_url, prompt, model, model_name, width, height,
#                 seed, duration_s, document_id}
#       Synchronous when the GPU is free: blocks until the PNG is saved under
#       uploads/Images/Infographics. When another job (a video render,
#       training, an image batch) holds the GPU, the render goes on the image
#       batch queue instead and the reply is 202 {queued: true, batch_id,
#       total_images, model, holder, status_url}; the batch starts when that
#       job finishes. queue_if_busy: false keeps the old behaviour (wait up to
#       10 minutes in the request, then 503).
#
#   POST /api/infographic/batch
#       body: the /generate fields plus quantity (1 or more), seed? and
#             ui_config? (the page's form, kept for Adjust & Retry)
#       returns: {batch_id, total_images, model} at once. The batch runs on
#       the image batch queue; follow it with /api/batch-image/queue and
#       /api/batch-image/status/<batch_id>.
#
#   POST /api/infographic/preview
#       body: the /generate fields
#       returns: {prompt, model, model_name, width, height}: the prompt as the
#       model would receive it and the size it would render at. Renders nothing.
#
#   GET  /api/infographic/view?filename=...
#       Serves a saved infographic.
#
#   GET  /api/infographic/status
#       Whether a default model is installed, which one renders, and the
#       offered models with their install state, the size each renders every
#       aspect at (canvas) and, where measured, the label count a model starts
#       dropping labels at (crowded_at).
#
#   GET  /api/infographic/models
#       The offered models. They install through the Image Models downloader
#       (POST /api/batch-image/models/download {model_path: <id>}).

from __future__ import annotations

import logging

from flask import Blueprint, jsonify, request, send_file

logger = logging.getLogger(__name__)

infographic_bp = Blueprint("infographic_api", __name__, url_prefix="/api/infographic")


@infographic_bp.route("/status", methods=["GET"])
def status():
    from backend.services.infographic_generator import get_infographic_generator

    gen = get_infographic_generator()
    models = gen.models()
    default = next((m["id"] for m in models if m["default"] and m["installed"]), None)
    return jsonify({
        "ready": default is not None,
        "default_model": default,
        "models": models,
    })


@infographic_bp.route("/models", methods=["GET"])
def list_models():
    from backend.services.infographic_generator import get_infographic_generator

    return jsonify({"success": True, "models": get_infographic_generator().models()})


def _spec_from_body(body: dict):
    """(InfographicSpec, None) from a request body, or (None, error text)."""
    from backend.services.infographic_generator import (
        ASPECT_DIMS,
        STYLE_PRESETS,
        InfographicSpec,
    )

    # Hashtags arrive as a list or as a single comma/space-separated string;
    # normalize both shapes so the frontend can be lazy.
    raw_tags = body.get("hashtags") or []
    if isinstance(raw_tags, str):
        raw_tags = [t.strip() for t in raw_tags.replace(",", " ").split() if t.strip()]

    raw_callouts = body.get("callouts") or []
    if isinstance(raw_callouts, str):
        raw_callouts = [c.strip() for c in raw_callouts.splitlines() if c.strip()]

    style = str(body.get("style") or "editorial")
    aspect = str(body.get("aspect") or "16:9")
    if style not in STYLE_PRESETS:
        return None, f"Unknown style '{style}'; use one of: {', '.join(STYLE_PRESETS)}."
    if aspect not in ASPECT_DIMS:
        return None, f"Unknown aspect '{aspect}'; use one of: {', '.join(ASPECT_DIMS)}."

    spec = InfographicSpec(
        title=str(body.get("title", "")).strip(),
        scene=str(body.get("scene", "")).strip(),
        footer=str(body.get("footer", "")).strip(),
        hashtags=[str(t).lstrip("#") for t in raw_tags],
        callouts=[str(c) for c in raw_callouts],
        style=style,
        aspect=aspect,
        raw_prompt=str(body.get("raw_prompt", "")),
    )
    if not (spec.scene or spec.raw_prompt):
        return None, "Either 'scene' or 'raw_prompt' is required."
    return spec, None


def _seed_from_body(body: dict):
    """The typed seed as an int, or None when blank or not a whole number."""
    seed = body.get("seed")
    if seed is None or str(seed).strip() == "":
        return None
    try:
        return int(str(seed).strip())
    except (TypeError, ValueError):
        return None


@infographic_bp.route("/generate", methods=["POST"])
def generate():
    from backend.services.infographic_generator import (
        InfographicModelMissing,
        get_infographic_generator,
    )
    from backend.services.job_operation_gate import GpuBusyError

    body = request.get_json(silent=True) or {}
    spec, error = _spec_from_body(body)
    if error:
        return jsonify({"success": False, "error": error}), 400

    seed = _seed_from_body(body)
    model = str(body.get("model") or "").strip() or None

    gen = get_infographic_generator()
    if body.get("queue_if_busy", True) is not False:
        # A job holding the GPU can run for hours; an HTTP request should not.
        from backend.services.gpu_resource_policy import gpu_holder_now
        holder = gpu_holder_now()
        if holder:
            try:
                queued = gen.queue_batch([spec], model=model, quantity=1, seed=seed)
            except ValueError as e:
                return jsonify({"success": False, "error": str(e)}), 400
            except InfographicModelMissing as e:
                return jsonify({"success": False, "error": str(e)}), 409
            except Exception as e:
                logger.exception("Infographic was not queued")
                return jsonify({"success": False, "error": str(e)}), 500
            return jsonify({
                "success": True, "queued": True, "holder": holder,
                "status_url": f"/api/batch-image/status/{queued['batch_id']}",
                "message": f"The GPU is busy ({holder}); the infographic is queued and starts when it is free.",
                **queued,
            }), 202
    try:
        result = gen.generate(spec, seed=seed, model=model)
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except InfographicModelMissing as e:
        return jsonify({"success": False, "error": str(e)}), 409
    except GpuBusyError as e:  # still busy after the wait, or the render cannot fit this card
        return jsonify({"success": False, "error": str(e)}), 503
    except Exception as e:
        logger.exception("Infographic generation failed")
        return jsonify({"success": False, "error": str(e)}), 500

    return jsonify({"success": True, **result})


@infographic_bp.route("/batch", methods=["POST"])
def queue_batch():
    from backend.services.infographic_generator import (
        InfographicModelMissing,
        get_infographic_generator,
    )

    body = request.get_json(silent=True) or {}
    spec, error = _spec_from_body(body)
    if error:
        return jsonify({"success": False, "error": error}), 400
    try:
        quantity = int(body.get("quantity") or 1)
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "Quantity must be a whole number."}), 400
    ui_config = body.get("ui_config") if isinstance(body.get("ui_config"), dict) else None
    model = str(body.get("model") or "").strip() or None

    try:
        queued = get_infographic_generator().queue_batch(
            [spec], model=model, quantity=quantity, seed=_seed_from_body(body), ui_config=ui_config,
        )
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except InfographicModelMissing as e:
        return jsonify({"success": False, "error": str(e)}), 409
    except Exception as e:
        logger.exception("Infographic batch was not queued")
        return jsonify({"success": False, "error": str(e)}), 500

    return jsonify({"success": True, **queued}), 201


@infographic_bp.route("/preview", methods=["POST"])
def preview():
    from backend.services.infographic_generator import get_infographic_generator

    body = request.get_json(silent=True) or {}
    spec, error = _spec_from_body(body)
    if error:
        return jsonify({"success": False, "error": error}), 400
    model = str(body.get("model") or "").strip() or None
    return jsonify({"success": True, **get_infographic_generator().preview(spec, model)})


@infographic_bp.route("/view", methods=["GET"])
def view():
    from backend.services.infographic_generator import InfographicGenerator

    filename = request.args.get("filename", "").strip()
    if not filename:
        return jsonify({"error": "filename required"}), 400
    path = InfographicGenerator.image_path(filename)
    if path is None:
        return jsonify({"error": "image not available"}), 404
    return send_file(path, mimetype="image/png")
