"""Long shots: one continuous camera move built from first/last-frame clips.

POST  /api/long-shot                      {brief, duration_s, title?, style?, start_image?, end_image?, settings?, run_through?, shots?}
                                          settings.size is "full", "draft" or "quick"; settings.aspect_ratio one of the offered shapes
                                          -> plans it; with run_through the keyframes and the render follow on their own;
                                          with shots the brief is a whole video, planned as separate shots joined by cuts
                                          (409 with missing_model and install when the planner is not installed)
GET   /api/long-shot                      recent long shots, the length limits with a render estimate per length and speed,
                                          whether the Lightning LoRAs are installed, the zoom range, the range of each
                                          join setting, the image models and Cast Library members keyframes can render with
GET   /api/long-shot/<id>                 the project, with file URLs, its render estimate and the running stage's heartbeat
PATCH /api/long-shot/<id>/plan            edit title (also before a plan), brief, motion (motion_from_notes: true goes back to the notes), camera, look, keyframes[] (cut: whether the video cuts to it), segments[] (motion, seed, frames, direction, ease,
                                          turn: {start_s, length_s} or null for a quick camera turn),
                                          move, follow_subject, settings.{speed_profile, keyframe_model, keyframe_chain ("auto" | "draw" | "edit"), picture_editor,
                                          subject_ids, nest_zoom, nest_anchor,
                                          shift_step, prompt_schedule, size, and the join settings:
                                          pin_strength, pin_strength_low, pin_soften, pin_grain, detail_sigma, and
                                          window: {length?, overlap?, fuse?, schedule?, freenoise?} or null}
                                          (seam_report is no longer a setting: every render measures detail and
                                          motion at its joins; a client that still sends it is ignored)
                                          segments[].sing: true | false, on a take with a song: the clip sings its stretch
PUT   /api/long-shot/<id>/song            {song?: library id | path, offset_s?: seconds, lyrics?: text} put a song under a clip-by-clip take
                                          or replace it (offset_s 0 unless given); offset_s alone moves the song it has.
                                          No clip is cut again and none sings until switched on. 409 while a stage runs
DELETE /api/long-shot/<id>/song           take the song away: every clip is an ordinary clip again
POST  /api/long-shot/<id>/history         {action: undo, redo, restore or delete, version?: id}
POST  /api/long-shot/<id>/queue           queue a render of the take as it stands; the take is not locked and
                                          finished renders arrive as its newest render, earlier ones as versions
POST  /api/long-shot/<id>/queue/<qid>/stop   stop one queued render
DELETE /api/long-shot/<id>/queue/<qid>    take one off the list (stopped first if it waits or runs)
POST  /api/long-shot/<id>/keyframes/<i>/restyle  picture i redrawn in the take's style (its look and image LoRAs)
                                          by the image editor; it waits in plan.proposals (kind "restyle") and
                                          replaces the picture when POST /between/<proposal id> accepts it
POST  /api/long-shot/<id>/wand            {} the wand writes every stretch note in one pass from the person's
                                          words and the whole row of keyframe pictures, and saves them as one edit
                                          (one undo step); answers with the take. 409 while a stage runs, 400 when
                                          a keyframe has no picture. Takes up to a minute or two.
POST  /api/long-shot/<id>/segments/<i>/wand  {instruction?, note?} the same pass, answering stretch i's note only;
                                          note is the person's unsaved draft for it. Suggests only, nothing is saved
POST  /api/long-shot/<id>/fork            {mode: range, start, end} or {mode: continue, brief, duration_s}
                                          {mode: song_preview, index, start_s} independent four-second singing draft
POST  /api/long-shot/<id>/stop            stop the running stage and release the take
DELETE /api/long-shot/<id>                delete the take and its folder
POST  /api/long-shot/<id>/keyframes/reorder   {order: [i]} current indices in their new order
POST  /api/long-shot/<id>/keyframes/insert    {at, frame?, image?, carry?} a new keyframe in slot at; carry: it is the last
                                          frame of the clip before it (a take made clip by clip)
DELETE /api/long-shot/<id>/keyframes/<i>  remove a keyframe and its picture file
POST  /api/long-shot/<id>/replan          ask the choreographer again
POST  /api/long-shot/<id>/keyframes       {only?: [i]} make keyframes (GPU)
POST  /api/long-shot/<id>/segments        {only?: [i], join?: true} render segments (GPU), then join
POST  /api/long-shot/<id>/library-clips   {clip?: row id} the ready clips as library files, or that one: {clips: [{id, filename}]}
GET   /api/long-shot/<id>/library-clips   ?ids=1,2 which of those library files are clips of the take: {clips: [{id, clip, current}]}
POST  /api/long-shot/<id>/join            {blend_frames?} join the rendered segments (CPU)
POST  /api/long-shot/<id>/finish          stitch the clips of a clip-by-clip take that are ready, in order up to the first
                                          that is not; 202 with the take. Its finish is {status, clips, of, seconds, at,
                                          error?} and, while it runs, phase and beat_age_s (seconds since the worker's
                                          last beat; absent until a worker has it). On a take with a song, finish.mouth
                                          is what the mouth pass did: ran, kept, reason, clips[] ({clip, choice
                                          "sing" | "leave", by, reason}), report and sheets[] (paths for /file/).
                                          There is no setting for it. A finish asked for while the take's clips
                                          are being made is a stitch without the mouth pass
GET   /api/long-shot/<id>/file/<path>     a keyframe, segment or the joined video

Every stage is started on its own, so the plan and the keyframes can be read
and changed before any clip is rendered. See backend/services/long_shot.py.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from flask import Blueprint, jsonify, request, send_file

from backend.services import long_shot

logger = logging.getLogger(__name__)

bp = Blueprint("long_shot_api", __name__, url_prefix="/api/long-shot")

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _resolve_image(ref: Any, mcp: bool = False) -> Tuple[Optional[str], Optional[str]]:
    """(path, error) for a picture given as a library document id, a filename
    or a path; ``mcp`` applies the rules for files an MCP client names."""
    from backend.utils.media_inputs import accepted_forms, document_file, resolve_media_ref
    text = str(ref or "").strip()
    if not text:
        return None, None
    found = resolve_media_ref(
        text, mcp=mcp, label="image", document_path=document_file, within_install=True,
        accepted=accepted_forms(mcp=mcp, documents=True, within_install=True),
    )
    if not found.path:
        return None, found.error or "image not found"
    if Path(found.path).suffix.lower() not in IMAGE_EXT:
        return None, f"not an image: {Path(found.path).name}"
    return found.path, None


def _resolve_audio(ref: Any) -> Tuple[Optional[str], Optional[str]]:
    """(path, error) for a song given as a library document id, a filename or a path."""
    from backend.utils.media_inputs import accepted_forms, document_file, resolve_media_ref
    text = str(ref or "").strip()
    if not text:
        return None, None
    found = resolve_media_ref(
        text, mcp=False, label="song", document_path=document_file, within_install=True,
        accepted=accepted_forms(mcp=False, documents=True, within_install=True),
    )
    if not found.path:
        return None, found.error or "song not found"
    if Path(found.path).suffix.lower() not in long_shot.SONG_AUDIO_EXT:
        return None, f"not an audio file: {Path(found.path).name}"
    return found.path, None


def _resolve_video(ref: Any) -> Tuple[Optional[str], Optional[str]]:
    """(path, error) for a video given as a library document id, a filename or a path."""
    from backend.utils.media_inputs import accepted_forms, document_file, resolve_media_ref
    text = str(ref or "").strip()
    if not text:
        return None, None
    found = resolve_media_ref(
        text, mcp=False, label="video", document_path=document_file, within_install=True,
        accepted=accepted_forms(mcp=False, documents=True, within_install=True),
    )
    if not found.path:
        return None, found.error or "video not found"
    if Path(found.path).suffix.lower() not in long_shot.OWN_VIDEO_EXT:
        return None, f"not a video file: {Path(found.path).name}"
    return found.path, None


def _url(pid: str, path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(long_shot.project_dir(pid).resolve())
    except ValueError:
        return None
    return f"/api/long-shot/{pid}/file/{rel.as_posix()}"


def _row_final_url(row: Dict[str, Any]) -> Optional[str]:
    """Where a listed take's joined video is served, as its own page gives it;
    final_path is a path on this machine, which a client elsewhere cannot open."""
    try:
        return _url(row.get("id") or "", row.get("final_path"))
    except long_shot.LongShotError:
        return None


def _view(p: Dict[str, Any]) -> Dict[str, Any]:
    pid = p["id"]
    view = dict(p)
    view["can_undo"] = bool(view.pop("undo", []))
    view["can_redo"] = bool(view.pop("redo", []))
    view["versions"] = [
        {"id": v["id"], "number": v.get("number"), "created_at": v["created_at"], "url": _url(pid, state["final_path"]),
         "current": state["final_path"] == p.get("final_path"), "seed": state["settings"].get("seed"),
         "size": long_shot._canvas_names(state["settings"])[1], "duration_s": state["duration_s"],
         "seconds": (state.get("render") or {}).get("seconds"), "queued": v.get("queued")}
        for v in reversed(p.get("versions", [])) for state in [v["state"]]
    ]
    view["final_url"] = _url(pid, p.get("final_path"))
    if long_shot.is_song(p):
        # A take with a song under it: the song's whole length, the song's time at the take's first frame
        # (offset_s), the edges of the stretches under the clips in song time (cuts), and whether its vocal is split.
        # span: the shortest and longest stretch one singing clip covers, [min_s, max_s].
        view["song"] = {**long_shot.song_view(p), "url": _url(pid, p["song"].get("path")),
                        "span": list(long_shot.span_limits(p))}
    else:
        view.pop("song", None)
    view["queue"] = long_shot.queue_view(p)
    view.pop("queue_number", None)
    view["start_image_url"] = _url(pid, p.get("start_image"))
    view["end_image_url"] = _url(pid, p.get("end_image"))
    view["raw_url"] = _url(pid, p.get("raw_path"))
    view["final_stale"] = bool(p.get("final_path") and p.get("final_stale"))
    layout = p.get("layout") or {}
    view["estimate"] = long_shot.render_estimate(p.get("settings") or {}, int(layout.get("total_frames") or 0)) \
        if layout.get("total_frames") else None
    # The take's shape and size among the offered ones; None for a size set by hand.
    view["aspect_ratio"], view["size"] = long_shot._canvas_names(p.get("settings") or {})
    beat = long_shot.heartbeat(p)
    view["heartbeat"] = {"phase": beat.get("phase"), "age_s": round(max(0.0, time.time() - float(beat.get("at") or 0)), 1)} \
        if beat else None
    plan = p.get("plan")
    clips = long_shot.is_clips(p)
    # "clips": one stored clip per picture. "smooth": the whole take in one pass (or an older segment method).
    view["method"] = "clips" if clips else "smooth"
    if plan:
        plan = dict(plan)
        plan["notes"] = long_shot.plan_notes(plan)
        if clips:
            # Each clip is told its own note; "motion" is those notes in order, for a client that shows one text.
            plan["motion"] = long_shot._notes_motion(p["plan"])
            for key in ("motion_whole", "motion_stretches"):
                plan.pop(key, None)
        else:
            plan["motion"] = long_shot._take_motion(p["plan"])
            # True when the take's text was written as a whole; else it is made from the stretch notes.
            plan["motion_whole"] = long_shot.motion_whole(p["plan"])
            # What a single-pass render gives the video model, word for word.
            plan["take_prompt"] = long_shot.take_prompt(p["plan"])
        plan["keyframes"] = [
            {**k, "url": _url(pid, k.get("path")), "can_nest": long_shot._nest_neighbour(p["plan"], i) is not None,
             # What an edited keyframe sends the editor, whole, so it can be read before it renders.
             "edit_instruction": long_shot.keyframe_instruction(plan, k)
             if k.get("source") == "edit" and k.get("change") else None,
             # Whether the file there now shows the opening picture's character: true, false, or null when
             # it was not read or no face in it could be judged (long_shot.held_face).
             "face_held": long_shot.held_face(k)}
            for i, k in enumerate(plan["keyframes"])
        ]
        line = long_shot.clip_line(p) if clips else None
        if clips:
            # state: ready, out_of_date, not_made, making, failed, waiting_picture or waiting_clip (clip_state).
            # versions: earlier clips kept for this row, newest first.
            # On a take with a song: sing, whether the clip sings; voice, [start_s, end_s] of the song under it.
            plan["segments"] = [
                {**{k: v for k, v in s.items() if k not in ("made_from", "span_s")}, "url": _url(pid, s.get("path")),
                 **({"sing": line[i]["sing"], "voice": line[i]["voice"]} if line and long_shot.is_song(p) else {}),
                 # start_s, length_s: where the clip falls in the take. own: a video the person brought in
                 # ({name}); it is never rendered.
                 **({"start_s": line[i]["start_s"],
                     "length_s": round((line[i]["frames"] - (0 if line[i]["free"] else 1)) / long_shot._take_fps(p), 3)}
                    if line else {}),
                 **({"own": {"name": s["own"].get("name")}} if s.get("own") else {}),
                 # length_set: the person set this ordinary clip shorter than the model's own clip.
                 **({"length_set": True} if long_shot._row_length(s) and not (line and line[i]["sing"]) else {}),
                 # travels: a singing clip that ends by going to the next picture, so no cut follows it.
                 **({"travels": True} if line and line[i]["travel"] else {}),
                 "state": long_shot.clip_state(p, i, line),
                 "face_held": long_shot.held_face(s),
                 # face_second (on the row): the clip there is the second try, made because the first changed the face.
                 # True when this clip's two pictures show different places (long_shot.SHARE_MIN_INLIERS).
                 "shares_little": long_shot.shares_little(s),
                 # moves: how the clip there now moves, speed and zoom as [opening, closing, whole] (clip_motion).
                 # join: the measured join with the clip before, as both are now: {ratio, flagged, pace: {ratio,
                 # flagged}} (long_shot.join_mark). Both null until read, which follows each clip made.
                 # heading, bridge_point (on the row): the directions the person placed (long_take_bridge_points).
                 # heading_read, heading_kept, bridge_kept: what the clip as made did against them; a change of
                 # pace a bridge point asks for comes as join.pace.planned and is not flagged.
                 "moves": long_shot.motion_mark(s),
                 # made: the seed and length_s of the clip there now. next: what making it would do, when it is not
                 # ready: the seed, length_s, and by: render, version or cut (long_shot.next_make).
                 "made": long_shot.made_view(p, s), "next": long_shot.next_make(p, i, line),
                 **long_shot.direction_view(p, i, line),
                 "versions": [{"id": v["id"], "url": _url(pid, v.get("path")), "seed": v.get("seed"),
                               "made_at": v.get("made_at"), "render_s": v.get("render_s"),
                               "face_held": long_shot.held_face(v),
                               "length_s": long_shot.version_length_s(p, v),
                               "lip_sync_r": (v.get("lip_sync") or {}).get("r")}
                              for v in s.get("versions") or []]}
                for i, s in enumerate(plan["segments"])]
        else:
            plan["segments"] = [{**s, "url": _url(pid, s.get("path"))} for s in plan["segments"]]
        if clips:
            # Pictures waiting to be used or discarded. kind "between": painted between two others, after_index
            # is the picture it follows. kind "restyle": picture after_index redrawn in the take's style.
            order = {k.get("id"): i for i, k in enumerate(p["plan"]["keyframes"])}
            plan["proposals"] = [{"id": x["id"], "url": _url(pid, x.get("path")), "direction": x.get("direction"),
                                  "kind": x.get("kind") or "between",
                                  "after_index": order.get(x.get("replaces") if x.get("kind") == "restyle" else x.get("after"))}
                                 for x in plan.get("proposals") or []]
        view["plan"] = plan
    if clips:
        counts = long_shot.clip_counts(p) if plan else {"total": 0, "ready": 0, "to_make": 0, "out_of_date": 0, "failed": 0}
        view["clips"] = counts
        # The estimate for one clip, and for the clips still to make (null when the model records no timing).
        one = long_shot.clip_estimate(p.get("settings") or {}, int(layout.get("frames_per_segment") or 0)) \
            if layout.get("frames_per_segment") else None
        view["clip_estimate"] = one
        waiting = counts["to_make"] + counts["out_of_date"] + counts["failed"]
        view["to_make_estimate_s"] = long_shot.to_make_estimate_s(p, one, waiting)
        # What an ordinary clip's length can be set to, in seconds: {min_s, max_s, step_s}.
        view["clip_length"] = long_shot.clip_length_view(p) if plan else None
        # The headings a clip can take and the bridge points a join can, in the order they are offered.
        view["directions"] = {"headings": long_shot.bridge_points.offered_headings(), "bridges": long_shot.bridge_points.offered_bridges()}
        view["estimate"] = None
        # The last stitch (long_shot.finish_view); its video is final_url.
        view["finish"] = long_shot.finish_view(p)
        view["disk_bytes"] = long_shot.disk_use(p)
    settings = p.get("settings") or {}
    # How this take's keyframes are made now: "edit" or "draw" (keyframe_chain "auto" resolved for its move).
    view["keyframe_chain_effective"] = long_shot.effective_chain(p) if plan else None
    # Why faces are not compared with the opening picture's, or were not when last tried (null when they are).
    view["face_check_problem"] = long_shot.face_check_problem(settings) or p.get("face_unread")
    view["lightning_installed"] = _lightning_installed(settings.get("segment_model"))
    # Set when nested keyframes are painted by another model than the one chosen.
    nests = any(k.get("source") == "nest" for k in (p.get("plan") or {}).get("keyframes") or [])
    # Which of the take's image LoRAs also reach pictures the image editor makes (made from the one before,
    # painted between two, redrawn in the take's style): the ones for the editor's own model.
    view["editor_image_loras"] = long_shot.painter_lora_ids(settings)
    view["nest_model"] = long_shot.NEST_MODEL if nests and settings.get("keyframe_model") != long_shot.NEST_MODEL else None
    return view


def _lightning_installed(model: Optional[str] = None) -> bool:
    """Whether the Lightning profile's LoRAs are on disk; without them a take
    asked for at Lightning speed renders at standard steps."""
    from backend.services.video_model_registry import speed_profile_for
    prof = speed_profile_for(model or long_shot.SEGMENT_MODEL, long_shot.default_settings()["speed_profile"])
    return bool(prof and prof.get("lora_installed", True))


def _edit_keyframes(pid: str, dry_run: bool = False, **change):
    try:
        if dry_run:
            # Which ready clips the edit would send back, to ask about; nothing is changed.
            return jsonify(long_shot.edit_keyframes(pid, dry_run=True, **change))
        return jsonify(_view(long_shot.edit_keyframes(pid, **change)))
    except long_shot.LongShotError as e:
        text = str(e)
        return _error(e, 409 if "running" in text else 404 if text == "unknown long shot" else 400)


def _error(e: Exception, status: int = 400):
    return jsonify({"error": str(e)}), status


def _dispatch(pid: str, stage: str, task: str, *args):
    try:
        task_id = long_shot.start_stage(pid, stage, task, *args)
    except long_shot.LongShotNeedsModel as e:
        # Nothing was claimed or queued: the page offers the install and sends the press again.
        return jsonify({"error": str(e), "missing_model": e.model, "install": e.install}), 409
    except long_shot.LongShotNeedsComfyUI as e:
        # Nothing was claimed or queued: the page offers to install ComfyUI and sends the press again.
        return jsonify({"error": str(e), "error_code": e.missing.get("code"),
                        "installable": bool(e.missing.get("installable"))}), 409
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)
    return jsonify({"task_id": task_id, **_view(long_shot.load(pid))}), 202


def _is_clips(pid: str) -> bool:
    return long_shot.is_clips(long_shot.load(pid))


def _only(body: Dict[str, Any]):
    only = body.get("only")
    if only is None:
        return None
    if not isinstance(only, list):
        raise long_shot.LongShotError("only must be a list of indices")
    return [int(i) for i in only]


def _checked_template(raw):
    """(template fit for this machine, notices, None), or (None, [], a 400
    saying what is wrong with the file)."""
    from backend.services import video_project_registry as registry
    from backend.services.long_take_timeline import template_for_this_machine, template_settings_problem
    template, problem = registry.check_template(raw, expect=registry.LONG_TAKE_KIND)
    problem = problem or template_settings_problem(template["settings"])
    if problem:
        return None, [], (jsonify({"error": problem}), 400)
    template, notices = template_for_this_machine(template)
    return template, notices, None


@bp.post("/template/check")
def check_template():
    """Read a template file before a take is made from it.

    Body: the template. Answers ``{"template", "notices", "pictures"}``: the
    template with models this machine lacks replaced, and a sentence for each
    replacement; 400 with ``error`` when the file cannot be used."""
    template, notices, refusal = _checked_template(request.get_json(silent=True))
    if refusal:
        return refusal
    return jsonify({"template": template, "notices": notices, "pictures": len(template["plan"]["keyframes"])})


@bp.get("/<pid>/template")
def take_template(pid):
    """The take as a template file: its brief, look, settings, picture lines
    and clip notes, without pictures, clips or anything that names this machine."""
    from backend.services import video_project_registry as registry
    from backend.services.long_take_timeline import template_of
    try:
        fields = template_of(long_shot.load(pid))
        template = registry.build_template(registry.LONG_TAKE_KIND, fields)
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)
    except ValueError as e:
        return _error(e, 409)
    response = jsonify(template)
    response.headers["Content-Disposition"] = f'attachment; filename="{registry.template_file_name(fields["name"])}"'
    return response


def _create_from_template(body: Dict[str, Any]):
    from backend.services.long_take_timeline import from_template
    template, notices, refusal = _checked_template(body["template"])
    if refusal:
        return refusal
    try:
        p = from_template(template, title=body.get("title") if isinstance(body.get("title"), str) else None)
    except (long_shot.LongShotError, ValueError, TypeError) as e:
        return jsonify({"error": f"This Long Take template cannot be used: {e}"}), 400
    if p.get("plan"):
        return jsonify({**_view(p), "template_notices": notices}), 201
    return _dispatch(p["id"], "plan", "long_shot.plan", p["id"])


@bp.post("")
def create():
    body = request.get_json(silent=True) or {}
    # template: a loaded template file; the take is made from it and nothing else in the request but ``title``.
    if body.get("template") is not None:
        return _create_from_template(body)
    start, err = _resolve_image(body.get("start_image"))
    if err:
        return jsonify({"error": err}), 400
    end, err = _resolve_image(body.get("end_image"))
    if err:
        return jsonify({"error": f"end image: {err}"}), 400
    # pictures: the take's pictures in order (library ids, filenames or paths); with them no brief is needed.
    pictures = []
    for n, ref in enumerate(body.get("pictures") if isinstance(body.get("pictures"), list) else []):
        path, err = _resolve_image(ref)
        if err or not path:
            return jsonify({"error": f"picture {n + 1}: {err or 'not found'}"}), 400
        pictures.append(path)
    # media, in place of pictures: the take's row in order, each {"image": ref} or {"video": ref}. A video
    # comes in as a clip of its own with its last frame as the picture after it.
    media = []
    for n, entry in enumerate(body.get("media") if isinstance(body.get("media"), list) else []):
        entry = entry if isinstance(entry, dict) else {}
        if entry.get("video"):
            path, err = _resolve_video(entry["video"])
            kind = "video"
        else:
            path, err = _resolve_image(entry.get("image"))
            kind = "picture"
        if err or not path:
            return jsonify({"error": f"file {n + 1}: {err or 'not found'}"}), 400
        media.append({kind: path})
    # song: an audio file (library id, filename or path) the one picture sings, clip by clip.
    song, err = _resolve_audio(body.get("song"))
    if err:
        return jsonify({"error": f"song: {err}"}), 400
    shots = bool(body.get("shots"))
    if shots:
        # The video is written by the Director's own model; ask for it before a take is made.
        from backend.services.director_service import model_need
        need = model_need()
        if need:
            return jsonify({"error": need["message"], "missing_model": need["model"], "install": need["install"]}), 409
    if body.get("run_through"):
        # One request through to the finished take: its clips render on ComfyUI, so ask before a take is made.
        try:
            from backend.services.comfyui_update_service import not_installed
            missing = not_installed()
        except Exception:  # noqa: BLE001 - the stage that renders reports what it finds
            missing = None
        if missing:
            return jsonify({"error": missing["message"], "error_code": missing["code"],
                            "installable": bool(missing["installable"])}), 409
    try:
        duration = float(body.get("duration_s") or 30)
        p = long_shot.create(
            body.get("brief") or "", duration, style=body.get("style"),
            start_image=start, end_image=end, settings=body.get("settings") if isinstance(body.get("settings"), dict) else None,
            title=body.get("title") if isinstance(body.get("title"), str) else None,
            pictures=pictures or None, song=song, media=media or None,
            # A library song brings the lyrics stored with it, as it does when put under a take.
            lyrics=_record_lyrics(body.get("song")) if song else None, lyrics_from="record",
            shots=shots,
        )
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e)
    if p.get("plan"):
        return jsonify(_view(p)), 201  # made from its pictures: nothing to plan
    task = "long_shot.make" if body.get("run_through") else "long_shot.plan"
    return _dispatch(p["id"], "plan", task, p["id"])


@bp.get("")
def list_all():
    # lengths: every length a take can have, with the render estimate at each speed.
    # max_s and planner_max_s: the longest take planned from a brief. take_max_s: the longest a take can
    # grow by adding pictures (null: no limit).
    limits = {"min_s": long_shot.MIN_DURATION_S, "max_s": long_shot.max_duration_s(),
              "planner_max_s": long_shot.max_duration_s(), "take_max_s": None,
              "segment_s": long_shot.segment_layout(long_shot.MIN_DURATION_S)["segment_s"],
              "lengths": long_shot.duration_choices(),
              # A song makes one clip per song_clip_s seconds (more when there are more pictures).
              "song_clip_s": long_shot.SONG_CLIP_S}
    lo, hi = long_shot.NEST_ZOOM_RANGE
    try:
        choices = long_shot.keyframe_choices()
    except Exception as e:  # noqa: BLE001 — the takes still list; the page keeps the default model
        logger.warning("long shot: keyframe choices unavailable: %s", e)
        choices = {"models": [], "cast": []}
    takes = [{**row, "final_url": _row_final_url(row)} for row in long_shot.list_projects()]
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, is_plan_installed
    singer_models = [
        {"id": mid, "name": entry.get("name") or mid, "installed": is_plan_installed(mid)}
        for mid, entry in VIDEO_MODEL_REGISTRY.items() if entry.get("type") == "wan_s2v"
    ]
    return jsonify({"long_shots": takes, "limits": limits,
                    "lightning_installed": _lightning_installed(),
                    "singer_models": singer_models,
                    "nest": {"default_zoom": long_shot.DEFAULT_NEST_ZOOM, "min_zoom": lo, "max_zoom": hi,
                             "moves": sorted(m for m, b in long_shot.KEYFRAME_BUILDERS.items() if b.startswith("nest"))},
                    # default_steps: the travel per keyframe each pan and crane move uses unless one is typed.
                    "shift": {"default_steps": long_shot.DEFAULT_SHIFT_STEPS, "min_step": long_shot.SHIFT_STEP_RANGE[0],
                              "max_step": long_shot.SHIFT_STEP_RANGE[1],
                              "moves": sorted(m for m, b in long_shot.KEYFRAME_BUILDERS.items() if b in long_shot.SHIFT_BUILDERS)},
                    # A stretch's quick turn when none is given: {start_s, length_s} into the stretch.
                    "turn_default": long_shot.TURN_DEFAULT,
                    # Moves whose keyframes can be edited from the one before (keyframe_chain),
                    # and whether the editor they need is installed.
                    "edit": {"moves": sorted(m for m in long_shot.MOVES if not long_shot.KEYFRAME_BUILDERS.get(m)),
                             "installed": long_shot._edit_installed(),
                             # What can make a picture from the one before (settings.picture_editor):
                             # [{id, label, installed, lora_family: {id, label}}], the first being the one a
                             # take uses unless set. Its LoRA family also paints between two pictures and redraws.
                             "editors": long_shot.picture_editors()},
                    # Every camera move a take's plan can be set to (PATCH /plan {move}).
                    "moves": list(long_shot.MOVES),
                    # Aspect ratios a take is offered at, with the video sizes of each ("full", "draft", "quick").
                    "canvases": long_shot.canvases(),
                    # The settings that work on a take's joins: {setting: {min, max, off, whole}}.
                    "joins": long_shot.join_setting_ranges(),
                    # The picture model a new take draws with: the stock one, or an installed one
                    # standing in for it. keyframe_model_wanted names the stock one when it is not
                    # installed ({id, label}), so the page can say which model it uses instead.
                    "default_keyframe_model": long_shot.default_keyframe_model(choices),
                    "keyframe_model_wanted": long_shot.keyframe_model_wanted(choices),
                    "segment_model": long_shot.SEGMENT_MODEL,
                    "keyframe_models": choices["models"], "cast": choices["cast"]})


@bp.get("/<pid>")
def get_one(pid):
    try:
        return jsonify(_view(long_shot.current(pid)))
    except long_shot.LongShotError as e:
        return _error(e, 404)


@bp.delete("/<pid>")
def delete(pid):
    try:
        long_shot.delete(pid)
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)
    return jsonify({"deleted": pid})


@bp.post("/<pid>/queue")
def queue(pid):
    """Queue a render of the take as it stands; the take stays editable.
    A clip-by-clip take has no queue: its clips are made, and it can grow meanwhile."""
    try:
        if _is_clips(pid):
            return _dispatch(pid, "segments", "long_shot.clips", pid, None, None)
        return jsonify(_view(long_shot.queue_render(pid))), 202
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)


@bp.post("/<pid>/queue/<cid>/stop")
def stop_queued(pid, cid):
    try:
        return jsonify(_view(long_shot.stop_queued(pid, cid)))
    except long_shot.LongShotError as e:
        return _error(e, 404)


@bp.delete("/<pid>/queue/<cid>")
def remove_queued(pid, cid):
    try:
        return jsonify(_view(long_shot.remove_queued(pid, cid)))
    except long_shot.LongShotError as e:
        return _error(e, 404)


@bp.post("/<pid>/wand")
def wand_all(pid):
    """Every stretch note written from the person's words and the keyframe pictures, saved as one edit."""
    try:
        return jsonify(_view(long_shot.write_notes(pid)))
    except long_shot.LongShotError as e:
        text = str(e)
        return _error(e, 404 if text == "unknown long shot" else 409 if "running" in text else 400)


@bp.post("/<pid>/segments/<int:index>/wand")
def wand(pid, index):
    """The wand's suggested note for one stretch, from the whole-take pass; nothing is saved."""
    body = request.get_json(silent=True) or {}
    note = body.get("note")
    try:
        return jsonify(long_shot.suggest_note(pid, index, body.get("instruction"),
                                              note=note if isinstance(note, str) else None))
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)


@bp.post("/<pid>/fork")
def fork(pid):
    from backend.services.long_take_timeline import fork as make_draft
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "A draft request is required"}), 400
    try:
        return jsonify(_view(make_draft(pid, body))), 201
    except long_shot.LongShotError as e:
        return _error(e)


@bp.post("/<pid>/history")
def history(pid):
    from backend.services.long_take_history import change
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "A history action is required"}), 400
    try:
        return jsonify(_view(change(pid, body.get("action"), body.get("version"))))
    except long_shot.LongShotError as e:
        return _error(e, 409 if "running" in str(e) else 400)


@bp.post("/<pid>/stop")
def stop(pid):
    try:
        return jsonify(_view(long_shot.stop(pid)))
    except long_shot.LongShotError as e:
        return _error(e, 404)


@bp.patch("/<pid>/plan")
def patch_plan(pid):
    body = request.get_json(silent=True) or {}
    rows = []
    for row in body.get("keyframes") or []:
        row = dict(row)
        if row.get("image"):
            path, err = _resolve_image(row.pop("image"))
            if err:
                return jsonify({"error": f"keyframe {row.get('index')}: {err}"}), 400
            row["path"] = path
        else:
            row.pop("path", None)  # file paths only arrive resolved
        rows.append(row)
    body["keyframes"] = rows
    try:
        if body.pop("dry_run", False):
            # What the change would send back, as counts to ask about; nothing is saved.
            return jsonify(long_shot.update_plan(pid, body, dry_run=True))
        return jsonify(_view(long_shot.update_plan(pid, body)))
    except long_shot.LongShotError as e:
        return _error(e, 409 if "running" in str(e) else 400)


def lyrics_from_metadata(file_metadata: Any) -> Optional[str]:
    """The lyrics a library record's metadata carries (a dict, or its JSON text), else None."""
    meta = file_metadata
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            return None
    text = meta.get("lyrics") if isinstance(meta, dict) else None
    return (text.strip() or None) if isinstance(text, str) else None


def _record_lyrics(ref: Any) -> Optional[str]:
    """The lyrics stored with a song that is a library document; None for a
    song given by path or name, or a record without any. Stored lyrics a take
    would refuse (no sung words, over the limit) are left out, so they cannot
    stop the song itself from going under the take."""
    from backend.utils.media_inputs import document_id_from_ref
    doc_id = document_id_from_ref(ref)
    if doc_id is None:
        return None
    try:
        from backend.models import Document, db
        doc = db.session.get(Document, doc_id)
        text = lyrics_from_metadata(doc.file_metadata) if doc else None
        from backend.services.music_video_lyrics import MAX_LYRICS_CHARS, lyric_words
        return text if text and len(text) <= MAX_LYRICS_CHARS and lyric_words(text) else None
    except Exception as e:
        logger.warning("long shot: lyrics of document %s unavailable: %s", doc_id, e)
        return None


@bp.put("/<pid>/song")
def put_song(pid):
    body = request.get_json(silent=True) or {}
    lyrics, lyrics_from = body.get("lyrics"), "pasted"
    if lyrics is not None and not isinstance(lyrics, str):
        return jsonify({"error": "lyrics is text"}), 400
    song = None
    if body.get("song") not in (None, ""):
        song, err = _resolve_audio(body.get("song"))
        if err or not song:
            return jsonify({"error": f"song: {err or 'not found'}"}), 400
        if lyrics is None:
            lyrics = _record_lyrics(body.get("song"))
            lyrics_from = "record"
    offset = body.get("offset_s")
    sing = body.get("sing")
    try:
        if offset is not None:
            offset = float(offset)
        return jsonify(_view(long_shot.set_song(pid, song, offset, sing=sing, lyrics=lyrics,
                                                lyrics_from=lyrics_from)))
    except (TypeError, ValueError):
        return jsonify({"error": "offset_s is a number of seconds"}), 400
    except long_shot.LongShotError as e:
        text = str(e)
        return _error(e, 409 if "running" in text else 404 if text == "unknown long shot" else 400)


@bp.delete("/<pid>/song")
def delete_song(pid):
    try:
        return jsonify(_view(long_shot.remove_song(pid)))
    except long_shot.LongShotError as e:
        text = str(e)
        return _error(e, 409 if "running" in text else 404 if text == "unknown long shot" else 400)


@bp.post("/<pid>/keyframes/reorder")
def reorder_keyframes(pid):
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("order"), list):
        return jsonify({"error": "order must be a list of keyframe indices"}), 400
    return _edit_keyframes(pid, bool(body.get("dry_run")), order=body["order"])


@bp.post("/<pid>/keyframes/insert")
def insert_keyframe(pid):
    body = request.get_json(silent=True) or {}
    row = {"frame": body.get("frame")}
    if body.get("at") is not None:
        row["at"] = body["at"]
    if body.get("image"):
        path, err = _resolve_image(body["image"])
        if err:
            return jsonify({"error": err}), 400
        row["path"] = path
    if body.get("carry"):
        # The new clip goes on from the last frame of the clip before it.
        row["carry"] = True
    if body.get("video"):
        # A finished video brought in as the new row's clip; then_last_frame adds its last frame as the next picture.
        path, err = _resolve_video(body["video"])
        if err or not path:
            return jsonify({"error": err or "video not found"}), 400
        row["video"] = path
        row["then_last_frame"] = bool(body.get("then_last_frame"))
    return _edit_keyframes(pid, bool(body.get("dry_run")), insert=row)


@bp.delete("/<pid>/keyframes/<int:index>")
def delete_keyframe(pid, index):
    return _edit_keyframes(pid, request.args.get("dry_run") in ("1", "true"), delete=index)


@bp.post("/<pid>/replan")
def replan(pid):
    try:
        long_shot.load(pid)
    except long_shot.LongShotError as e:
        return _error(e, 404)
    return _dispatch(pid, "plan", "long_shot.plan", pid)


@bp.post("/<pid>/keyframes")
def keyframes(pid):
    body = request.get_json(silent=True) or {}
    try:
        only = _only(body)
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e)
    return _dispatch(pid, "keyframes", "long_shot.keyframes", pid, only)


@bp.post("/<pid>/segments")
def segments(pid):
    body = request.get_json(silent=True) or {}
    try:
        only = _only(body)
        if _is_clips(pid):
            return _dispatch(pid, "segments", "long_shot.clips", pid, only, None)
    except (long_shot.LongShotError, ValueError) as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)
    return _dispatch(pid, "segments", "long_shot.segments", pid, only, bool(body.get("join", True)))


@bp.post("/<pid>/clips")
def clips(pid):
    """Make the clips that are not ready; ``only`` names some, ``redo`` remakes one as a new variation, and
    ``one`` is a single clip either way: made when it is not ready, made again as a variation when it is."""
    body = request.get_json(silent=True) or {}
    try:
        only = _only(body)
        redo = int(body["redo"]) if body.get("redo") is not None else None
        if not _is_clips(pid):
            raise long_shot.LongShotError("this take is not made clip by clip")
        if body.get("one") is not None:
            only, redo = long_shot.one_clip(pid, int(body["one"]))
    except (long_shot.LongShotError, ValueError, TypeError) as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)
    return _dispatch(pid, "segments", "long_shot.clips", pid, only, redo)


@bp.post("/<pid>/finish")
def finish(pid):
    """Stitch the clips that are ready, in order up to the first that is not."""
    try:
        return jsonify(_view(long_shot.start_finish(pid))), 202
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)


@bp.post("/<pid>/between")
def between(pid):
    """Paint a picture between picture ``index`` and the next; it waits as a proposal."""
    body = request.get_json(silent=True) or {}
    direction = str(body.get("direction") or "right")
    try:
        index = int(body.get("index"))
        if direction not in long_shot.BETWEEN_DIRECTIONS:
            raise long_shot.LongShotError(f"direction is one of {', '.join(long_shot.BETWEEN_DIRECTIONS)}")
    except (TypeError, ValueError, long_shot.LongShotError) as e:
        return _error(e)
    return _dispatch(pid, "keyframes", "long_shot.between", pid, index, direction)


@bp.post("/<pid>/keyframes/<int:index>/restyle")
def restyle(pid, index):
    """Redraw picture ``index`` in the take's style (its look and image LoRAs); it waits as a proposal."""
    try:
        if not _is_clips(pid):
            raise long_shot.LongShotError("this take is not made clip by clip")
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)
    return _dispatch(pid, "keyframes", "long_shot.restyle", pid, index)


@bp.post("/<pid>/between/<prop_id>")
def settle_between(pid, prop_id):
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(_view(long_shot.settle_between(pid, prop_id, bool(body.get("accept")))))
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409 if "running" in str(e) else 400)


@bp.post("/<pid>/library-clips")
def library_clips(pid):
    """The take's ready clips as library files, so they can be cut with other footage; ``clip``, a clip row's id, asks for one."""
    clip = (request.get_json(silent=True) or {}).get("clip")
    try:
        return jsonify({"clips": long_shot.library_clips(pid, clip=str(clip) if clip else None)})
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)


@bp.get("/<pid>/library-clips")
def clips_among(pid):
    """Which of the library files ``ids`` (1,2,3) are clips of this take: {"clips": [{id, clip, current}]}."""
    ids = [int(x) for x in (request.args.get("ids") or "").split(",") if x.strip().isdigit()]
    try:
        return jsonify({"clips": long_shot.clips_among(pid, ids[:500])})
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 400)


@bp.post("/<pid>/editor")
def open_in_editor(pid):
    """A Video Editor project holding the take's ready clips; it becomes the editor's current project."""
    try:
        return jsonify(long_shot.editor_project(pid)), 201
    except ImportError:
        return jsonify({"error": "The Video Editor is not installed."}), 503
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409)


@bp.post("/<pid>/clips/<int:index>/pick")
def pick_clip(pid, index):
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(_view(long_shot.pick_clip(pid, index, str(body.get("version") or ""))))
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409 if "running" in str(e) else 400)


@bp.delete("/<pid>/clips/<int:index>/versions/<vid>")
def delete_clip_version(pid, index, vid):
    try:
        return jsonify(_view(long_shot.delete_clip_version(pid, index, vid)))
    except long_shot.LongShotError as e:
        return _error(e, 404 if str(e) == "unknown long shot" else 409 if "running" in str(e) else 400)


@bp.post("/<pid>/join")
def join(pid):
    body = request.get_json(silent=True) or {}
    blend = body.get("blend_frames")
    try:
        blend = int(blend) if blend not in (None, "") else None
    except ValueError as e:
        return _error(e)
    return _dispatch(pid, "join", "long_shot.join", pid, blend)


@bp.get("/<pid>/file/<path:rel>")
def file(pid, rel):
    try:
        base = long_shot.project_dir(pid).resolve()
    except long_shot.LongShotError as e:
        return _error(e, 404)
    target = (base / rel).resolve()
    if base not in target.parents or not target.is_file() or target.name == "project.json":
        return jsonify({"error": "not found"}), 404
    return send_file(str(target))
