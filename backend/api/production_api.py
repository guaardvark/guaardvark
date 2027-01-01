"""Production pipeline REST API. Read/write the Production state machine."""
import logging
from pathlib import Path

from flask import Blueprint, request, jsonify, send_file

from backend.models import db, Production, Project
from backend.utils.clock import iso_any, iso_db, iso_local
from backend.services.pipeline_service import dispatch_report
from backend.services.production_service import ProductionService
from backend.services.swarm.script_markup import effective_cast_required

# Repo root for resolving relative lora_path values (stored as "data/training/loras/x.safetensors"
# or as absolute paths). backend/api/production_api.py -> parents[2] is the repo root.
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _lora_on_disk(lora_path: str | None) -> bool:
    """Pre-cast freshness gate: a subject claiming 'trained' must have a real LoRA file on disk.
    Mirrors scripts/verify_training_outputs' >100KB check (catches a missing file or the ~8-byte
    mock-trainer stub). This is what would have blocked Subjects 8 (file missing) and 10 (stale)
    from being cast while falsely marked trained."""
    if not lora_path:
        return False
    p = Path(lora_path) if Path(lora_path).is_absolute() else _REPO_ROOT / lora_path
    try:
        return p.exists() and p.stat().st_size > 100_000
    except OSError:
        return False

bp = Blueprint("production_api", __name__, url_prefix="/api/production")
log = logging.getLogger(__name__)


def _production_cast(prod_id: int) -> list:
    """(Subject, ProductionSubject) for every subject linked to the production."""
    from backend.models import Subject, ProductionSubject
    return (
        db.session.query(Subject, ProductionSubject)
        .join(ProductionSubject, ProductionSubject.subject_id == Subject.id)
        .filter(ProductionSubject.production_id == prod_id)
        .all()
    )


def _cast_required(subject, link) -> bool:
    """Whether this production needs a trained LoRA for ``subject``.

    The production's own script decides, through the pin the screenwriter stored
    on the link; a link with no pin defers to the Subject, then to its kind.
    """
    pinned = getattr(link, "cast_required", None)
    return effective_cast_required(
        pinned if pinned is not None else subject.cast_required, subject.kind
    )


def _comfyui_blocked() -> tuple | None:
    """A 409 when ComfyUI is not installed, else None. Every clip of a film
    renders on it (film_render_plan.film_clip_generator), so a request that
    starts or continues a production is refused before a screenplay, a cast or
    storyboards are spent on a film that cannot render. ``error_code`` lets the
    page offer the install and send the request again."""
    try:
        from backend.services.comfyui_update_service import not_installed, refusal_body
        missing = not_installed()
    except Exception as e:  # noqa: BLE001 - the stage that renders reports what it finds
        log.debug("ComfyUI install state not read: %s", e)
        return None
    return (jsonify(refusal_body(missing)), 409) if missing else None


VALID_CAST_ACTIONS = {"use_existing_lora", "train_from_uploads", "train_from_generated", "as_described"}


def _dispatch_lora_train(subject_id: int) -> str | None:
    """Dispatch LoRA training with unified progress (same path as Cast Studio)."""
    from backend.services.lora_train_dispatch import dispatch_lora_train

    result = dispatch_lora_train(subject_id)
    return result["job_id"]


def _dispatch_storyboard_regen(shot_id: int, prompt_override: str | None) -> str | None:
    """Dispatch a single-shot storyboard regeneration via Celery."""
    from backend.celery_app import celery
    task = celery.send_task("production.regen_storyboard_shot", args=[shot_id, prompt_override])
    return task.id


def _shot_to_dict(shot):
    image_url = None
    if shot.storyboard_image_path:
        image_url = f"/api/production/{shot.production_id}/storyboard/shot/{shot.id}/image"
    return {
        "id": shot.id, "scene_number": shot.scene_number, "shot_number": shot.shot_number,
        "description": shot.description, "approved": shot.approved,
        "approved_by": shot.approved_by,
        "curator_advice": shot.curator_advice,
        "voice_record": shot.voice_record,
        "storyboard_image_path": shot.storyboard_image_path,
        "storyboard_image_url": image_url,
        "video_clip_path": shot.video_clip_path,
        "character_name": shot.character_name,
        "dialogue_text": shot.dialogue_text,
        "regen_count": shot.regen_count,
    }


def _shot_still_families(production) -> dict:
    """Shot id (str) -> the LoRA family its storyboard still renders on."""
    from backend.services.film_render_plan import shot_still_family
    from backend.tasks.production_swarm_tasks import _shot_loras_and_prompt
    return {str(shot.id): shot_still_family(_shot_loras_and_prompt(shot)[0]) for shot in production.shots}


def _image_lora_fields(production, shots: list) -> None:
    """Add to each shot dict the family its still renders on and whether the
    image LoRAs picked for it differ from the ones its storyboard was drawn
    with. Only for a production that has, or has had, image LoRAs."""
    from backend.services import image_lora_choices as choices
    from backend.services.film_render_plan import (
        SHOT_IMAGE_LORAS_KEY, SHOT_STORYBOARD_LORAS_KEY, shot_image_loras,
    )
    settings = production.settings_json or {}
    families = _shot_still_families(production)
    for row in shots:
        row["still_family"] = families.get(str(row["id"]))
        row["still_family_label"] = choices.family_label(row["still_family"])
    if not any(settings.get(k) for k in (choices.IMAGE_LORAS_KEY, SHOT_IMAGE_LORAS_KEY, SHOT_STORYBOARD_LORAS_KEY)):
        return
    drawn = settings.get(SHOT_STORYBOARD_LORAS_KEY) or {}
    for row in shots:
        now = choices.signature(shot_image_loras(settings, row["id"]), row["still_family"])
        was = [list(x) for x in (drawn.get(str(row["id"])) or [])]
        row["image_loras_stale"] = bool(row.get("storyboard_image_path")) and [list(x) for x in now] != was


def _store_lip_sync(settings: dict, asked: dict) -> str | None:
    """Switch talking lip sync on or off in ``settings`` as ``asked`` says.
    Returns why it cannot be switched on, or None."""
    from backend.services.film_talking_shots import LIP_SYNC_CHECK_KEY, LIP_SYNC_KEY, lip_sync_problem
    if LIP_SYNC_CHECK_KEY in asked:
        if asked.get(LIP_SYNC_CHECK_KEY):
            from backend.services import lip_sync_score
            reason = lip_sync_score.unavailable_reason()
            if reason:
                return reason
            settings[LIP_SYNC_CHECK_KEY] = True
        else:
            settings.pop(LIP_SYNC_CHECK_KEY, None)
    if LIP_SYNC_KEY not in asked:
        return None
    if not asked.get(LIP_SYNC_KEY):
        settings.pop(LIP_SYNC_KEY, None)
        return None
    from backend.services.film_render_plan import film_video_model
    problem = lip_sync_problem(settings, film_video_model(settings))
    if problem:
        return problem
    settings[LIP_SYNC_KEY] = True
    return None


@bp.post("/template/check")
def check_template():
    """Read a template file for the New Production dialog; nothing is created.

    Body: the template. Answers ``{"template", "notices"}``: name, frame,
    video_model and script_text to fill the dialog with, a model or frame this
    machine cannot use set back to the default, and a sentence for each such
    change; 400 with ``error`` when the file cannot be used."""
    from backend.services import video_project_registry as registry
    from backend.services.film_render_plan import film_video_model
    from backend.services.production_service import FILM_ASPECT_RATIOS, FILM_DEFAULT_ASPECT
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, resolve_active_video_model
    template, problem = registry.check_template(request.get_json(silent=True), expect=Production.KIND)
    if problem:
        return jsonify({"error": problem}), 400
    notices = []
    if template["frame"] not in FILM_ASPECT_RATIOS:
        if template["frame"]:
            notices.append(f"The template's frame, {template['frame']}, is not one Film Crew makes; "
                           f"{FILM_DEFAULT_ASPECT} will be used.")
        template["frame"] = FILM_DEFAULT_ASPECT
    named = template["video_model"].strip()
    if named:
        _, refusal = resolve_active_video_model("i2v", named, surface="film-crew", comfyui_down_ok=True)
        if refusal:
            def label(model):
                return (VIDEO_MODEL_REGISTRY.get(model) or {}).get("name") or model
            stand_in = film_video_model({})
            template["video_model"] = ""
            if stand_in and named not in VIDEO_MODEL_REGISTRY:
                notices.append(f"The template's video model, {named}, is not one this Guaardvark has. "
                               f"{label(stand_in)} will be used instead.")
            elif stand_in:
                notices.append(f"The template's video model, {label(named)}, is not ready on this machine. "
                               f"{label(stand_in)} will be used instead; install {label(named)} in Manage Video "
                               "Models and load the template again to use it.")
            else:
                notices.append(f"The template's video model, {label(named)}, is not ready on this machine and no "
                               "other video model is installed. Install one in Manage Video Models before the "
                               "production reaches its clips.")
    return jsonify({"template": template, "notices": notices})


@bp.get("/<int:prod_id>/template")
def production_template(prod_id):
    """The production as a template file: its name, frame, video model and
    script, without its cast, shots or anything that names this machine."""
    from backend.services import video_project_registry as registry
    from backend.services.production_service import FILM_DEFAULT_ASPECT
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    settings = p.settings_json or {}
    try:
        template = registry.build_template(Production.KIND, {
            "name": p.name,
            "frame": str(settings.get("aspect_ratio") or FILM_DEFAULT_ASPECT),
            "video_model": str(settings.get("video_model") or ""),
            "script_text": p.script_text or "",
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 409
    response = jsonify(template)
    response.headers["Content-Disposition"] = f'attachment; filename="{registry.template_file_name(p.name)}"'
    return response


@bp.post("")
def create():
    body = request.get_json(silent=True) or {}
    name = body.get("name")
    script_text = body.get("script_text")
    project_id = body.get("project_id")

    if not name or not script_text:
        return jsonify({"error": "name and script_text are required"}), 400

    # M5: validate project_id BEFORE inserting, so a bad ref is a 400 not a 500.
    if project_id is not None and db.session.get(Project, project_id) is None:
        return jsonify({"error": f"project_id {project_id} not found"}), 400

    settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
    video_model = settings.get("video_model")
    if video_model:
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, model_capabilities
        if video_model not in VIDEO_MODEL_REGISTRY or not model_capabilities(video_model):
            return jsonify({"error": f"video_model '{video_model}' is not a video model"}), 400
    aspect_ratio = settings.get("aspect_ratio")
    if aspect_ratio is not None:
        from backend.services.production_service import FILM_ASPECT_RATIOS
        if aspect_ratio not in FILM_ASPECT_RATIOS:
            return jsonify({"error": f"aspect_ratio must be one of {list(FILM_ASPECT_RATIOS)}"}), 400

    from backend.services.film_render_plan import store_image_loras, store_video_choices
    choice_problem = (store_video_choices(settings, settings) or _store_lip_sync(settings, settings)
                      or store_image_loras(settings, {"image_loras": settings.get("image_loras")}, {}))
    if choice_problem:
        return jsonify({"error": choice_problem}), 400

    blocked = _comfyui_blocked()
    if blocked:
        return blocked

    # The clips need a video model this machine can run. One that cannot be
    # named now (none installed, none that fits the card) is refused here, as
    # the start_film_crew tool refuses it, not when the editor reaches the clips.
    from backend.services.video_model_registry import resolve_active_video_model
    _, no_model = resolve_active_video_model(
        "i2v", str(video_model or "").strip() or None, surface="film-crew", comfyui_down_ok=True)
    if no_model:
        kind = getattr(getattr(no_model, "kind", None), "value", None)
        return jsonify({"error": str(no_model), **({"error_kind": kind} if kind else {})}), 409

    svc = ProductionService(db.session)
    p = svc.create(name=name, script_text=script_text, project_id=project_id, settings=settings)

    # C1: advance to screenwriting and dispatch the agent so the pipeline
    # actually starts. A dispatch failure is reported, not fatal: state still
    # moved forward so the next boot's resume_all picks it up.
    dispatch = {}
    if svc.advance_if_predecessor(p.id, expected_predecessor="draft"):
        dispatch = dispatch_report(svc.try_dispatch(p.id, "screenwriter"))
        db.session.refresh(p)

    return jsonify({
        "id": p.id, "name": p.name,
        "status": p.status, "current_stage": p.current_stage,
        "project_id": p.project_id,
        **dispatch,
    }), 201


@bp.get("")
def list_productions():
    productions = Production.query.order_by(Production.created_at.desc()).all()
    return jsonify({
        "productions": [
            {
                "id": p.id, "name": p.name, "status": p.status,
                "current_stage": p.current_stage, "project_id": p.project_id,
                "created_at": iso_db(p.created_at),
                "gpu_wait": _gpu_wait(p),
            }
            for p in productions
        ]
    })


@bp.get("/<int:prod_id>/subjects")
def get_production_subjects(prod_id):
    """Return the Subjects this production cares about — i.e. what the
    Screenwriter agent extracted from the script. The CastingPanel uses this
    to know which Subjects need a cast action.
    """
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404

    out = []
    for s, link in _production_cast(prod_id):
        out.append({
            "id": s.id, "name": s.name, "kind": s.kind,
            "description": s.description,
            # What this production's script said about the subject; the library
            # description above is shared with every production that casts it.
            "script_description": link.script_description,
            "ref_image_paths": s.ref_image_paths or [],
            "lora_path": s.lora_path,
            "training_status": s.training_status,
            # Resolved cast requirement: True = identity-locked, needs a LoRA
            # before casting can be confirmed; False = generated inline.
            "cast_required": _cast_required(s, link),
        })

    return jsonify({"subjects": out})


@bp.get("/<int:prod_id>")
def get_production(prod_id):
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    shots = [_shot_to_dict(s) for s in sorted(p.shots, key=lambda s: (s.scene_number or 0, s.shot_number or 0))]
    # The lip-sync record of each talking shot's last render.
    rendered = (p.settings_json or {}).get("shot_renders") or {}
    for row in shots:
        lip_sync = (rendered.get(str(row["id"])) or {}).get("lip_sync")
        if lip_sync:
            row["lip_sync"] = lip_sync
    if p.current_stage in ("storyboard_gen", "awaiting_approval"):
        _image_lora_fields(p, shots)
    return jsonify({
        "id": p.id, "name": p.name,
        "status": p.status, "current_stage": p.current_stage,
        "project_id": p.project_id,
        "created_at": iso_db(p.created_at),
        "updated_at": iso_db(p.updated_at),
        "script_text": p.script_text,
        "settings_json": p.settings_json,
        "error_blob": p.error_blob,
        "gpu_wait": _gpu_wait(p),
        "can_cancel": ProductionService.can_cancel(p),
        "final_video": _final_video(p),
        "shots": shots,
    })


def _gpu_wait(p):
    """{"stage", "reason", "since"} while the production's stage waits for the GPU, else None."""
    from backend.services.production_service import gpu_wait_of
    note = gpu_wait_of(p)
    if note and note.get("since"):
        # Stored as local wall time.
        note = {**note, "since": iso_any(note["since"])}
    return note


@bp.get("/<int:prod_id>/render-plan")
def render_plan(prod_id):
    """What approving the storyboard will render: clips, video model, steps,
    size and a time estimate when the model records a measured one."""
    from backend.models import ProductionShot
    from backend.services.film_render_plan import film_render_plan
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    shots = (ProductionShot.query.filter_by(production_id=prod_id)
             .order_by(ProductionShot.scene_number, ProductionShot.shot_number).all())
    plan = film_render_plan(p.settings_json, shots)
    if plan.get("unit") == "shot" and plan.get("model"):
        # Clips an earlier render left standing, and shots that render talking.
        from backend.services.film_render_plan import kept_shot_renders, shot_talks
        from backend.services.film_talking_shots import TALKING_MODEL
        from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY
        from backend.tasks.production_swarm_tasks import _shot_inputs
        inputs = _shot_inputs(prod_id, shots, p.settings_json)
        db.session.rollback()  # _shot_inputs stamps the speaker on each row; a read keeps nothing
        kept = kept_shot_renders(p.settings_json, [s.id for s in shots], inputs, plan["model"])
        talking = [i for i in inputs
                   if shot_talks(i, p.settings_json) and (i.scene_number or 1, i.shot_number) not in kept]
        plan["kept"] = len(kept)
        plan["talking"] = len(talking)
        if talking:
            plan["talking_model_name"] = (VIDEO_MODEL_REGISTRY.get(TALKING_MODEL) or {}).get("name") or TALKING_MODEL
        if kept or talking:
            # The measured time is for every shot on the clip model.
            plan["estimate"] = None
    return jsonify(plan)


@bp.post("/<int:prod_id>/revise")
def revise_production(prod_id):
    """Reopen a finished production, or one whose render failed, at the
    storyboard gate. Its clips are kept: approving again renders only the
    shots whose still, prompt, model, LoRAs or lip sync changed since."""
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    stopped = (p.status or "").startswith(("failed", "cancelled"))
    if not (p.current_stage == "complete" or (p.current_stage == "rendering" and stopped)):
        return jsonify({"error": f"production is at stage '{p.current_stage}'; revise a finished one "
                                 "or one whose render failed"}), 409
    p.current_stage = "awaiting_approval"
    p.status = "awaiting_approval"
    p.error_blob = None
    db.session.commit()
    ProductionService(db.session).stamp_stage(prod_id, "awaiting_approval")
    return get_production(prod_id)


@bp.post("/<int:prod_id>/render-settings")
def update_render_settings(prod_id):
    """Change what the clips render with, before the render starts.

    Body (all optional): {video_adapters: [{id, strength?}], video_text_encoder: id,
    lip_sync: bool, lip_sync_check: bool, shot_video_adapters: {<shot id>: [{id, strength?}] | null},
    image_loras: [{id, strength?}], shot_image_loras: {<shot id>: [{id, strength?}] | null}}
    A shot's own list replaces the production's LoRAs on that shot; null removes it.
    Image LoRAs ride on the storyboard stills; a still already drawn is marked
    (image_loras_stale) until it is regenerated.
    """
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    if p.current_stage in ("rendering", "complete"):
        return jsonify({"error": f"production is at stage '{p.current_stage}'; revise it first"}), 409
    body = request.get_json(silent=True) or {}
    from backend.services.film_render_plan import store_video_choices
    db.session.refresh(p, ["settings_json"])
    settings = dict(p.settings_json or {})
    problem = None
    if "video_adapters" in body or "video_text_encoder" in body:
        problem = store_video_choices(settings, body)
    problem = problem or _store_lip_sync(settings, body)
    if not problem and ("image_loras" in body or "shot_image_loras" in body):
        from backend.services.film_render_plan import store_image_loras
        problem = store_image_loras(
            settings, {k: body[k] for k in ("image_loras", "shot_image_loras") if k in body},
            _shot_still_families(p))
    if not problem and "shot_video_adapters" in body:
        from backend.services.film_render_plan import store_shot_adapters
        problem = store_shot_adapters(settings, body["shot_video_adapters"], {str(s.id) for s in p.shots})
    if problem:
        return jsonify({"error": problem}), 400
    p.settings_json = settings
    db.session.commit()
    return get_production(prod_id)


def _final_video(p):
    """The newest finished film of a production, or None before the first one."""
    from backend.services.production_documents import production_outputs
    films = production_outputs(p, "final")
    if not films:
        return None
    doc = films[0]
    return {
        "document_id": doc.id,
        "filename": doc.filename,
        "path": doc.path,
        "url": f"/api/files/document/{doc.id}/download",
        "created_at": iso_local(doc.uploaded_at),
    }


def _poster_url(p):
    """The first storyboard frame in script order, or None when nothing was drawn."""
    shots = sorted(p.shots, key=lambda s: (s.scene_number or 0, s.shot_number or 0))
    first = next((s for s in shots if s.storyboard_image_path), None)
    if first is None:
        return None
    return f"/api/production/{p.id}/storyboard/shot/{first.id}/image"


@bp.get("/films")
def list_films():
    """Every production's finished film, newest first. The Media Library lists
    these beside the Video Gen batches; the films themselves are filed in
    Documents under productions/<id>/final."""
    films = []
    for p in Production.query.all():
        film = _final_video(p)
        if film is None:
            continue
        films.append({
            "production_id": p.id,
            "name": p.name,
            "poster_url": _poster_url(p),
            **film,
        })
    films.sort(key=lambda f: f["created_at"] or "", reverse=True)
    return jsonify({"films": films})


@bp.delete("/<int:prod_id>")
def delete_production(prod_id):
    """Delete a production and cascaded shots / join rows. Subjects are kept."""
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    name = p.name
    # Its picture or clip would otherwise go on rendering for a row that is gone.
    ProductionService(db.session).cancel(prod_id)
    db.session.delete(p)
    db.session.commit()
    log.info("Deleted production %s (%s)", prod_id, name)
    return jsonify({"deleted": prod_id, "name": name})


@bp.post("/<int:prod_id>/cancel")
def cancel_production(prod_id):
    """Stop what the production is doing (ProductionService.cancel). ``cancelled``
    in the reply is the stage it stopped at; Retry goes on from there."""
    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404
    stage = ProductionService(db.session).cancel(prod_id)
    if stage is None:
        if (p.status or "").startswith("cancelled"):
            why = "this production is already cancelled"
        elif (p.status or "").startswith("failed") or p.current_stage == "complete":
            why = "this production has ended"
        else:
            why = "nothing is running: this production waits for you"
        return jsonify({"error": why}), 409
    reply = get_production(prod_id)
    return jsonify({**reply.get_json(), "cancelled": stage})


@bp.post("/<int:prod_id>/retry")
def retry_production(prod_id):
    """Clear a failed or cancelled status and re-dispatch the agent for current_stage.

    User-gated stages (casting, awaiting_approval) only clear the failed flag.
    Non-failed idle stages (e.g. stuck screenwriting) also re-dispatch.
    """
    from backend.services.production_service import STAGE_TO_AGENT

    p = db.session.get(Production, prod_id)
    if p is None:
        return jsonify({"error": "not_found"}), 404

    stage = p.current_stage or "draft"
    status = p.status or ""
    was_failed = status.startswith("failed")

    # Before the failure is cleared: a retry that can only fail again keeps what it says.
    blocked = _comfyui_blocked()
    if blocked:
        return blocked

    # Restore active status for this stage
    p.status = stage
    p.error_blob = None
    db.session.commit()

    agent = STAGE_TO_AGENT.get(stage)
    dispatched = False
    if agent:
        warning = ProductionService(db.session).try_dispatch(p.id, agent)
        if warning:
            return jsonify({
                "id": p.id,
                "status": p.status,
                "current_stage": p.current_stage,
                **dispatch_report(warning),
            }), 200
        dispatched = True

    return jsonify({
        "id": p.id,
        "status": p.status,
        "current_stage": p.current_stage,
        "dispatched": dispatched,
        "agent": agent,
        "was_failed": was_failed,
        "message": (
            f"Re-dispatched {agent}" if dispatched
            else f"Cleared failure; stage '{stage}' is user-gated — continue in the UI"
        ),
    })


@bp.post("/<int:prod_id>/cast/<int:subject_id>")
def cast_subject(prod_id, subject_id):
    body = request.get_json(silent=True) or {}
    action = body.get("action")

    if action not in VALID_CAST_ACTIONS:
        return jsonify({"error": f"action must be one of {sorted(VALID_CAST_ACTIONS)}"}), 400

    prod = db.session.get(Production, prod_id)
    if prod is None:
        return jsonify({"error": "production not found"}), 404

    from backend.models import Subject
    subj = db.session.get(Subject, subject_id)
    if subj is None:
        return jsonify({"error": "subject not found"}), 404

    training_job_id: str | None = None
    needs_dispatch = False

    if action == "use_existing_lora":
        existing_id = body.get("existing_lora_id")
        if existing_id is None:
            return jsonify({"error": "existing_lora_id is required for use_existing_lora"}), 400
        existing = db.session.get(Subject, existing_id)
        if existing is None or not existing.lora_path:
            return jsonify({"error": "existing_lora_id not found or has no trained LoRA"}), 404
        subj.lora_path = existing.lora_path
        subj.training_status = "trained"
        subj.training_error = None

    elif action == "train_from_uploads":
        refs = body.get("ref_image_paths") or []
        if not refs:
            return jsonify({"error": "ref_image_paths is required for train_from_uploads"}), 400
        subj.ref_image_paths = refs
        subj.training_status = "training"
        needs_dispatch = True

    elif action == "train_from_generated":
        subj.training_status = "training"
        needs_dispatch = True

    elif action == "as_described":
        # Drawn from the script's description in each shot, with no LoRA: an
        # unseen voice, a crowd, or a figure whose face may vary between shots.
        # The choice is stored on this production's link, so the Cast Library
        # subject other films share keeps its own setting.
        from backend.models import ProductionSubject
        link = ProductionSubject.query.filter_by(
            production_id=prod_id, subject_id=subj.id
        ).first()
        if link is None:
            return jsonify({"error": "subject is not part of this production"}), 404
        link.cast_required = False

    # Commit the status transition BEFORE dispatching the Celery task. The
    # trainer reads training_status in a separate worker process/connection and
    # skips anything not already committed as 'training' (idempotency guard in
    # lora_trainer_tasks.py). Dispatching pre-commit raced the worker against
    # this web transaction and produced zombie 'training' rows whose job
    # silently skipped on a stale status. Commit first, then dispatch.
    db.session.commit()

    warning = None
    if needs_dispatch:
        try:
            training_job_id = _dispatch_lora_train(subj.id)
        except NotImplementedError:
            log.debug("LoRA train dispatch deferred (lora_trainer not yet wired)")
        except Exception as e:
            # dispatch_lora_train has put the subject back to untrained.
            from backend.celery_dispatch import TaskNotStarted

            log.warning(f"LoRA train dispatch failed for subject {subj.id}: {e}")
            warning = (
                f"LoRA training was not started: {e.why}. Start Redis (./start.sh starts it) and try again."
                if isinstance(e, TaskNotStarted)
                else f"LoRA training was not started: {e}"
            )

    return jsonify({
        "subject_id": subj.id,
        "training_status": subj.training_status,
        "training_job_id": training_job_id,
        **({"dispatched": False, "warning": warning} if warning else {}),
    })


@bp.post("/<int:prod_id>/casting/confirm")
def confirm_casting(prod_id):
    """User-gated transition from casting to cinematography after all subjects have a cast plan."""
    prod = db.session.get(Production, prod_id)
    if prod is None:
        return jsonify({"error": "production not found"}), 404
    if prod.current_stage != "casting":
        return jsonify({"error": f"production is at stage '{prod.current_stage}', not casting"}), 409

    cast = _production_cast(prod_id)
    if not cast:
        return jsonify({"error": "production has no subjects to cast"}), 400

    # Only identity-locked cast members (cast_required) must have a trained
    # LoRA. Props/environments are generated inline from their description and
    # never block casting — that is what kept a "Microphone" prop from being
    # confirmable when the screenwriter over-extracted it.
    incomplete = [
        {"id": s.id, "name": s.name, "training_status": s.training_status}
        for s, link in cast
        if _cast_required(s, link)
        and not (s.lora_path or s.training_status in {"training", "trained"})
    ]
    if incomplete:
        return jsonify({"error": "all production subjects must be cast before continuing", "incomplete_subjects": incomplete}), 400

    # Pre-cast freshness gate: a cast member marked 'trained' must have a real LoRA file on disk.
    # Without this, a stale/missing artifact (Subjects 8 & 10 were exactly this) sails through and
    # the render silently produces an off-model character.
    stale = [
        {"id": s.id, "name": s.name, "lora_path": s.lora_path}
        for s, link in cast
        if _cast_required(s, link)
        and s.training_status == "trained"
        and not _lora_on_disk(s.lora_path)
    ]
    if stale:
        return jsonify({
            "error": "some cast members are marked 'trained' but their LoRA file is missing or "
                     "stale on disk — retrain before casting",
            "stale_subjects": stale,
        }), 400

    blocked = _comfyui_blocked()
    if blocked:
        return blocked

    svc = ProductionService(db.session)
    dispatch = {}
    if svc.advance_if_predecessor(prod_id, expected_predecessor="casting"):
        dispatch = dispatch_report(svc.try_dispatch(prod_id, "cinematographer"))

    db.session.refresh(prod)
    return jsonify({
        "production_id": prod_id,
        "current_stage": prod.current_stage,
        "status": prod.status,
        "subjects_confirmed": len(cast),
        **dispatch,
    })


@bp.post("/<int:prod_id>/storyboard/approve")
def approve_storyboard(prod_id):
    prod = db.session.get(Production, prod_id)
    if prod is None:
        return jsonify({"error": "production not found"}), 404
    if prod.current_stage != "awaiting_approval":
        return jsonify({"error": f"production is at stage '{prod.current_stage}', not awaiting_approval"}), 409

    from backend.models import ProductionShot
    shots = ProductionShot.query.filter_by(production_id=prod_id).all()

    # A frame the curator flagged is approved only when the caller says so
    # explicitly, after the person has seen the list.
    flagged = [s for s in shots if _curator_flagged(s)]
    body = request.get_json(silent=True) or {}
    if flagged and body.get("confirm_flagged") is not True:
        listed = ", ".join(f"{s.scene_number}.{s.shot_number}" for s in flagged)
        return jsonify({
            "error": (
                f"{len(flagged)} shot(s) were flagged by the curator: {listed}. "
                "Approve again with confirm_flagged to render them anyway."
            ),
            "flagged_shots": [
                {
                    "id": s.id, "scene_number": s.scene_number, "shot_number": s.shot_number,
                    "reason": (s.curator_advice or {}).get("reason"),
                }
                for s in flagged
            ],
        }), 409

    # Before the shots are marked approved and the stage moves to rendering.
    blocked = _comfyui_blocked()
    if blocked:
        return blocked

    for s in shots:
        s.approved = True
        s.approved_by = "person"
    db.session.commit()

    svc = ProductionService(db.session)
    dispatch = {}
    if svc.advance_if_predecessor(prod_id, expected_predecessor="awaiting_approval"):
        dispatch = dispatch_report(svc.try_dispatch(prod_id, "editor"))

    db.session.refresh(prod)
    return jsonify({
        "production_id": prod_id,
        "current_stage": prod.current_stage,
        "shots_approved": len(shots),
        "flagged_approved": [s.id for s in flagged],
        **dispatch,
    })


def _curator_flagged(shot) -> bool:
    """True when the curator flagged this frame and no person has approved it."""
    if (shot.curator_advice or {}).get("verdict") != "flag":
        return False
    return not (shot.approved and shot.approved_by == "person")


@bp.post("/<int:prod_id>/storyboard/shot/<int:shot_id>/regenerate")
def regenerate_shot(prod_id, shot_id):
    from backend.models import ProductionShot
    shot = db.session.get(ProductionShot, shot_id)
    if shot is None or shot.production_id != prod_id:
        return jsonify({"error": "shot not found in this production"}), 404

    body = request.get_json(silent=True) or {}
    feedback = body.get("feedback")
    prompt_override = body.get("prompt_override")

    shot.regen_count = (shot.regen_count or 0) + 1
    shot.approved = False
    shot.approved_by = None
    # The advice was about the frame being replaced.
    shot.curator_advice = None
    db.session.commit()

    regen_job_id: str | None = None
    warning: str | None = None
    from backend.celery_app import celery
    from backend.celery_dispatch import TaskNotStarted
    try:
        if feedback:
            task = celery.send_task("production.regen_shot_plan", args=[shot_id, feedback])
            regen_job_id = task.id
        else:
            regen_job_id = _dispatch_storyboard_regen(shot_id, prompt_override)
    except NotImplementedError:
        log.debug("Regen dispatch deferred (Celery task not yet wired)")
    except Exception as e:
        log.warning(f"Regen dispatch failed for shot {shot_id}: {e}")
        warning = (
            f"The shot was not regenerated: {e.why}. Start Redis (./start.sh starts it) and try again."
            if isinstance(e, TaskNotStarted)
            else f"The shot was not regenerated: {str(e) or type(e).__name__}."
        )

    return jsonify({
        "shot_id": shot_id,
        "regen_count": shot.regen_count,
        "regen_job_id": regen_job_id,
        **({"dispatched": False, "warning": warning} if warning else {}),
    })


@bp.get("/<int:prod_id>/storyboard/shot/<int:shot_id>/image")
def storyboard_shot_image(prod_id, shot_id):
    from backend.models import ProductionShot
    from backend.services.document_path_resolver import servable_file

    shot = db.session.get(ProductionShot, shot_id)
    if shot is None or shot.production_id != prod_id:
        return jsonify({"error": "shot not found in this production"}), 404
    if not shot.storyboard_image_path:
        return jsonify({"error": "shot has no storyboard image"}), 404

    image_path = servable_file(shot.storyboard_image_path)
    if image_path is None:
        return jsonify({"error": "storyboard image file not found"}), 404
    return send_file(image_path)
