package com.guaardvark.mobile.chat

import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.PlanDto
import com.guaardvark.mobile.net.StepDto
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * One event of the chat stream, as the backend emits it (API_CONTRACT.md 3.2,
 * the emit_fn calls in backend/services/unified_chat_engine.py, agent_brain.py,
 * plan_executor.py and backend/socketio_events.py), and as the web UI reads it
 * (components/chat/StreamingMessage.jsx, pages/ChatPage.jsx).
 */
sealed interface ChatEvent {
    val sessionId: String?

    data class Joined(override val sessionId: String?) : ChatEvent
    /** [kind] "outcome" with [outcome] is the agent's word on a finished iteration; it carries no [status]. */
    data class Thinking(
        override val sessionId: String?, val status: String?, val iteration: Int?, val source: String?, val reasoning: String?,
        val kind: String? = null, val outcome: String? = null,
    ) : ChatEvent
    /** A batch of model reasoning, or the full text once the call is done. */
    data class Reasoning(override val sessionId: String?, val delta: String?, val done: Boolean, val text: String?) : ChatEvent
    /** A delta of the reply; [reset] means what streamed so far was reasoning and is dropped. */
    data class Token(override val sessionId: String?, val content: String, val reset: Boolean) : ChatEvent
    data class ToolCall(override val sessionId: String?, val tool: String, val params: JsonElement?, val reasoning: String?) : ChatEvent
    data class ToolResult(
        override val sessionId: String?, val tool: String, val success: Boolean?, val output: String?,
        val error: String?, val durationMs: Double?, val artifact: JsonElement?,
        /** The whole result as sent: card, undo, verification, self_edit and network_access ride here when a tool has them. */
        val result: JsonObject? = null,
    ) : ChatEvent
    data class ToolOutputChunk(override val sessionId: String?, val tool: String, val chunk: String) : ChatEvent
    data class ApprovalRequest(
        override val sessionId: String?, val tools: List<String>, val details: List<ApprovalDetail>,
        val availableScopes: List<String>, val requestId: String?, val approvalId: String?, val consent: Boolean,
    ) : ChatEvent
    /** backend/socketio_events.py:handle_tool_approval_response: no card matching the answer is waiting. */
    data class ApprovalIgnored(override val sessionId: String?, val approvalId: String?, val error: String) : ChatEvent
    data class Media(override val sessionId: String?, val kind: MediaKind, val url: String, val alt: String?, val caption: String?) : ChatEvent
    data class Complete(override val sessionId: String?, val payload: CompletePayload) : ChatEvent
    data class Error(override val sessionId: String?, val error: String, val code: String?) : ChatEvent
    data class Aborted(override val sessionId: String?) : ChatEvent
    data class MessageSaved(
        override val sessionId: String?, val requestId: String?, val messageId: Long?, val role: String?,
        /** What the turn's context held, when the machine reports it. */
        val contextUsed: JsonElement? = null,
    ) : ChatEvent
    data class PlanMode(override val sessionId: String?, val on: Boolean) : ChatEvent
    data class PlanStep(override val sessionId: String?, val planId: String?, val index: Int?, val title: String?) : ChatEvent
    data class PlanUpdate(override val sessionId: String?, val plan: PlanDto) : ChatEvent
    /** One step of an approved plan finished; carries that step's reply like chat:complete. */
    data class PlanStepDone(override val sessionId: String?, val payload: CompletePayload) : ChatEvent

    companion object {
        /** Every event name [parse] reads; the socket listens to each. */
        val NAMES = listOf(
            "chat:joined", "chat:thinking", "chat:reasoning", "chat:token", "chat:tool_call", "chat:tool_result",
            "chat:tool_output_chunk", "chat:tool_approval_request", "chat:tool_approval_ignored", "chat:image",
            "chat:video", "chat:audio", "chat:complete", "chat:error", "chat:aborted", "chat:message_saved",
            "chat:plan_mode", "chat:plan_step", "chat:plan_update", "chat:plan_step_done",
        )

        /** Reads one event; null for a payload this app cannot read (it is skipped, not guessed). */
        fun parse(name: String, json: String): ChatEvent? = runCatching {
            val o = GxJson.parseToJsonElement(json) as? JsonObject ?: return null
            val sid = o.str("session_id")
            when (name) {
                "chat:joined" -> Joined(sid)
                "chat:thinking" -> Thinking(sid, o.str("status"), o.int("iteration"), o.str("source"), o.str("reasoning"), o.str("kind"), o.text("outcome"))
                "chat:reasoning" -> Reasoning(sid, o.str("delta"), o.bool("done") == true, o.str("text"))
                "chat:token" -> Token(sid, o.str("content") ?: "", o.bool("reset") == true)
                "chat:tool_call" -> ToolCall(sid, o.str("tool") ?: "?", o["params"] ?: o["arguments"] ?: o["args"], o.str("reasoning"))
                "chat:tool_result" -> {
                    val r = o["result"] as? JsonObject
                    ToolResult(sid, o.str("tool") ?: "?", r?.bool("success"), r?.text("output"), r?.text("error"),
                        o.num("duration_ms"), r?.get("artifact")?.takeUnless { it is JsonNull }, r)
                }
                "chat:tool_output_chunk" -> ToolOutputChunk(sid, o.str("tool") ?: "?", o.str("chunk") ?: "")
                "chat:tool_approval_request" -> ApprovalRequest(
                    sid,
                    o.strings("tools"),
                    (o["tool_details"] as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(ApprovalDetail::from) }.orEmpty(),
                    o.strings("available_scopes"),
                    o.str("request_id"), o.str("approval_id"),
                    truthy(o["consent"]),
                )
                "chat:tool_approval_ignored" -> ApprovalIgnored(sid, o.str("approval_id"), o.str("error") ?: "")
                "chat:image" -> Media(sid, MediaKind.IMAGE, o.str("image_url") ?: return null, o.str("alt"), o.str("caption"))
                "chat:video" -> Media(sid, MediaKind.VIDEO, o.str("video_url") ?: return null, o.str("alt"), o.str("caption"))
                "chat:audio" -> Media(sid, MediaKind.AUDIO, o.str("audio_url") ?: return null, o.str("alt"), o.str("caption"))
                "chat:complete" -> Complete(sid, CompletePayload.from(o))
                "chat:error" -> Error(sid, o.str("error") ?: o.str("message") ?: "", o.str("code"))
                "chat:aborted" -> Aborted(sid)
                "chat:message_saved" -> MessageSaved(sid, o.str("request_id"), o.num("message_id")?.toLong(), o.str("role"), o["context_used"]?.takeUnless { it is JsonNull })
                "chat:plan_mode" -> PlanMode(sid, o.bool("plan_mode") == true)
                "chat:plan_step" -> PlanStep(sid, o.str("plan_id"), o.int("index"), o.str("title"))
                "chat:plan_update" -> PlanUpdate(sid, GxJson.decodeFromJsonElement(o["plan"] ?: return null))
                "chat:plan_step_done" -> PlanStepDone(sid, CompletePayload.from(o))
                else -> null
            }
        }.getOrNull()
    }
}

enum class MediaKind { IMAGE, VIDEO, AUDIO }

/** One tool of an approval card (unified_chat_engine.py:_approval_detail). */
data class ApprovalDetail(
    val tool: String,
    val params: JsonElement?,
    val reasoning: String?,
    /** always_ask_reason: why this call asks even when approved ahead of time. */
    val warning: String?,
    val consent: Boolean,
    val approvalPrompt: String?,
    val referenceImageUrl: String?,
) {
    companion object {
        fun from(o: JsonObject) = ApprovalDetail(
            tool = o.str("tool") ?: "?",
            params = o["params"],
            reasoning = o.str("reasoning"),
            warning = o.str("warning"),
            consent = truthy(o["consent"]) || truthy((o["params"] as? JsonObject)?.get("consent")),
            approvalPrompt = o.str("approval_prompt") ?: o.str("prompt") ?: o.str("scene_prompt"),
            referenceImageUrl = o.str("reference_image_url") ?: o.str("image_url"),
        )
    }
}

/** The fields of chat:complete (and chat:plan_step_done) the chat shows. */
data class CompletePayload(
    val response: String,
    val requestId: String?,
    val steps: List<StepDto>,
    val generatedImages: List<JsonObject>,
    val thinking: String?,
    val truncated: Boolean,
    val synthesized: Boolean,
    val verified: Boolean?,
    val aborted: Boolean,
    val webSearchOffer: JsonElement?,
    val plan: PlanDto?,
    val findings: String?,
    val selfAnalysis: JsonObject?,
    val tokenUsage: JsonObject?,
    val iterations: Int?,
    /**
     * Media still rendering when the turn ended: {batch_id, type, caption, studio_url} each. The
     * finished files come later on chat:media_ready, which this app does not listen for yet.
     */
    val pendingMedia: List<JsonObject> = emptyList(),
) {
    companion object {
        fun from(o: JsonObject): CompletePayload {
            val steps = (o["steps"] as? JsonArray)?.mapNotNull {
                runCatching { GxJson.decodeFromJsonElement<StepDto>(it) }.getOrNull()
            }.orEmpty()
            return CompletePayload(
                response = o.str("response") ?: "",
                requestId = o.str("request_id"),
                steps = steps,
                generatedImages = (o["generated_images"] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty(),
                thinking = o.str("thinking"),
                truncated = o.bool("truncated") == true,
                synthesized = o.bool("synthesized") == true || steps.any { it.synthesized },
                verified = o.bool("verified"),
                aborted = o.bool("aborted") == true,
                webSearchOffer = o["web_search_offer"]?.takeUnless { it is JsonNull },
                plan = (o["plan"] as? JsonObject)?.let { runCatching { GxJson.decodeFromJsonElement<PlanDto>(it) }.getOrNull() },
                findings = o.str("findings"),
                selfAnalysis = o["self_analysis"] as? JsonObject,
                tokenUsage = o["token_usage"] as? JsonObject,
                iterations = o.int("iterations"),
                pendingMedia = (o["pending_media"] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty(),
            )
        }
    }
}

internal fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull
internal fun JsonObject.int(key: String): Int? = (this[key] as? JsonPrimitive)?.intOrNull
internal fun JsonObject.num(key: String): Double? = (this[key] as? JsonPrimitive)?.doubleOrNull
internal fun JsonObject.bool(key: String): Boolean? = (this[key] as? JsonPrimitive)?.booleanOrNull
internal fun JsonObject.strings(key: String): List<String> =
    (this[key] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()

/** A string field, or the JSON text of a structured one (tool outputs can be objects). */
internal fun JsonObject.text(key: String): String? = when (val v = this[key]) {
    null, is JsonNull -> null
    is JsonPrimitive -> v.contentOrNull
    else -> v.toString()
}

/** components/chat/consentApproval.js:truthyFlag */
internal fun truthy(v: JsonElement?): Boolean {
    val p = v as? JsonPrimitive ?: return false
    return p.booleanOrNull == true || p.contentOrNull in setOf("true", "True", "1", "yes", "YES")
}
