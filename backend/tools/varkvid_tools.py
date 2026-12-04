"""Chat / MCP tools that make a VarkVid: a narrated motion-graphics video from a brief.

generate_varkvid starts the job POST /api/varkvid/make starts (varkvid.service.start_video):
the planner writes the script and shot list, kept as a run, which then renders on the
CPU with narration, captions and music, or waits for a person to check it.
render_varkvid renders a kept plan and revise_varkvid changes one by an instruction,
as the routes under /api/varkvid/runs/<run_id> do. Every run is listed on the VarkVid
page, where /varkvid?run=<run_id> opens its plan.

In chat the plan is shown first by default, on a card with Render and Edit buttons
(the tool result's ``card``); over MCP and on the night shift the video renders.
"""
from __future__ import annotations

import logging
from typing import Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.services.varkvid.design import LOOKS
from backend.services.varkvid.plan import LENGTHS
from backend.services.varkvid.writer import MAX_BRIEF_CHARS, MAX_FACTS_CHARS, MAX_NOTES_CHARS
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


def _flag(value) -> Optional[bool]:
    if value is None or str(value).strip() == "":
        return None
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def _review_default(tool: BaseTool, review) -> bool:
    """Whether to stop at the plan: as asked, else in chat (the person is there to look) and not elsewhere."""
    asked = _flag(review)
    if asked is not None:
        return asked
    return (getattr(tool, "_context", None) or {}).get("transport") == "chat"


def _started(job: dict, *, review: bool, what: str) -> ToolResult:
    """The reply to a started VarkVid job; ``card`` is what the chat shows for it."""
    job_id, run_id = job["job_id"], job["run_id"]
    next_line = (f"When the plan is written it is kept as run {run_id}: render it with "
                 f"render_varkvid(run_id=\"{run_id}\") or change it with revise_varkvid."
                 if review else f"The video renders next, on the CPU, as run {run_id}.")
    return ToolResult(
        success=True,
        output="\n".join([
            f"VarkVid started as job {job_id} ({what}).",
            next_line,
            f"Follow it with get_generation_status(batch_id=\"{job_id}\").",
            f"Open it: /varkvid?run={run_id}",
        ]),
        metadata={
            "job_id": job_id,
            "status_id": job_id,
            "status_tool": "get_generation_status",
            "progress_key": job["progress_key"],
            "run_id": run_id,
            "studio_url": f"/varkvid?run={run_id}",
            "review": review,
            "card": {"kind": "varkvid", "job_id": job_id, "run_id": run_id,
                     "progress_key": job["progress_key"], "review": review},
        },
    )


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
        "VarkVid, or a video from their notes, script or a document in their library. Pass the user's "
        f"own words as the brief (up to {MAX_BRIEF_CHARS} characters: a sentence, an outline or a whole "
        "script) and any figures in facts; the video only shows numbers found in the brief or facts. "
        "In chat the plan is shown to the user to check before it renders (review); pass review=false "
        "only when they said to just make it. Over MCP it renders unless review=true. Returns a job id "
        "and a run id at once; follow the job with get_generation_status. render_varkvid renders a "
        "reviewed plan, revise_varkvid changes one. For a clip from a video model use generate_video; "
        "for visuals cut to a song use generate_music_video."
    )
    chat_summary = (
        "Make a narrated explainer video (motion graphics, captions, music; CPU only) from a brief, "
        "script or library document. Shows the plan for the user to check first unless review=false."
    )
    parameters = {
        "brief": ToolParameter(
            name="brief", type="string", required=False,
            description=("What the video is about, in the user's words: a sentence, an outline or a full "
                         f"script, up to {MAX_BRIEF_CHARS} characters. Say who it is for if the user did. "
                         "Required unless document is given."),
        ),
        "facts": ToolParameter(
            name="facts", type="string", required=False,
            description=(f"Notes, figures or source text the video may use, up to {MAX_FACTS_CHARS} characters. A number "
                         "appears in a stat or chart only if it is here or in the brief."),
        ),
        "document": ToolParameter(
            name="document", type="string", required=False,
            description=("A document in the user's library to make the video from: the document_id "
                         "list_documents prints, or its exact filename. With no brief its text is the brief; "
                         "with a brief it is the facts the video may draw on."),
        ),
        "seconds": ToolParameter(
            name="seconds", type="int", required=False, enum=list(LENGTHS),
            description=(f"About how long the video runs, in seconds: {', '.join(map(str, LENGTHS))}. Leave it "
                         "out to size it from the brief (60 for a sentence or two, longer for a script or a "
                         "long outline)."),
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
        "review": ToolParameter(
            name="review", type="bool", required=False,
            description=("true: write the plan and stop, keeping it as a run for the user to check "
                         "(render_varkvid renders it). false: render straight away. Default: true in chat, "
                         "where the plan shows with Render and Edit buttons; false over MCP."),
        ),
    }

    def execute(self, brief: Optional[str] = None, facts: Optional[str] = None, document: Optional[str] = None,
                seconds=None, shape: Optional[str] = "wide", look: Optional[str] = None,
                voice: Optional[str] = None, music: Optional[str] = "auto", review=None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            # The job, the planner model and the render queue belong to the backend process.
            arguments = {"brief": brief, "facts": facts, "document": document, "seconds": seconds, "shape": shape,
                         "look": look, "voice": voice, "music": music,
                         "review": _review_default(self, review)}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        try:
            return self._start(brief, facts, document, seconds, shape, look, voice, music,
                               _review_default(self, review))
        except Exception as e:  # noqa: BLE001
            logger.exception("generate_varkvid failed")
            return ToolResult(success=False, error=str(e))

    def _start(self, brief, facts, document, seconds, shape, look, voice_id, music, review) -> ToolResult:
        from backend.services import tool_jobs
        from backend.services.varkvid import service

        shapes = SHAPE_CHOICES.get(str(shape or "wide").strip().lower())
        if shapes is None:
            return ToolResult(success=False, error=f"shape must be one of {', '.join(SHAPE_CHOICES)}")
        look = (look or "").strip().lower() or None
        if look and look not in LOOKS:
            return ToolResult(success=False, error=f"look must be one of {', '.join(LOOKS)}")
        asked, refused = service.prepare(str(brief or ""), facts=str(facts or ""), document=document,
                                         seconds=seconds)
        if refused:
            return ToolResult(success=False, error=refused[1], metadata={"code": refused[0]})
        if not service.planner_model():
            return ToolResult(success=False, error="No chat model is set. Pick one in Settings.")

        voice_id = (voice_id or "").strip() or None
        track = (music or "auto").strip()
        if not review and voice_id:
            problem = _voice_error(voice_id)
            if problem:
                return ToolResult(success=False, error=problem)
        try:
            job = service.start_video(asked["brief"], seconds=asked["seconds"], shapes=shapes, look=look,
                                      facts=asked["facts"], voice_id=voice_id, track=track, review=review,
                                      document=asked["document"], seconds_auto=asked["seconds_auto"],
                                      tool=self.name)
        except (ValueError, tool_jobs.ToolJobsBusy) as e:
            return ToolResult(success=False, error=str(e))
        what = f"{asked['seconds']} s{' (sized from the brief)' if asked['seconds_auto'] else ''}, " \
               f"{' and '.join(shapes)}" + (f", from {asked['document']}" if asked["document"] else "") + \
               ("; the plan is shown to check before anything renders" if review else "")
        result = _started(job, review=review, what=what)
        result.metadata.update(shapes=shapes, seconds=asked["seconds"], document=asked["document"])
        return result


class RenderVarkVidTool(BaseTool):
    """Render a VarkVid plan kept for review."""

    name = "render_varkvid"
    title = "Render VarkVid"
    read_only = False
    destructive = False
    description = (
        "Render a VarkVid plan that was kept for review (generate_varkvid or revise_varkvid with "
        "review=true), by its run id. Use when the user approves the plan (\"render it\", \"looks good, "
        "make it\"). A run that already has a video renders again as a new run. Returns a job id for "
        "get_generation_status."
    )
    chat_summary = "Render a VarkVid plan the user has checked, by its run id."
    parameters = {
        "run_id": ToolParameter(
            name="run_id", type="string", required=True,
            description="The run id generate_varkvid or revise_varkvid returned.",
        ),
        "voice": ToolParameter(
            name="voice", type="string", required=False,
            description="A different narrator voice id. Default: the one the plan was asked with.",
        ),
        "music": ToolParameter(
            name="music", type="string", required=False,
            description="auto, none, or a track id. Default: what the plan was asked with.",
        ),
        "shape": ToolParameter(
            name="shape", type="string", required=False, enum=list(SHAPE_CHOICES),
            description="wide, tall or both. Default: what the plan was asked with.",
        ),
    }

    def execute(self, run_id: str, voice: Optional[str] = None, music: Optional[str] = None,
                shape: Optional[str] = None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            arguments = {"run_id": run_id, "voice": voice, "music": music, "shape": shape}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        from backend.services import tool_jobs
        from backend.services.varkvid import service

        shapes = None
        if shape:
            shapes = SHAPE_CHOICES.get(str(shape).strip().lower())
            if shapes is None:
                return ToolResult(success=False, error=f"shape must be one of {', '.join(SHAPE_CHOICES)}")
        voice_id = (voice or "").strip() or None
        if voice_id:
            problem = _voice_error(voice_id)
            if problem:
                return ToolResult(success=False, error=problem)
        try:
            job = service.start_run_render(str(run_id or "").strip(), voice_id=voice_id,
                                           track=(music or "").strip() or None, shapes=shapes, tool=self.name)
        except (LookupError, ValueError, tool_jobs.ToolJobsBusy) as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            logger.exception("render_varkvid failed")
            return ToolResult(success=False, error=str(e))
        moved = "" if job["run_id"] == run_id else f"; run {run_id} already had a video, so this is a new run"
        return _started(job, review=False, what=f"rendering run {run_id}{moved}")


class ReviseVarkVidTool(BaseTool):
    """Change a VarkVid plan by an instruction, as a new run."""

    name = "revise_varkvid"
    title = "Revise VarkVid"
    read_only = False
    destructive = False
    description = (
        "Change a VarkVid plan by an instruction (\"make shot 2 shorter, warmer look\", \"add a step about "
        "backups\"): the planner rewrites the run's plan, keeping the shots the change does not touch, as "
        "a new run. The old run stays. In chat the new plan is shown to check first unless review=false; "
        "over MCP it renders unless review=true. Returns a job id and the new run id."
    )
    chat_summary = "Change a VarkVid plan by an instruction, then show or render the new plan."
    parameters = {
        "run_id": ToolParameter(
            name="run_id", type="string", required=True,
            description="The run to change: the run id generate_varkvid, revise_varkvid or render_varkvid returned.",
        ),
        "instruction": ToolParameter(
            name="instruction", type="string", required=True,
            description=f"What to change, in the user's words, up to {MAX_NOTES_CHARS} characters.",
        ),
        "review": ToolParameter(
            name="review", type="bool", required=False,
            description="true: stop at the new plan. false: render it. Default: true in chat, false over MCP.",
        ),
    }

    def execute(self, run_id: str, instruction: str, review=None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            arguments = {"run_id": run_id, "instruction": instruction, "review": _review_default(self, review)}
            return run_tool_in_backend(self.name, arguments)
        from backend.services import tool_jobs
        from backend.services.varkvid import service

        review = _review_default(self, review)
        try:
            job = service.start_revision(str(run_id or "").strip(), instruction, review=review, tool=self.name)
        except (LookupError, ValueError, tool_jobs.ToolJobsBusy) as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            logger.exception("revise_varkvid failed")
            return ToolResult(success=False, error=str(e))
        what = f"changing run {run_id}" + ("; the new plan is shown to check before anything renders" if review else "")
        return _started(job, review=review, what=what)
