"""Chat / MCP tool that makes a VarkVid: a narrated motion-graphics video from a brief.

It starts the same job POST /api/varkvid/make starts (varkvid.service.start_video):
the planner writes the script and shot list, which then renders on the CPU with
narration, captions and music. The run is listed on the VarkVid page, where its
plan opens for changes and a new render.
"""
from __future__ import annotations

import logging
from typing import Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.services.varkvid.design import LOOKS
from backend.services.varkvid.plan import LENGTHS
from backend.services.varkvid.writer import MAX_BRIEF_CHARS, MAX_FACTS_CHARS
from backend.utils.backend_http import is_mcp_transport, run_tool_in_backend

logger = logging.getLogger(__name__)

SHAPE_CHOICES = {"wide": ["wide"], "tall": ["tall"], "both": ["wide", "tall"]}


def _voice_error(voice_id: str) -> Optional[str]:
    """Why ``voice_id`` cannot read the script here, or None when it can."""
    from backend.services.varkvid import service, voice

    if voice.is_saved_voice(voice_id):
        return (f"The saved voice {voice_id} is not available." if service.missing_saved_voices({}, voice_id)
                else None)
    if voice_id in {p.name.replace(".onnx", "") for p in voice.piper_models()}:
        return None
    if voice.engines()["kokoro"]:
        from backend.services.audio_foundry_models import kokoro_voice_ids
        try:
            if voice_id in set(kokoro_voice_ids()):
                return None
        except Exception:  # noqa: BLE001 - the catalog is optional; the render reports a bad voice
            return None
        return f"No voice called {voice_id}. Leave voice empty for the best available one."
    return f"No voice called {voice_id} can speak now: Audio Foundry is not running and it is not a Piper voice."


class VarkVidTool(BaseTool):
    """Make a narrated explainer video from a brief. Runs as a background job."""

    name = "generate_varkvid"
    title = "VarkVid"
    read_only = False
    destructive = False
    description = (
        "Make a VarkVid: a narrated motion-graphics explainer video (title cards, lists, steps, "
        "comparisons, stats and charts, with captions and music) from a brief. The planner writes "
        "the script and shot list from the brief, then it renders on the CPU; no image or video model "
        "is used. Use when the user asks for an explainer, a narrated video about a topic, a "
        "VarkVid, or a video from their notes or script. Pass the user's own words as the brief "
        f"(up to {MAX_BRIEF_CHARS} characters: a sentence, an outline or a whole script) and any figures in "
        "facts; the video only shows numbers found in the brief or facts. Returns a job id at once; "
        "follow it with get_generation_status. For a clip from a video model use generate_video; "
        "for visuals cut to a song use generate_music_video."
    )
    chat_summary = (
        "Make a narrated explainer video (motion graphics, captions, music; CPU only) from a brief "
        "or script. Returns a job id for get_generation_status."
    )
    parameters = {
        "brief": ToolParameter(
            name="brief", type="string", required=True,
            description=("What the video is about, in the user's words: a sentence, an outline or a full "
                         f"script, up to {MAX_BRIEF_CHARS} characters. Say who it is for if the user did."),
        ),
        "facts": ToolParameter(
            name="facts", type="string", required=False,
            description=(f"Notes, figures or source text the video may use, up to {MAX_FACTS_CHARS} characters. A number "
                         "appears in a stat or chart only if it is here or in the brief."),
        ),
        "seconds": ToolParameter(
            name="seconds", type="int", required=False, default=60, enum=list(LENGTHS),
            description=f"About how long the video runs, in seconds: {', '.join(map(str, LENGTHS))}. Default 60.",
        ),
        "shape": ToolParameter(
            name="shape", type="string", required=False, default="wide", enum=list(SHAPE_CHOICES),
            description="wide (16:9, default), tall (9:16, for phones) or both (one video of each).",
        ),
        "look": ToolParameter(
            name="look", type="string", required=False,
            enum=list(LOOKS),
            description="The color scheme. Default: chosen to match the video's mood.",
        ),
        "voice": ToolParameter(
            name="voice", type="string", required=False,
            description=("The narrator: a Kokoro voice id (af_heart, am_michael, ...), a Piper voice name, "
                         "or a saved voice (clone:<clip>). GET /api/varkvid/status lists them. "
                         "Default: the best available."),
        ),
        "music": ToolParameter(
            name="music", type="string", required=False, default="auto",
            description="auto (default: a track matching the mood, when a music pack is installed), none, "
                        "or a track id from GET /api/varkvid/status.",
        ),
        "render": ToolParameter(
            name="render", type="bool", required=False, default=True,
            description=("true (default) writes the plan and renders the video. false stops after the plan "
                         "and returns the script, rendering nothing."),
        ),
    }

    def execute(self, brief: str, facts: Optional[str] = None, seconds=60, shape: Optional[str] = "wide",
                look: Optional[str] = None, voice: Optional[str] = None, music: Optional[str] = "auto",
                render=True, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            # The job, the planner model and the render queue belong to the backend process.
            arguments = {"brief": brief, "facts": facts, "seconds": seconds, "shape": shape, "look": look,
                         "voice": voice, "music": music, "render": render}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        try:
            return self._start(brief, facts, seconds, shape, look, voice, music, render)
        except Exception as e:  # noqa: BLE001
            logger.exception("generate_varkvid failed")
            return ToolResult(success=False, error=str(e))

    def _start(self, brief, facts, seconds, shape, look, voice_id, music, render_video) -> ToolResult:
        from backend.services import tool_jobs
        from backend.services.varkvid import render, service, voice

        brief = str(brief or "").strip()
        facts = str(facts or "")
        try:
            seconds = int(seconds if seconds not in (None, "") else 60)
        except (TypeError, ValueError):
            seconds = -1
        if seconds not in LENGTHS:
            return ToolResult(success=False, error=f"seconds must be one of {', '.join(map(str, LENGTHS))}")
        shapes = SHAPE_CHOICES.get(str(shape or "wide").strip().lower())
        if shapes is None:
            return ToolResult(success=False, error=f"shape must be one of {', '.join(SHAPE_CHOICES)}")
        look = (look or "").strip().lower() or None
        if look and look not in LOOKS:
            return ToolResult(success=False, error=f"look must be one of {', '.join(LOOKS)}")
        refused = service.check_request(brief, facts=facts, seconds=seconds)
        if refused:
            return ToolResult(success=False, error=refused[1], metadata={"code": refused[0]})
        if not service.planner_model():
            return ToolResult(success=False, error="No chat model is set. Pick one in Settings.")

        render_video = str(render_video).strip().lower() not in ("0", "false", "no")
        voice_id = (voice_id or "").strip() or None
        track = (music or "auto").strip()
        if render_video:
            if not render.resolve_melt():
                return ToolResult(success=False, error=(
                    "VarkVid renders with melt, which is not installed here. Install Shotcut or the melt "
                    "package, or pass render=false for the plan only."))
            if not any(voice.engines().values()):
                return ToolResult(success=False, error=(
                    "No voice is available to read the script. Start Audio Foundry on the Plugins page, "
                    "or install a Piper voice in Settings."))
            if voice_id:
                problem = _voice_error(voice_id)
                if problem:
                    return ToolResult(success=False, error=problem)
            if track not in ("auto", "none") and track not in {t.id or t.path for t in service.tracks()}:
                return ToolResult(success=False, error=(
                    f"No music track {track}. Use auto, none, or a track id from GET /api/varkvid/status."))

        try:
            job = service.start_video(brief, seconds=seconds, shapes=shapes, look=look, facts=facts,
                                      voice_id=voice_id, track=track, render_video=render_video, tool=self.name)
        except tool_jobs.ToolJobsBusy as e:
            return ToolResult(success=False, error=str(e))

        job_id = job["job_id"]
        what = ("The planner is writing the script; the video renders next, on the CPU"
                if render_video else "The planner is writing the script; nothing will render")
        return ToolResult(
            success=True,
            output="\n".join([
                f"VarkVid started as job {job_id} ({seconds} s, {' and '.join(shapes)}).",
                f"{what}.",
                f"Follow it with get_generation_status(batch_id=\"{job_id}\").",
                "Open VarkVid: /varkvid",
            ]),
            metadata={
                "job_id": job_id,
                "status_id": job_id,
                "status_tool": "get_generation_status",
                "progress_key": job["progress_key"],
                "studio_url": "/varkvid",
                "render": render_video,
                "shapes": shapes,
                "seconds": seconds,
            },
        )
