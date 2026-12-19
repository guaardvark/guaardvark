"""Tools only an outside agent is offered, and only when the person switched them on.

ask_guaardvark lets an MCP client talk to Guaardvark's own chat: the turn runs
in the backend exactly as one typed in the Studio (POST /api/chat/unified with
``wait``), so it has the person's documents, memory and tools. It is offered
when Settings -> Outside agents -> chat is on (``server.outside_agents.chat``
in mcp.json) and only inside the MCP server process: Guaardvark's own chat is
never offered a tool that asks itself.
"""

import logging
import uuid
from typing import Any, Dict, List, Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult

logger = logging.getLogger(__name__)

SESSION_PREFIX = "mcp-"
DEFAULT_WAIT_S = 90
MAX_WAIT_S = 100
MAX_MESSAGE_CHARS = 20000
# The history route returns the oldest rows first, so ask for more than a conversation holds.
HISTORY_ROWS = 100000
OFF_MESSAGE = ("Chat with outside agents is switched off on this Guaardvark. Its owner turns it on in "
               "Settings, under Outside agents.")


def chat_switch_on() -> bool:
    from backend.mcp.config import outside_agents

    return outside_agents()["chat"]


def _last_reply(messages: List[Dict[str, Any]]) -> Optional[str]:
    """The newest assistant message of a history, or None when the last word is the caller's."""
    for row in reversed(messages or []):
        role = str(row.get("role") or "").lower()
        if role == "assistant":
            text = str(row.get("content") or "").strip()
            return text or None
        if role == "user":
            return None
    return None


class AskGuaardvarkTool(BaseTool):
    name = "ask_guaardvark"
    read_only = False
    destructive = False
    idempotent = False
    open_world = False
    chat_summary = "Send a message to Guaardvark's own chat and return its reply."
    description = (
        "Talk to Guaardvark's own chat, the assistant the owner uses in the Studio: it answers with "
        "their indexed documents, memory, rules and its own tools, on the local chat model. Use it "
        "to ask a question that needs what Guaardvark knows, or to hold a conversation: pass the "
        "session_id a call returned to continue it. Returns the reply and the session_id. The turn "
        "is saved in the owner's chat history like any other. A reply can take a minute or more; "
        "when it is not ready within wait_seconds the answer says so, and calling again with the "
        "same session_id and no message reads it once written (a new message would stop the turn "
        "that is still running). Tools that ask the owner to approve are declined in these turns, "
        "since no one is at the approval card. Offered only when the owner switched chat on for "
        "outside agents in Settings; needs the Guaardvark backend running."
    )
    parameters = {
        "message": ToolParameter(
            name="message", type="string", required=False,
            description=(f"What to say, up to {MAX_MESSAGE_CHARS} characters. Leave it out, with a "
                         "session_id, to read the reply of a turn that was still being written."),
        ),
        "session_id": ToolParameter(
            name="session_id", type="string", required=False,
            description=("The conversation to continue: the session_id an earlier call returned. "
                         "Leave it out to start a new conversation."),
        ),
        "wait_seconds": ToolParameter(
            name="wait_seconds", type="int", required=False, default=DEFAULT_WAIT_S,
            description=(f"How long to wait for the reply, 5 to {MAX_WAIT_S} seconds "
                         f"(default {DEFAULT_WAIT_S})."),
        ),
    }

    def offered(self) -> bool:
        from backend.utils.backend_http import in_mcp_process

        return in_mcp_process() and chat_switch_on()

    def execute(self, message: Optional[str] = None, session_id: Optional[str] = None,
                wait_seconds: Any = None, **kwargs) -> ToolResult:
        from backend.utils.backend_http import BackendError, in_mcp_process, request_json

        if not in_mcp_process():
            return ToolResult(success=False, error="ask_guaardvark is for outside agents connected over MCP.")
        if not chat_switch_on():
            return ToolResult(success=False, error=OFF_MESSAGE)
        text = str(message or "").strip()
        session = str(session_id or "").strip()
        if len(text) > MAX_MESSAGE_CHARS:
            return ToolResult(success=False, error=f"message is {len(text)} characters; the limit is {MAX_MESSAGE_CHARS}.")
        if not text and not session:
            return ToolResult(success=False, error="Give a message, or a session_id to read its latest reply.")
        try:
            wait = max(5, min(int(wait_seconds if wait_seconds is not None else DEFAULT_WAIT_S), MAX_WAIT_S))
        except (TypeError, ValueError):
            return ToolResult(success=False, error="wait_seconds must be a whole number of seconds.")

        if not text:
            return self._read(session)

        session = session or f"{SESSION_PREFIX}{uuid.uuid4().hex[:16]}"
        try:
            body = request_json(
                "POST", "/api/chat/unified",
                payload={"session_id": session, "message": text, "wait": True, "wait_timeout": wait},
                read_timeout=wait + 15,
            ).body or {}
        except BackendError as e:
            answer = e.body if isinstance(e.body, dict) else {}
            if answer.get("still_running"):
                return ToolResult(
                    success=True,
                    output=(f"Guaardvark is still writing its reply (session_id {session}). Call ask_guaardvark "
                            "again with this session_id and no message to read it."),
                    metadata={"session_id": session, "still_running": True},
                )
            return ToolResult(success=False, error=str(answer.get("error") or e),
                              metadata={"session_id": session, "backend_error": e.kind})
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        reply = str(data.get("response") or "").strip()
        if not reply:
            return ToolResult(success=False, error="Guaardvark answered without any text.",
                              metadata={"session_id": session})
        declined = data.get("approval_declined") or []
        note = (f"\n\n({len(declined)} tool call(s) needed the owner's approval and were declined.)"
                if declined else "")
        return ToolResult(success=True, output=f"{reply}{note}\n\n(session_id {session})",
                          metadata={"session_id": session, "still_running": False})

    def _read(self, session: str) -> ToolResult:
        from backend.utils.backend_http import BackendError, request_json

        try:
            body = request_json("GET", f"/api/chat/unified/{session}/history", params={"limit": HISTORY_ROWS}).body or {}
        except BackendError as e:
            return ToolResult(success=False, error=str(e), metadata={"session_id": session, "backend_error": e.kind})
        messages = body.get("messages") if isinstance(body.get("messages"), list) else []
        if not messages:
            return ToolResult(success=False, error=f"No conversation has the session_id {session}.")
        reply = _last_reply(messages)
        if reply is None:
            return ToolResult(
                success=True,
                output=f"No reply yet (session_id {session}). Call again in a little while.",
                metadata={"session_id": session, "still_running": True},
            )
        return ToolResult(success=True, output=f"{reply}\n\n(session_id {session})",
                          metadata={"session_id": session, "still_running": False})
