"""Chat / MCP tools for a long take: one unbroken camera move, up to a minute.

generate_long_take starts what POST /api/long-shot starts (backend/services/long_shot.py):
a local chat model plans the shot, a still is made at each keyframe, and the video
model renders the whole take in one pass with those stills pinned. long_take_step
reads a take and starts its next stage. Every take is on the Long Take page, where
/video-editor?take=<id> opens it.

By default the tool stops at the plan, so the person can read it and change it
before the GPU is spent; review=false runs the keyframes and the render as well.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.utils.backend_http import is_mcp_caller, is_mcp_transport, run_tool_in_backend, ui_url

logger = logging.getLogger(__name__)

SPEEDS = {"lightning": "lightx2v-4", "standard": "standard"}
ACTIONS = ("status", "keyframes", "render", "replan", "stop")


def _flag(value) -> Optional[bool]:
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def _link(tool: BaseTool, path: str) -> str:
    """A full link for an MCP client, the app's own path in chat."""
    return ui_url(path) if is_mcp_caller(tool) else path


def _span(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{minutes} min" if minutes < 90 else f"{minutes // 60} h {minutes % 60} min"


def _where(estimate: Dict[str, Any]) -> str:
    """What the figure was timed on: this machine's own clips, or the card the recorded timings come from."""
    return "on this machine" if estimate.get("here") else f"on a {estimate['card_vram_gb']} GB card"


def _estimate_line(estimate: Optional[Dict[str, Any]]) -> str:
    if not estimate:
        return ""
    line = f"The render takes about {_span(estimate['seconds'])} on a {estimate['card_vram_gb']} GB card"
    if estimate["measured"]:
        return line + " (this length was rendered at this speed)."
    if estimate["speed_profile"] != estimate["basis"]["speed_profile"]:
        return line + " (no take has been rendered at Standard; the figure is scaled from single clips)."
    return line + " (scaled from rendered takes)."


CLIP_WORDS = {"ready": "ready", "not_made": "not made", "out_of_date": "needs remaking", "making": "being made",
              "failed": "failed", "waiting_picture": "waiting for its picture"}


def _describe_mouth(tool: BaseTool, pid: str, mouth: Dict[str, Any]) -> List[str]:
    """What the mouth pass of the last finish did: whether its painted video
    was kept, each clip's answer, and where its report and first sheet are."""
    reason = mouth.get("reason") or "no reason was recorded"
    if mouth.get("kept"):
        lines = ["Mouth pass: kept."]
    else:
        lines = [f"Mouth pass: {'not kept' if mouth.get('ran') else 'not run'}: {reason}"]
    for row in mouth.get("clips") or []:
        why = f" ({row['reason']})" if row.get("reason") else ""
        lines.append(f"  Clip {row.get('clip')}: {row.get('choice')}{why}")
    files = f"/api/long-shot/{pid}/file/"
    if mouth.get("report"):
        lines.append(f"  Mouth report: {_link(tool, files + mouth['report'])}")
    if mouth.get("sheets"):
        lines.append(f"  Mouth frames: {_link(tool, files + mouth['sheets'][0])}")
    return lines


def _describe_clips(tool: BaseTool, p: Dict[str, Any]) -> str:
    """A clip-by-clip take as text: its pictures, each clip and its note, what to do next."""
    from backend.services import long_shot

    pid, layout, plan = p["id"], p.get("layout") or {}, p.get("plan") or {}
    counts = long_shot.clip_counts(p) if plan else {"total": int(layout.get("keyframes") or 0), "ready": 0}
    status = {"keyframes_ready": "ready for its clips", "done": "finished", "new": "waiting to be planned"}.get(
        p.get("status"), p.get("status"))
    stage = {"segments": "making clips", "keyframes": "drawing pictures", "plan": "planning"}.get(p.get("stage"), p.get("stage"))
    lines = [f"Long take {pid}: {p.get('title') or p.get('brief', '')[:80]}",
             f"Status: {status}" + (f" ({stage})" if p.get("status") == "running" else "")
             + f" · {layout.get('keyframes')} pictures · {float(p.get('duration_s') or 0):g} seconds · "
             f"{counts['ready']} of {counts['total']} clips ready · "
             f"{p['settings'].get('width')}x{p['settings'].get('height')}"]
    if p.get("status") == "running":
        beat = long_shot.heartbeat(p)
        lines.append(f"Working: {beat.get('phase')}" if beat else "Waiting for a worker.")
    if p.get("error"):
        lines.append(f"Error: {p['error']}")
    if plan:
        if plan.get("look"):
            lines.append(f"Look: {plan['look']}")
        lines.append("Clips, one per picture (each lands on the next picture; the last runs on from its own):")
        for i, seg in enumerate(plan["segments"]):
            carried = " (goes straight on from the clip before)" if plan["keyframes"][i].get("source") == "carry" else ""
            lines.append(f"  {i + 1} [{CLIP_WORDS[long_shot.clip_state(p, i)]}]{carried} {seg.get('motion') or ''}".rstrip())
        # A picture carried on from the clip before it is taken from that clip, not drawn.
        to_draw = [k for k in plan["keyframes"]
                   if k.get("source") != "carry" and (k.get("status") != "done" or not k.get("path"))]
        if to_draw:
            lines.append(f"{len(to_draw)} picture(s) are described but not drawn yet; they are drawn before their clips.")
        waiting = counts["total"] - counts["ready"]
        if p.get("status") != "running" and waiting:
            one = long_shot.clip_estimate(p["settings"], int(layout.get("frames_per_segment") or 0))
            each = f" About {_span(one['seconds'])} for each clip {_where(one)}." if one else ""
            lines.append(f"Next: long_take_step(take_id=\"{pid}\", action=\"render\") makes the {waiting} clips "
                         f"still needed and keeps the ones that are ready.{each}")
    if p.get("final_path"):
        rel = long_shot.Path(p["final_path"]).resolve().relative_to(long_shot.project_dir(pid).resolve())
        done = p.get("finish") or {}
        part = f" (the first {done.get('clips')} of {done.get('of')} clips)" if done.get("clips") != done.get("of") else ""
        stale = " (stitched before the take last changed)" if p.get("final_stale") else ""
        lines.append(f"Video{part}{stale}: {_link(tool, f'/api/long-shot/{pid}/file/{rel.as_posix()}')}")
        if done.get("unsmoothed"):
            lines.append(f"It was joined without smoothing, so movement may look choppy. {done['unsmoothed']}")
    if (p.get("finish") or {}).get("mouth"):
        lines.extend(_describe_mouth(tool, pid, p["finish"]["mouth"]))
    lines.append("A take grows by adding pictures on its page; each adds one clip.")
    lines.append(f"Open it: {_link(tool, f'/video-editor?take={pid}')}")
    return "\n".join(lines)


def describe(tool: BaseTool, p: Dict[str, Any]) -> str:
    """A take as text: where it stands, its plan, and its video when there is one."""
    from backend.services import long_shot

    if long_shot.is_clips(p):
        return _describe_clips(tool, p)
    pid, layout, plan = p["id"], p.get("layout") or {}, p.get("plan") or {}
    lines = [f"Long take {p['id']}: {p.get('title') or p.get('brief', '')[:80]}",
             f"Status: {p.get('status')}" + (f" ({p.get('stage')} stage)" if p.get("status") == "running" else "")
             + f" · {layout.get('total_s')} s · {layout.get('keyframes')} keyframes · "
             f"{p['settings'].get('width')}x{p['settings'].get('height')}"]
    if p.get("status") == "running":
        beat = long_shot.heartbeat(p)
        lines.append(f"Working: {beat.get('phase')}" if beat else "Waiting for a worker.")
    if p.get("error"):
        lines.append(f"Error: {p['error']}")
    if plan:
        lines.append(f"Camera move: {plan.get('move', '').replace('_', ' ')}. {plan.get('camera', '')}")
        lines.append(f"Motion: {long_shot._take_motion(plan)}")
        if plan.get("look"):
            lines.append(f"Look: {plan['look']}")
        lines += [f"Note: {note}" for note in long_shot.plan_notes(plan)]
        if plan.get("move") == "follow":
            lines.append("Follow sources: " + " → ".join(k["source"] for k in plan["keyframes"]))
            if plan.get("subject"):
                lines.append(f"Character: {plan['subject']}")
        for seg in plan.get("segments", []):
            if any(field in seg for field in ("frames", "direction", "ease")):
                frames = seg.get("frames", layout["frames_per_segment"] - 1)
                lines.append(f"Stretch {seg['index'] + 1}: {frames / layout['fps']:g} s, "
                             f"{seg.get('direction', plan.get('move'))}, easing {seg.get('ease', 'linear')}")
        lines.append("Keyframes:")
        lines += [f"  {k.get('t', 0):g} s [{k.get('status')}] {k.get('frame', '')}" for k in plan.get("keyframes") or []]
        waiting = [k for k in plan["keyframes"] if k.get("status") != "done" or not k.get("path")]
        if p.get("status") != "running":
            if waiting:
                lines.append(f"Next: long_take_step(take_id=\"{p['id']}\", action=\"keyframes\") makes "
                             f"the {len(waiting)} keyframe picture(s) still needed.")
            elif not p.get("final_path") or p.get("final_stale"):
                estimate = long_shot.render_estimate(p["settings"], int(layout.get("total_frames") or 0))
                lines.append(f"Next: long_take_step(take_id=\"{p['id']}\", action=\"render\") renders the take. "
                             + _estimate_line(estimate))
    if p.get("versions"):
        lines.append(f"Saved render versions: {len(p['versions'])}")
    if p.get("final_path"):
        rel = long_shot.Path(p["final_path"]).resolve().relative_to(long_shot.project_dir(p["id"]).resolve())
        stale = " (rendered before the plan last changed)" if p.get("final_stale") else ""
        lines.append(f"Video{stale}: {_link(tool, f'/api/long-shot/{pid}/file/{rel.as_posix()}')}")
        for row in ((p.get("seams") or {}).get("extended") or {}).get("rows", []):
            if row.get("flags"):
                lines.append(f"Review frame {row['frame']}: {', '.join(row['flags'])}")
        jumps = [j for j in (p.get("seams") or {}).get("hardest_jumps") or [] if j.get("flagged")]
        if jumps:
            lines.append("Hardest jumps, at frame: " + ", ".join(f"{j['frame']} ({j['ratio']}x)" for j in jumps))
    lines.append(f"Open it: {_link(tool, f'/video-editor?take={pid}')}")
    return "\n".join(lines)


class LongTakeTool(BaseTool):
    """Plan a long take from a brief. Runs as a background job."""

    name = "generate_long_take"
    title = "Long Take"
    read_only = False
    destructive = False
    description = (
        "Make a long take: one continuous shot of 5 to 60 seconds from a brief (a slow push-in, "
        "pull-back, pan or crane), built as a row of pictures 5 seconds apart. Each picture opens one "
        "5-second clip that lands on the next picture, and the clips are stored and stitched; a take "
        "grows past 60 seconds by adding pictures on its page. Use when the user asks for a long "
        "continuous shot, a one-take opening, or a slow "
        "push or pan longer than a single clip. Pass the user's own words as the brief: what the shot "
        "shows from its first frame to its last. A local chat model plans the camera move and the "
        "pictures; by default the tool stops there (review) so the user can read the plan, because "
        "the clips hold the GPU for several minutes each (the status says how long). "
        "Then long_take_step makes the pictures and the clips. Pass review=false only when the "
        "user said to just make it: the pictures and the clips then follow on their own. ends_on "
        "and opens_on take a picture from the user's library; a push-in is built backward from the "
        "picture it ends on. Returns the take id at once; follow it with long_take_step(action="
        "\"status\"). For a clip of a few seconds use generate_video; for a film from a script use "
        "start_film_crew."
    )
    chat_summary = (
        "Plan one continuous camera move of 5-60 s from a brief (push-in, pull-back, pan, crane). "
        "Stops at the plan for the user to check unless review=false; long_take_step continues it."
    )
    parameters = {
        "brief": ToolParameter(
            name="brief", type="string", required=True,
            description="What the shot shows from its first frame to its last, in the user's words.",
        ),
        "seconds": ToolParameter(
            name="seconds", type="int", required=False, default=30,
            description="Length in seconds, 5 to 60 in steps of 5 (default 30): one picture and one clip for every 5.",
        ),
        "look": ToolParameter(
            name="look", type="string", required=False,
            description="Optional: light, palette, art style.",
        ),
        "opens_on": ToolParameter(
            name="opens_on", type="string", required=False,
            description="A picture the take opens on: a library document id or filename.",
        ),
        "ends_on": ToolParameter(
            name="ends_on", type="string", required=False,
            description="A picture the take ends on: a library document id or filename.",
        ),
        "speed": ToolParameter(
            name="speed", type="string", required=False, default="lightning", enum=list(SPEEDS),
            description="lightning (default, 4 steps) or standard (25 steps, about five times longer).",
        ),
        "size": ToolParameter(
            name="size", type="string", required=False, enum=["full", "draft", "quick"],
            description=("For a 16:9 take: full (default, 1280x736), draft (832x480, about three times faster) or "
                         "quick (640x352, about six times faster). A small size shows the move soon, and the take "
                         "can be rendered again at full size from the same keyframes. 9:16 and 1:1 takes are "
                         "offered at draft size only; leave size out for them."),
        ),
        "shape": ToolParameter(
            name="shape", type="string", required=False, default="16:9", enum=["16:9", "9:16", "1:1"],
            description="The frame's aspect ratio: 16:9 (default), 9:16 for phones, or 1:1.",
        ),
        "loras": ToolParameter(
            name="loras", type="string", required=False,
            description=("Optional video LoRAs for the take: ids or names from Manage Video Models, "
                         "comma-separated, each optionally followed by :strength. A LoRA must be installed "
                         "and made for the take's video model; one that is not is refused."),
        ),
        "image_loras": ToolParameter(
            name="image_loras", type="string", required=False,
            description=("Optional image LoRAs for the keyframe pictures (a style, for instance): ids or "
                         "names from Manage Image Models, comma-separated, each optionally followed by "
                         ":strength. Refused when one is not installed or not made for the keyframe model."),
        ),
        "text_encoder": ToolParameter(
            name="text_encoder", type="string", required=False,
            description=("Optional text encoder the person added in Manage Video Models (id or name), used "
                         "in place of the video model's own. Refused when it is not for that model."),
        ),
        "review": ToolParameter(
            name="review", type="bool", required=False,
            description=("true (default): plan and stop, for the user to check. false: make the keyframes "
                         "and render straight away, only when the user said to just make it."),
        ),
    }

    def execute(self, brief: str = "", seconds=30, look: Optional[str] = None, opens_on: Optional[str] = None,
                ends_on: Optional[str] = None, speed: Optional[str] = "lightning", size: Optional[str] = None,
                shape: Optional[str] = "16:9", review=None, loras: Optional[str] = None,
                text_encoder: Optional[str] = None, image_loras: Optional[str] = None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            # The take, the planner model and the render queue belong to the backend process.
            arguments = {"brief": brief, "seconds": seconds, "look": look, "opens_on": opens_on,
                         "ends_on": ends_on, "speed": speed, "size": size, "shape": shape, "review": review,
                         "loras": loras, "text_encoder": text_encoder, "image_loras": image_loras}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        try:
            return self._start(brief, seconds, look, opens_on, ends_on, speed, size, shape,
                               _flag(review) is not False, loras, text_encoder, image_loras)
        except Exception as e:  # noqa: BLE001
            logger.exception("generate_long_take failed")
            return ToolResult(success=False, error=str(e))

    def _start(self, brief, seconds, look, opens_on, ends_on, speed, size, shape, review: bool,
               loras=None, text_encoder=None, image_loras=None) -> ToolResult:
        from backend.api.long_shot_api import _resolve_image
        from backend.services import long_shot
        from backend.services import video_adapter_choices as choices

        try:
            from backend.services import image_lora_choices
            picked = {choices.ADAPTERS_KEY: choices.adapters_from_refs(loras),
                      choices.ENCODER_KEY: choices.encoder_from_ref(text_encoder),
                      image_lora_choices.IMAGE_LORAS_KEY: image_lora_choices.from_refs(image_loras)}
        except ValueError as e:
            return ToolResult(success=False, error=str(e))
        picked = {k: v for k, v in picked.items() if v}

        profile = SPEEDS.get(str(speed or "lightning").strip().lower())
        if profile is None:
            return ToolResult(success=False, error=f"speed must be one of {', '.join(SPEEDS)}")
        mcp = is_mcp_caller(self)
        start, err = _resolve_image(opens_on, mcp=mcp)
        if err:
            return ToolResult(success=False, error=f"opens_on: {err}")
        end, err = _resolve_image(ends_on, mcp=mcp)
        if err:
            return ToolResult(success=False, error=f"ends_on: {err}")
        try:
            p = long_shot.create(str(brief or ""), float(seconds or 30), style=look, start_image=start,
                                 end_image=end, settings={"speed_profile": profile,
                                                          "aspect_ratio": str(shape or "16:9").strip(),
                                                          "size": str(size).strip().lower() if size else None,
                                                          **picked})
            long_shot.start_stage(p["id"], "plan", "long_shot.plan" if review else "long_shot.make", p["id"])
        except (long_shot.LongShotError, ValueError) as e:
            return ToolResult(success=False, error=str(e))
        pid, layout = p["id"], p["layout"]
        if long_shot.is_clips(p):
            one = long_shot.clip_estimate(p["settings"], int(layout["frames_per_segment"]))
            each = f"About {_span(one['seconds'])} for each clip {_where(one)}." if one else ""
            after = (f"When the plan is written, read it with long_take_step(take_id=\"{pid}\", action=\"status\") "
                     "and show it to the user; action=\"render\" then draws the pictures and makes the clips."
                     if review else
                     f"The pictures and the clips follow on their own. Follow it with long_take_step(take_id=\"{pid}\", "
                     "action=\"status\"); action=\"stop\" stops it.")
            return ToolResult(
                success=True,
                output="\n".join(x for x in [
                    f"Long take {pid} is being planned ({float(p['duration_s']):g} s, {layout['keyframes']} pictures, "
                    "one clip for each).",
                    after, each, f"Open it: {_link(self, f'/video-editor?take={pid}')}"] if x),
                metadata={"take_id": pid, "status_tool": "long_take_step", "studio_url": f"/video-editor?take={pid}",
                          "review": review})
        estimate = long_shot.render_estimate(p["settings"], layout["total_frames"])
        after = (f"When the plan is written, read it with long_take_step(take_id=\"{p['id']}\", action=\"status\") "
                 "and show it to the user; action=\"keyframes\" then makes the pictures and action=\"render\" "
                 "renders the take." if review else
                 f"The keyframes and the render follow on their own. Follow it with long_take_step(take_id=\"{p['id']}\", "
                 "action=\"status\"); action=\"stop\" stops it.")
        return ToolResult(
            success=True,
            output="\n".join(x for x in [
                f"Long take {p['id']} is being planned ({layout['total_s']} s, {layout['keyframes']} keyframes).",
                after,
                _estimate_line(estimate),
                f"Open it: {_link(self, f'/video-editor?take={pid}')}",
            ] if x),
            metadata={"take_id": p["id"], "status_tool": "long_take_step", "studio_url": f"/video-editor?take={p['id']}",
                      "review": review},
        )


class LongTakeStepTool(BaseTool):
    """Read a long take, or start its next stage."""

    name = "long_take_step"
    title = "Long Take step"
    read_only = False
    destructive = False
    description = (
        "Read a long take or move it on. action=\"status\" (default) returns where the take stands, its "
        "plan (camera move, motion, each keyframe) and the link to its video once rendered. "
        "action=\"keyframes\" makes the keyframe pictures still needed (GPU, about half a minute each). "
        "action=\"render\" makes the clips that are not ready and keeps the rest (GPU; the status says how "
        "long each is expected to take), only after the user has agreed to the plan; with clip=N it makes only clip N "
        "(counted from 1), and a clip already made is made again as another version. action=\"replan\" writes a new plan from the brief. "
        "action=\"stop\" stops the stage that is running. The take id comes from generate_long_take."
    )
    chat_summary = "Read a long take's plan and status, make its keyframes, render it, plan it again or stop it."
    parameters = {
        "take_id": ToolParameter(
            name="take_id", type="string", required=True,
            description="The take id generate_long_take returned, e.g. ls_0123456789ab.",
        ),
        "action": ToolParameter(
            name="action", type="string", required=False, default="status", enum=list(ACTIONS),
            description="status (default), keyframes, render, replan or stop.",
        ),
        "clip": ToolParameter(
            name="clip", type="integer", required=False, default=None,
            description="With action=render on a take made clip by clip: the one clip to make, counted from 1. "
                        "Leave out to make every clip that is not ready.",
        ),
    }

    def execute(self, take_id: str = "", action: Optional[str] = "status", clip: Optional[int] = None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            return run_tool_in_backend(self.name, {"take_id": take_id, "action": action or "status",
                                                   **({"clip": clip} if clip not in (None, "") else {})})
        from backend.services import long_shot

        action = str(action or "status").strip().lower()
        if action not in ACTIONS:
            return ToolResult(success=False, error=f"action must be one of {', '.join(ACTIONS)}")
        try:
            if action == "stop":
                p = long_shot.stop(take_id)
            elif action == "status":
                p = long_shot.current(take_id)
            else:
                stage, task, args = {
                    "keyframes": ("keyframes", "long_shot.keyframes", (take_id, None)),
                    "render": ("segments", "long_shot.segments", (take_id, None, True)),
                    "replan": ("plan", "long_shot.plan", (take_id,)),
                }[action]
                one = clip not in (None, "") and action == "render"
                if one and not long_shot.is_clips(long_shot.current(take_id)):
                    return ToolResult(success=False, error="clip is for a take made clip by clip; this take renders in one pass.")
                if action == "render" and long_shot.is_clips(long_shot.current(take_id)):
                    # Made clip by clip: pictures still to be drawn are drawn first, then each clip not ready.
                    task, args = "long_shot.clips", (take_id, None, None)
                    if one:
                        task, args = "long_shot.clips", (take_id, *long_shot.one_clip(take_id, int(clip) - 1))
                elif action == "render":
                    plan = long_shot.current(take_id).get("plan") or {}
                    waiting = [k for k in plan.get("keyframes") or [] if k.get("status") != "done" or not k.get("path")]
                    if waiting:
                        return ToolResult(success=False, error=f"{len(waiting)} keyframe(s) still need a picture; "
                                                               "run action=\"keyframes\" first.")
                long_shot.start_stage(take_id, stage, task, *args)
                p = long_shot.load(take_id)
        except long_shot.LongShotError as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            logger.exception("long_take_step failed")
            return ToolResult(success=False, error=str(e))
        metadata = {"take_id": p["id"], "status": p.get("status"), "stage": p.get("stage"),
                    "studio_url": f"/video-editor?take={p['id']}"}
        if action == "render":
            # A scheduled render is followed until the take is rendered (job_handoff).
            metadata.update(batch_id=p["id"], queued=True)
        return ToolResult(success=True, output=describe(self, p), metadata=metadata)
