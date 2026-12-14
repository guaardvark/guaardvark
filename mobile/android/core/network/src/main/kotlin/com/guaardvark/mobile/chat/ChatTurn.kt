package com.guaardvark.mobile.chat

import com.guaardvark.mobile.net.PlanDto
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** The answer given on an approval card. */
enum class ApprovalAnswer { APPROVED, APPROVED_ALWAYS, REJECTED }

/** An approval card on a tool call (components/chat/approvalCards.js). */
data class ApprovalCard(
    val approvalId: String?,
    val requestId: String?,
    val consent: Boolean,
    val consentPrompt: String?,
    val consentImageUrl: String?,
    val warning: String?,
    val reasoning: String?,
    val answer: ApprovalAnswer? = null,
    /** chat:tool_approval_ignored: the server had no matching card (it timed out or was answered). */
    val ignored: String? = null,
)

data class ToolCallState(
    val tool: String,
    val params: JsonElement?,
    val reasoning: String? = null,
    val pending: Boolean = true,
    /** Created by an approval request before its chat:tool_call (the direct path asks first). */
    val awaitingCall: Boolean = false,
    val success: Boolean? = null,
    val output: String? = null,
    val error: String? = null,
    val durationMs: Double? = null,
    val outputChunks: String = "",
    val artifact: JsonElement? = null,
    val approval: ApprovalCard? = null,
) {
    val awaitingApproval: Boolean get() = approval != null && approval.answer == null && approval.ignored == null
}

data class MediaItem(val kind: MediaKind, val url: String, val alt: String?, val caption: String?)

data class AgentStep(val iteration: Int?, val label: String, val reasoning: String)

enum class TurnStatus { SENDING, THINKING, STREAMING, WAITING_APPROVAL, COMPLETE, ERROR, ABORTED }

/**
 * One assistant turn, live or from history. Live turns are built by [reduce]
 * from the stream; StreamingMessage.jsx's buildResult is the model for the
 * finished turn.
 */
data class ChatTurn(
    val requestId: String? = null,
    val messageId: Long? = null,
    val status: TurnStatus = TurnStatus.SENDING,
    val statusText: String? = null,
    val content: String = "",
    val reasoning: String = "",
    val toolCalls: List<ToolCallState> = emptyList(),
    val agentSteps: List<AgentStep> = emptyList(),
    val media: List<MediaItem> = emptyList(),
    val plan: PlanDto? = null,
    val planStepTitle: String? = null,
    val error: String? = null,
    val errorCode: String? = null,
    val truncated: Boolean = false,
    val synthesized: Boolean = false,
    val verified: Boolean? = null,
    val webSearchOffer: JsonElement? = null,
    val selfAnalysis: JsonObject? = null,
    /** The socket dropped while this turn streamed: text may have gaps until chat:complete. */
    val streamGap: Boolean = false,
) {
    val finished: Boolean get() = status in setOf(TurnStatus.COMPLETE, TurnStatus.ERROR, TurnStatus.ABORTED)
    val pendingApprovals: List<ToolCallState> get() = toolCalls.filter { it.awaitingApproval }
}

/** Applies one event of this turn's session to [turn]; events of other sessions are ignored by the caller. */
fun reduce(turn: ChatTurn, event: ChatEvent): ChatTurn = when (event) {
    is ChatEvent.Joined, is ChatEvent.PlanMode, is ChatEvent.PlanStepDone -> turn
    is ChatEvent.Thinking -> turn.copy(
        status = if (turn.pendingApprovals.isNotEmpty()) TurnStatus.WAITING_APPROVAL else TurnStatus.THINKING,
        statusText = event.status ?: event.iteration?.let { "Iteration $it…" },
        agentSteps = if (event.source == "agent_loop" && !event.reasoning.isNullOrEmpty()) {
            turn.agentSteps + AgentStep(event.iteration, event.status ?: "", event.reasoning)
        } else turn.agentSteps,
    )
    is ChatEvent.Reasoning -> when {
        event.done && event.text != null -> turn.copy(reasoning = event.text)
        event.delta != null -> turn.copy(reasoning = turn.reasoning + event.delta)
        else -> turn
    }
    is ChatEvent.Token -> turn.copy(
        status = TurnStatus.STREAMING,
        content = (if (event.reset) "" else turn.content) + event.content,
    )
    is ChatEvent.ToolCall -> turn.copy(toolCalls = applyToolCall(turn.toolCalls, event))
    is ChatEvent.ToolResult -> {
        val i = turn.toolCalls.indexOfLast { it.tool == event.tool && it.pending }
        if (i < 0) turn else turn.copy(
            toolCalls = turn.toolCalls.toMutableList().also {
                it[i] = it[i].copy(
                    pending = false, success = event.success, output = event.output, error = event.error,
                    durationMs = event.durationMs, artifact = event.artifact, awaitingCall = false,
                )
            },
            status = if (turn.status == TurnStatus.WAITING_APPROVAL) TurnStatus.THINKING else turn.status,
        )
    }
    is ChatEvent.ToolOutputChunk -> {
        val i = turn.toolCalls.indexOfLast { it.tool == event.tool && it.pending }
        if (i < 0) turn else turn.copy(
            toolCalls = turn.toolCalls.toMutableList().also { it[i] = it[i].copy(outputChunks = it[i].outputChunks + event.chunk) },
        )
    }
    is ChatEvent.ApprovalRequest -> turn.copy(
        toolCalls = applyApprovalRequest(turn.toolCalls, event),
        status = TurnStatus.WAITING_APPROVAL,
    )
    is ChatEvent.ApprovalIgnored -> turn.copy(
        toolCalls = turn.toolCalls.map { tc ->
            val a = tc.approval
            if (a != null && (event.approvalId == null || a.approvalId == event.approvalId)) {
                tc.copy(approval = a.copy(ignored = event.error))
            } else tc
        },
    )
    is ChatEvent.Media -> if (turn.media.any { it.url == event.url }) turn
    else turn.copy(media = turn.media + MediaItem(event.kind, event.url, event.alt, event.caption))
    is ChatEvent.Complete -> complete(turn, event.payload)
    is ChatEvent.Error -> turn.copy(status = TurnStatus.ERROR, error = event.error, errorCode = event.code)
    is ChatEvent.Aborted -> if (turn.finished) turn else turn.copy(status = TurnStatus.ABORTED)
    is ChatEvent.MessageSaved -> if (event.role == "assistant" && (event.requestId == null || event.requestId == turn.requestId)) {
        turn.copy(messageId = event.messageId)
    } else turn
    is ChatEvent.PlanStep -> turn.copy(planStepTitle = event.title)
    is ChatEvent.PlanUpdate -> turn.copy(plan = event.plan)
}

/**
 * chat:complete is authoritative: its response replaces whatever streamed, so
 * tokens lost during a reconnect leave no gap and none are repeated (the web
 * UI's buildResult does the same).
 */
fun complete(turn: ChatTurn, p: CompletePayload): ChatTurn {
    val images = p.generatedImages.mapNotNull { img ->
        val url = (img["url"] as? JsonPrimitive)?.contentOrNull ?: return@mapNotNull null
        // generated_images carries every kind of media a turn made; "type" says which (an older machine sends none).
        val kind = when ((img["type"] as? JsonPrimitive)?.contentOrNull) {
            "video" -> MediaKind.VIDEO
            "audio" -> MediaKind.AUDIO
            else -> MediaKind.IMAGE
        }
        MediaItem(kind, url, (img["alt"] as? JsonPrimitive)?.contentOrNull, (img["caption"] as? JsonPrimitive)?.contentOrNull)
    }
    val tools = if (turn.toolCalls.isEmpty()) stepsToToolCalls(p.steps) else turn.toolCalls
    return turn.copy(
        status = if (p.aborted) TurnStatus.ABORTED else TurnStatus.COMPLETE,
        requestId = p.requestId ?: turn.requestId,
        content = p.response.ifEmpty { turn.content },
        reasoning = p.thinking?.takeIf { it.isNotEmpty() } ?: turn.reasoning,
        toolCalls = tools.map { if (it.pending && it.approval?.answer == null) it.copy(pending = false) else it },
        media = (turn.media + images).distinctBy { it.url },
        plan = p.plan ?: turn.plan,
        truncated = p.truncated,
        synthesized = p.synthesized,
        verified = p.verified,
        webSearchOffer = p.webSearchOffer,
        selfAnalysis = p.selfAnalysis,
        statusText = null,
        streamGap = false,
    )
}

fun stepsToToolCalls(steps: List<com.guaardvark.mobile.net.StepDto>): List<ToolCallState> = steps.flatMap { step ->
    step.toolCalls.map { c ->
        ToolCallState(
            tool = c.toolName ?: c.name ?: "?", params = c.params, pending = false,
            success = c.success, output = c.outputPreview.takeIf { c.success != false },
            error = c.outputPreview.takeIf { c.success == false }, durationMs = c.durationMs, artifact = c.artifact,
        )
    }
}

/** approvalCards.js:applyToolCall: fills the card an approval request already made, else adds one. */
private fun applyToolCall(prev: List<ToolCallState>, e: ChatEvent.ToolCall): List<ToolCallState> {
    val i = prev.indexOfLast { it.awaitingCall && it.tool == e.tool }
    if (i >= 0) {
        return prev.toMutableList().also {
            it[i] = it[i].copy(params = e.params ?: it[i].params, reasoning = e.reasoning, awaitingCall = false)
        }
    }
    return prev + ToolCallState(tool = e.tool, params = e.params, reasoning = e.reasoning)
}

/** approvalCards.js:applyApprovalRequest: marks the pending cards it names, creating any it lacks. */
private fun applyApprovalRequest(prev: List<ToolCallState>, e: ChatEvent.ApprovalRequest): List<ToolCallState> {
    val wanted = e.tools.toSet()
    val covered = mutableSetOf<String>()
    fun card(tool: String): ApprovalCard {
        val d = e.details.firstOrNull { it.tool == tool }
        return ApprovalCard(
            approvalId = e.approvalId, requestId = e.requestId,
            consent = e.consent || d?.consent == true,
            consentPrompt = d?.approvalPrompt, consentImageUrl = d?.referenceImageUrl,
            warning = d?.warning, reasoning = d?.reasoning,
        )
    }
    val next = prev.map { tc ->
        if (tc.pending && tc.tool in wanted && tc.tool !in covered) {
            covered += tc.tool
            val d = e.details.firstOrNull { it.tool == tc.tool }
            tc.copy(approval = card(tc.tool), params = d?.params ?: tc.params)
        } else tc
    }.toMutableList()
    for (tool in e.tools) {
        if (tool in covered) continue
        covered += tool
        next += ToolCallState(tool = tool, params = e.details.firstOrNull { it.tool == tool }?.params, awaitingCall = true, approval = card(tool))
    }
    return next
}

/**
 * Marks the card answered, so it cannot be answered twice. One chat:tool_approval_request
 * covers every tool it names with one approval_id, so the answer closes all of them.
 */
fun answer(turn: ChatTurn, approvalId: String?, answer: ApprovalAnswer): ChatTurn = turn.copy(
    toolCalls = turn.toolCalls.map { tc ->
        val a = tc.approval
        if (a != null && a.answer == null && a.approvalId == approvalId) tc.copy(approval = a.copy(answer = answer)) else tc
    },
)
