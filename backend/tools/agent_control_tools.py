#!/usr/bin/env python3
"""
Agent Control Tools — BaseTool implementations for Agent Vision Control.

These tools allow the agent system to start/stop agent mode and execute
vision-based automation tasks.
"""

import glob
import logging
import os
import time

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult

logger = logging.getLogger(__name__)

AGENT_DISPLAY = os.environ.get("GUAARDVARK_AGENT_DISPLAY", ":99")
GUAARDVARK_ROOT = os.environ.get(
    "GUAARDVARK_ROOT",
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
SCREENSHOTS_DIR = os.path.join(GUAARDVARK_ROOT, "data", "outputs", "screenshots")
MAX_SCREENSHOTS = 200  # FIFO bloat guard


def _prune_old_screenshots(directory: str, max_keep: int = MAX_SCREENSHOTS):
    """Remove oldest screenshots if the directory exceeds max_keep files."""
    try:
        files = sorted(glob.glob(os.path.join(directory, "*.webp")), key=os.path.getmtime)
        excess = len(files) - max_keep
        if excess > 0:
            for f in files[:excess]:
                os.remove(f)
    except Exception:
        pass  # non-critical housekeeping


def _describe_steps(steps) -> str:
    """One line per screen-agent step: what it did, where, and how it went."""
    lines = []
    for st in steps:
        a = getattr(st, "action", None)
        if a is None:
            continue
        r = getattr(st, "result", None) or {}
        what = (a.target_description or a.text or "+".join(a.keys or []) or "").strip()
        where = ""
        if a.coordinates and tuple(a.coordinates) != (0, 0):
            where = f" at ({a.coordinates[0]}, {a.coordinates[1]})"
        if getattr(st, "failed", False):
            how = r.get("refusal") or r.get("reason") or "failed"
            status = f"FAILED: {how}"
        else:
            status = "ok, screen changed" if r.get("verified") else "ok, no visible change"
        lines.append(f"- {a.action_type} {what[:60]!r}{where} — {status}")
    return "\n".join(lines)


def _ensure_agent_display():
    """Start the virtual display if needed and set DISPLAY for mss/xdotool."""
    from backend.utils.platform import os_name, screen_agent_available

    if not screen_agent_available():
        # The screen agent is Xvfb + X11; the start script refuses elsewhere,
        # so pointing a user at it only sends them in a circle.
        raise RuntimeError(
            f"The screen agent needs an X11 virtual display (Xvfb), which {os_name()} does not "
            "have. Agent screen tools are not available here yet; use the chat and document "
            "tools instead."
        )
    from backend.utils.agent_display_utils import start_agent_display_if_needed
    if not start_agent_display_if_needed():
        raise RuntimeError(
            "Agent virtual display is not running. Open Agent Screen in the sidebar "
            "or run: bash scripts/start_agent_display.sh start"
        )
    os.environ["DISPLAY"] = AGENT_DISPLAY


class AgentModeStartTool(BaseTool):
    name = "agent_mode_start"
    read_only = False
    description = "Start agent vision control mode on the local machine. Enables screen capture and mouse/keyboard control."
    parameters = {}

    def execute(self, **kwargs) -> ToolResult:
        try:
            from backend.services.agent_control_service import get_agent_control_service
            service = get_agent_control_service()
            if service.is_active:
                return ToolResult(success=False, error="Agent mode already active with a running task")
            service.start()
            return ToolResult(success=True, output="Agent mode activated. Use agent_task_execute to run a task.")
        except Exception as e:
            return ToolResult(success=False, error=str(e))


class AgentModeStopTool(BaseTool):
    name = "agent_mode_stop"
    read_only = False
    description = "Gracefully stop agent vision control mode. For emergency stop, use the kill switch."
    parameters = {}

    def execute(self, **kwargs) -> ToolResult:
        try:
            from backend.services.agent_control_service import get_agent_control_service
            service = get_agent_control_service()
            service.stop()
            return ToolResult(success=True, output="Agent mode stopped gracefully")
        except Exception as e:
            return ToolResult(success=False, error=str(e))


def _start_in_backend(tool_name: str, task: str) -> ToolResult:
    """Start a screen task for an outside agent (Settings -> Outside agents) as
    a job in the backend, where the agent display and the screen agent are. A
    task runs for minutes, longer than an MCP call waits, so the answer is the
    job id get_generation_status reads."""
    from backend.utils.backend_http import CALLER_TRANSPORT_FIELD, BackendError, request_json

    try:
        body = request_json(
            "POST", "/api/tools/execute",
            payload={"tool_name": tool_name, "parameters": {"task": task}, "as_job": True,
                     "title": f"Agent task: {task[:80]}", CALLER_TRANSPORT_FIELD: "mcp"},
        ).body or {}
    except BackendError as e:
        return ToolResult(success=False, error=str(e), metadata={"backend_error": e.kind})
    job = body.get("data") if isinstance(body.get("data"), dict) else {}
    job_id = job.get("job_id")
    if not job_id:
        return ToolResult(success=False, error="The backend did not start the task.")
    return ToolResult(
        success=True,
        output=(f"Agent task started as job {job_id}. It works on the agent display with the mouse and "
                f"keyboard; follow it with get_generation_status(batch_id=\"{job_id}\")."),
        metadata={"job_id": job_id, "status_tool": "get_generation_status"},
    )


class AgentTaskExecuteTool(BaseTool):
    name = "agent_task_execute"
    extra_arguments = ("args", "param_name")
    reads_outside = "the screen"
    read_only = False
    description = "Execute a task using vision-based agent control. The agent will analyze the screen and perform mouse/keyboard actions to complete the task."
    is_dangerous = True
    requires_confirmation = True
    parameters = {
        "task": ToolParameter(
            name="task",
            type="string",
            required=True,
            description="Natural language description of the task to perform (e.g., 'Post hello to Twitter')"
        ),
    }

    def execute(self, **kwargs) -> ToolResult:
        # LLMs sometimes use the wrong parameter name (args, param_name, etc.)
        # Accept anything that looks like it contains the task description.
        task = kwargs.get("task", "") or kwargs.get("args", "") or kwargs.get("param_name", "")
        if not task:
            # Last resort: grab the first string value from whatever was passed
            for v in kwargs.values():
                if isinstance(v, str) and v.strip():
                    task = v
                    break
        if not task:
            return ToolResult(success=False, error="Task description is required")

        from backend.utils.backend_http import is_mcp_transport
        if is_mcp_transport(self):
            return _start_in_backend(self.name, task)

        try:
            _ensure_agent_display()
            from backend.services.agent_control_service import get_agent_control_service
            from backend.services.local_screen_backend import LocalScreenBackend
            from backend.utils.vision_analyzer import VisionAnalyzer

            service = get_agent_control_service()
            screen = LocalScreenBackend()

            # Auto-detect training mode — keeps the agent clicking instead of stopping after one hit.
            # "trainer" catches "Comments Trainer"/"Vision Trainer"; "keep going" + "don't stop"
            # let the user explicitly flag a long-running session without ceremony.
            import re as _re
            training_mode = bool(_re.search(
                r"\b(?:training|trainer|practice|keep clicking|keep going|don'?t stop|vision trainer)\b",
                task,
                _re.IGNORECASE,
            ))
            # Pull the chat session's emit_fn (set by unified_chat_engine
            # before tool dispatch) so the see-think-act loop can stream
            # per-step reasoning into the chat instead of going dark for
            # the entire 30+ second loop.
            from backend.services.agent_control_service import get_chat_emit_fn
            chat_emit = get_chat_emit_fn()
            logger.debug(
                f"[EMIT-HANDOFF][AGENT_TOOL] agent_task_execute got chat_emit from threadlocal: "
                f"fn_id={id(chat_emit) if chat_emit else None} present={chat_emit is not None} "
                f"task={task[:50]!r}"
            )
            result = service.execute_task(
                task, screen,
                training_mode=training_mode,
                emit_fn=chat_emit,
            )

            # Post-task analysis: quick snapshot of what the screen shows now.
            # Keep it fast — users shouldn't wait 5s after the task is already done.
            post_analysis = ""
            if result.success:
                try:
                    import time as _time
                    import numpy as np
                    _time.sleep(0.5)  # Brief settle — enough for UI repaints
                    analyzer = VisionAnalyzer()
                    screenshot, _ = screen.capture()
                    if np.array(screenshot).mean() < 10:
                        post_analysis = "Screen appears black — display may need attention."
                    else:
                        analysis = analyzer.analyze(
                            screenshot,
                            prompt=f"The task was: {task}\n\nBriefly describe what the screen shows now.",
                            num_predict=128,
                            temperature=0.1,
                        )
                        if analysis.success:
                            post_analysis = analysis.description
                except Exception as e:
                    logger.warning(f"Post-task analysis failed: {e}")

            output_parts = []
            if result.success:
                output_parts.append(f"Task completed successfully in {len(result.steps)} steps ({round(result.total_time_seconds, 1)}s).")
            else:
                output_parts.append(
                    f"Task failed after {len(result.steps)} steps "
                    f"({round(result.total_time_seconds, 1)}s): {result.reason}")
                # Where the attempt actually went, so the caller can say what
                # happened instead of guessing at a cause.
                recent = _describe_steps(result.steps[-8:])
                if recent:
                    output_parts.append("Last steps:\n" + recent)
            if post_analysis:
                output_parts.append(f"\nWhat I see on screen now:\n{post_analysis}")

            return ToolResult(
                success=result.success,
                error=None if result.success else f"Task failed: {result.reason}",
                output="\n".join(output_parts),
                metadata={
                    "steps": len(result.steps),
                    "time_seconds": round(result.total_time_seconds, 1),
                    "screen_analysis": post_analysis[:500] if post_analysis else None,
                }
            )
        except Exception as e:
            logger.error(f"Agent task execution error: {e}", exc_info=True)
            return ToolResult(success=False, error=str(e))


class AgentScreenCaptureTool(BaseTool):
    name = "agent_screen_capture"
    extra_arguments = ("args", "param_name")
    reads_outside = "the screen"
    read_only = True
    description = "Take a screenshot of the local screen and analyze it with a vision model. Always pass a prompt that describes what you are looking for or verifying — the vision model will answer your specific question about the screen."
    parameters = {
        "prompt": ToolParameter(
            name="prompt",
            type="string",
            required=False,
            description="What to look for or verify on screen (e.g., 'Is the word guaardvark visible in the search bar?' or 'What page is currently loaded?'). Be specific — the vision model answers this question.",
            default="Describe what is currently on the screen."
        ),
    }

    def execute(self, **kwargs) -> ToolResult:
        prompt = (kwargs.get("prompt", "") or kwargs.get("args", "") or kwargs.get("param_name", "")
                  or "Describe what is currently on the screen.")

        try:
            _ensure_agent_display()
            from backend.services.local_screen_backend import LocalScreenBackend
            from backend.utils.vision_analyzer import VisionAnalyzer

            screen = LocalScreenBackend()
            screenshot, cursor_pos = screen.capture()

            # Save screenshot so it appears in chat — the unified engine's
            # chat:image emission triggers automatically on metadata["image_url"]
            image_url = None
            try:
                os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
                filename = f"agent_capture_{int(time.time() * 1000)}.webp"
                filepath = os.path.join(SCREENSHOTS_DIR, filename)
                screenshot.save(filepath, format="WEBP", quality=80)
                from backend.utils.screenshot_urls import screenshot_url
                image_url = screenshot_url(filename)
                _prune_old_screenshots(SCREENSHOTS_DIR)
            except Exception as e:
                logger.warning(f"Failed to save screenshot for chat: {e}")

            analyzer = VisionAnalyzer()
            result = analyzer.analyze(screenshot, prompt=prompt)

            if result.success:
                metadata = {
                    "cursor": cursor_pos,
                    "model": result.model_used,
                    "inference_ms": result.inference_ms,
                }
                if image_url:
                    metadata["image_url"] = image_url
                    # Use the actual vision analysis as the caption so the
                    # user sees the model's real observation under the screenshot
                    metadata["prompt"] = result.description[:200] if result.description else "Agent screen capture"
                return ToolResult(
                    success=True,
                    output=result.description,
                    metadata=metadata,
                )
            else:
                return ToolResult(success=False, error=result.error)

        except Exception as e:
            return ToolResult(success=False, error=str(e))


class AgentReadTextFromElementTool(BaseTool):
    name = "agent_read_text_from_element"
    reads_outside = "the screen"
    read_only = True
    description = (
        "OCR-read the literal text rendered inside a screen region. Use this when you "
        "need ground truth about what is actually shown in a text field — for example, "
        "to verify a long string was typed correctly. Bypasses the vision LLM, which "
        "may otherwise fill in field contents from history rather than from pixels."
    )
    parameters = {
        "x": ToolParameter(name="x", type="integer", required=True, description="Left edge of the region in screen pixels."),
        "y": ToolParameter(name="y", type="integer", required=True, description="Top edge of the region in screen pixels."),
        "width": ToolParameter(name="width", type="integer", required=True, description="Region width in pixels."),
        "height": ToolParameter(name="height", type="integer", required=True, description="Region height in pixels."),
    }

    def execute(self, **kwargs) -> ToolResult:
        try:
            x = int(kwargs.get("x", 0))
            y = int(kwargs.get("y", 0))
            width = int(kwargs.get("width", 0))
            height = int(kwargs.get("height", 0))
        except (TypeError, ValueError) as e:
            return ToolResult(success=False, error=f"Invalid bbox parameters: {e}")

        if width <= 0 or height <= 0:
            return ToolResult(success=False, error="width and height must be positive")

        try:
            _ensure_agent_display()
            from backend.services.local_screen_backend import LocalScreenBackend

            screen = LocalScreenBackend()
            result = screen.read_text_region(x, y, width, height)
            if result.get("success"):
                return ToolResult(
                    success=True,
                    output=result.get("text", ""),
                    metadata={"bbox": result.get("bbox")},
                )
            return ToolResult(success=False, error=result.get("error", "OCR failed"))
        except Exception as e:
            logger.error(f"agent_read_text_from_element error: {e}", exc_info=True)
            return ToolResult(success=False, error=str(e))


class AgentStatusTool(BaseTool):
    name = "agent_status"
    read_only = True
    description = "Get the current status of the agent vision control system, including active recipes/skills, available tools/capabilities (full toolbox awareness), model, screen state, budget, memory/lessons summary. Use this to introspect what tools and skills you have access to in the current context."
    parameters = {}

    def execute(self, **kwargs) -> ToolResult:
        try:
            from backend.services.agent_control_service import get_agent_control_service
            from backend.tools.tool_registry_init import initialize_all_tools
            service = get_agent_control_service()
            status = service.get_status() or {}
            # Enrich with full toolbox awareness (lean on registry + recipes + knowledge)
            try:
                registry = initialize_all_tools()
                status["available_tools"] = registry.list_tools()
                status["tool_count"] = len(status["available_tools"])
                status["core_capabilities"] = ["screen_control (ACS/recipes/vision servo)", "general tool calling (registry)", "code view/edit", "web search/scrape", "media/play music", "batch gen", "memory/lessons/self-improvement", "and more via natural language in /agent mode"]
            except Exception:
                status["available_tools"] = ["(registry unavailable)"]
            try:
                from backend.services.agent_control_service import AgentControlService
                recipes = AgentControlService._load_recipes() or {}
                status["active_recipes"] = list(recipes.keys())[:10]  # top ones
                status["recipe_count"] = len(recipes)
            except Exception:
                pass
            # Add high-level capabilities note for the model
            status["full_toolbox_awareness"] = "In /agent mode with capable model (e.g. Gemma4), you can use natural language to invoke any tool or skill/recipe. Screen tasks use optimized recipes + see-think-act for reliability. Query this tool anytime for current state."
            return ToolResult(success=True, output=status)
        except Exception as e:
            return ToolResult(success=False, error=str(e))
