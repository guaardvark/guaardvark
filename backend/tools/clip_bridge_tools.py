"""Chat / MCP tool for a bridge clip: the footage between two videos.

bridge_clips starts what POST /api/clip-bridge starts (backend/services/clip_bridge.py):
the video model makes about five seconds that leave from the end of clip A and
arrive at the start of clip B, and the three are joined into one video. Called
again with the bridge's id, it reads the bridge or stops its render.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult
from backend.utils.backend_http import is_mcp_caller, is_mcp_transport, run_tool_in_backend, ui_url

logger = logging.getLogger(__name__)

ACTIONS = ("status", "stop", "write")
BRIDGE_ACTIONS = ("status", "stop")


def describe(tool: BaseTool, b: Dict[str, Any]) -> str:
    """A bridge as text: where it stands and its videos when there are any."""
    from backend.api.clip_bridge_api import view

    def link(path: str) -> str:
        return ui_url(path) if is_mcp_caller(tool) else path

    v = view(b)
    lines = [f"Bridge {b['id']}: {b['a']['name']} → {b['b']['name']} · {b['width']}x{b['height']}",
             f"Status: {b.get('status')}"]
    if v.get("heartbeat"):
        lines.append(f"Working: {v['heartbeat']['phase']}, {v['heartbeat']['elapsed_s']} s so far"
                     + (f" of about {b['estimate']['seconds']} s" if b.get("estimate") else "") + ".")
        lines.append(f"Check again with bridge_clips(bridge_id=\"{b['id']}\").")
    if b.get("error"):
        lines.append(f"Error: {b['error']}")
    if b.get("status") == "done":
        lines.append(f"Joined video (clip A, the bridge, clip B): {link(v['joined_url'])}")
        lines.append(f"The bridge alone: {link(v['bridge_url'])}")
        lines.append(f"The bridge starts {b.get('bridge_starts_s')} s into the joined video. Both are filed "
                     "under Files, in Videos › Bridges.")
        rows = [r for r in (b.get("report") or {}).get("rows") or [] if r.get("ratio") is not None]
        if rows:
            worst = max(rows, key=lambda r: r["ratio"])
            lines.append(f"Hardest change at the joins: {worst['ratio']}x the motion around it"
                         + (", which may show as a jump." if worst.get("flagged") else "."))
    return "\n".join(lines)


class BridgeClipsTool(BaseTool):
    """Make the footage between two videos. Runs as a background job."""

    name = "bridge_clips"
    title = "Bridge Two Clips"
    read_only = False
    destructive = False
    description = (
        "Make a bridge between two videos the user already has: about five seconds of new footage that "
        "leaves from the last moment of clip A and arrives at the first moment of clip B, plus the three "
        "joined as one video. Use when the user wants two clips connected, a transition shot between two "
        "videos, or a gap in a shot filled. clip_a and clip_b are library document ids or file names. "
        "prompt says what happens between them; left out, the two moments are described for the video "
        "model, which usually fades one into the other: say in plain words who moves where and what the camera "
        "does. action=\"write\" with clip_a, clip_b and a plain sentence in prompt returns a prompt written "
        "from it and the two end pictures, holding the rules the bridge needs (plain camera words, a doorway or "
        "quick turn between two places), without rendering; start the bridge with that prompt after. "
        "The bridge takes clip A's shape and frame rate; the joined video keeps both clips' sound, with "
        "silence over the bridge. Returns the "
        "bridge id at once; call again with bridge_id to read its progress and get the videos, or with "
        "action=\"stop\" to stop the render. To make a new clip from a prompt or a picture use "
        "generate_video."
    )
    chat_summary = (
        "Make about 5 s of footage joining the end of one library video to the start of another, and the "
        "joined video. Call again with bridge_id for progress and results."
    )
    parameters = {
        "clip_a": ToolParameter(
            name="clip_a", type="string", required=False,
            description="The video the bridge leaves from (its end): a library document id or file name.",
        ),
        "clip_b": ToolParameter(
            name="clip_b", type="string", required=False,
            description="The video the bridge arrives at (its start): a library document id or file name.",
        ),
        "prompt": ToolParameter(
            name="prompt", type="string", required=False,
            description="Optional: what happens between the two clips.",
        ),
        "size": ToolParameter(
            name="size", type="string", required=False, enum=["quick", "draft", "full"],
            description="Optional. Left out, the smallest size offered for clip A's shape is used.",
        ),
        "loras": ToolParameter(
            name="loras", type="string", required=False,
            description="Optional video LoRAs stacked on the bridge: ids or names from Manage Video Models, "
                        "comma-separated, each optionally followed by :strength. A LoRA must be installed and "
                        "made for the bridge's video model (Wan 2.2 image-to-video); one that is not is refused.",
        ),
        "text_encoder": ToolParameter(
            name="text_encoder", type="string", required=False,
            description="Optional text encoder added in Manage Video Models (id or name), used in place of the "
                        "model's own. Refused when it is not for the bridge's video model.",
        ),
        "bridge_id": ToolParameter(
            name="bridge_id", type="string", required=False,
            description="An existing bridge to read or stop, instead of starting one.",
        ),
        "action": ToolParameter(
            name="action", type="string", required=False, default="status", enum=list(ACTIONS),
            description="With bridge_id: status (default) or stop. With clip_a and clip_b: write (return a written "
                        "prompt, render nothing).",
        ),
    }

    def execute(self, clip_a: Optional[str] = None, clip_b: Optional[str] = None, prompt: Optional[str] = None,
                size: Optional[str] = None, bridge_id: Optional[str] = None, action: Optional[str] = "status",
                loras: Optional[str] = None, text_encoder: Optional[str] = None, **kwargs) -> ToolResult:
        if is_mcp_transport(self):
            # The bridge and the render queue belong to the backend process.
            arguments = {"clip_a": clip_a, "clip_b": clip_b, "prompt": prompt, "size": size,
                         "bridge_id": bridge_id, "action": action, "loras": loras, "text_encoder": text_encoder}
            return run_tool_in_backend(self.name, {k: v for k, v in arguments.items() if v is not None})
        from backend.api.clip_bridge_api import start_bridge
        from backend.services import clip_bridge
        try:
            if not bridge_id and str(action or "").strip().lower() == "write":
                return self._write(clip_a, clip_b, prompt)
            if bridge_id:
                todo = str(action or "status").strip().lower()
                if todo not in BRIDGE_ACTIONS:
                    return ToolResult(success=False, error=f"with bridge_id, action is one of {', '.join(BRIDGE_ACTIONS)}")
                b = clip_bridge.stop(bridge_id) if todo == "stop" else clip_bridge.current(bridge_id)
            else:
                if not clip_a or not clip_b:
                    return ToolResult(success=False, error="clip_a and clip_b are both needed to start a bridge")
                from backend.services import video_adapter_choices as picks
                b = start_bridge({"clip_a": clip_a, "clip_b": clip_b, "prompt": prompt,
                                  "size": str(size).strip().lower() if size else None,
                                  picks.ADAPTERS_KEY: picks.adapters_from_refs(loras),
                                  picks.ENCODER_KEY: picks.encoder_from_ref(text_encoder)},
                                 mcp=is_mcp_caller(self))
        except clip_bridge.BridgeNeedsComfyUI as e:
            return ToolResult(success=False, error=str(e),
                              metadata={"error_code": e.missing.get("code"),
                                        "installable": bool(e.missing.get("installable"))})
        except (clip_bridge.BridgeError, ValueError) as e:
            return ToolResult(success=False, error=str(e))
        except Exception as e:  # noqa: BLE001
            logger.exception("bridge_clips failed")
            return ToolResult(success=False, error=str(e))
        return ToolResult(success=True, output=describe(self, b),
                          metadata={"bridge_id": b["id"], "status": b.get("status")})

    def _write(self, clip_a: Optional[str], clip_b: Optional[str], sentence: Optional[str]) -> ToolResult:
        from backend.api.clip_bridge_api import resolve_video
        from backend.services import bridge_writer
        if not clip_a or not clip_b:
            return ToolResult(success=False, error="clip_a and clip_b are both needed to write a bridge prompt")
        a, _, err = resolve_video(clip_a, mcp=is_mcp_caller(self))
        if err:
            return ToolResult(success=False, error=f"clip A: {err}")
        b, _, err = resolve_video(clip_b, mcp=is_mcp_caller(self))
        if err:
            return ToolResult(success=False, error=f"clip B: {err}")
        try:
            r = bridge_writer.write(a, b, sentence=sentence or "")
        except bridge_writer.BridgeWriteError as e:
            return ToolResult(success=False, error=str(e))
        written = r["prompts"][0]
        return ToolResult(success=True, output=(
            f"Written prompt (nothing rendered):\n{written}\n\nStart the bridge with this as prompt, edited if "
            f"needed: bridge_clips(clip_a=..., clip_b=..., prompt=...)."),
            metadata={"prompt": written, "rules": r.get("rules") or []})
