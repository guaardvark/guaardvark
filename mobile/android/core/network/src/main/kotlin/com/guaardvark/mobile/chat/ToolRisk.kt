package com.guaardvark.mobile.chat

import org.json.JSONArray
import org.json.JSONObject

/**
 * Which approval answers need the phone's owner to prove it is them
 * (BiometricPrompt, strong biometric or device credential) before they go out.
 */
object ToolRisk {
    /**
     * Tools that run a program, a command or code, or change Guaardvark's own code:
     * backend/tools (execute_python, execute_javascript, system_command,
     * browser_execute_js, edit_code, mcp_execute), the same calls auth_guard keeps
     * behind RUNS_CODE_PATHS when made directly, plus launch_swarm, which starts
     * coding agents.
     */
    val RUNS_CODE = setOf(
        "execute_python", "execute_javascript", "system_command", "browser_execute_js", "edit_code", "mcp_execute",
        "launch_swarm",
    )

    /**
     * True for a tool that runs code, a card the web UI marks with a warning
     * (always_ask_reason), and any "always" grant, which lasts beyond this chat.
     * Declining never needs it.
     */
    fun needsStrongAuth(tool: String, card: ApprovalCard, answer: ApprovalAnswer): Boolean =
        answer != ApprovalAnswer.REJECTED &&
            (tool in RUNS_CODE || !card.warning.isNullOrBlank() || answer == ApprovalAnswer.APPROVED_ALWAYS)

    /** The calls sharing [card]'s approval_id: one answer decides all of them. */
    fun batch(calls: List<ToolCallState>, card: ApprovalCard): List<ToolCallState> =
        calls.filter { it.approval != null && it.approval.approvalId == card.approvalId }

    /**
     * [needsStrongAuth] across everything the answer decides. The engine applies a
     * yes to the whole batch, whichever card was tapped, so a harmless tool's card
     * must not carry a code-running neighbour past the check.
     */
    fun batchNeedsStrongAuth(calls: List<ToolCallState>, tool: String, card: ApprovalCard, answer: ApprovalAnswer): Boolean =
        needsStrongAuth(tool, card, answer) ||
            batch(calls, card).any { needsStrongAuth(it.tool, it.approval ?: card, answer) }
}

/**
 * The chat:tool_approval_response packet (backend/socketio_events.py:
 * handle_tool_approval_response). It names the card by approval_id and
 * request_id; "always" also names the tool, as ToolCallCard sends it.
 */
fun approvalResponse(sessionId: String, card: ApprovalCard, tool: String, answer: ApprovalAnswer): JSONObject =
    JSONObject().apply {
        put("session_id", sessionId)
        put("approved", answer != ApprovalAnswer.REJECTED)
        put("approval_scope", if (answer == ApprovalAnswer.APPROVED_ALWAYS) "always" else "once")
        if (answer == ApprovalAnswer.APPROVED_ALWAYS) put("tools", JSONArray().put(tool))
        card.approvalId?.let { put("approval_id", it) }
        card.requestId?.let { put("request_id", it) }
    }
