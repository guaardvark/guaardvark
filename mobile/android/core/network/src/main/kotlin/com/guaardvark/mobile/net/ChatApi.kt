package com.guaardvark.mobile.net

import com.guaardvark.mobile.chat.ChatEvent
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.MultipartBody
import okhttp3.RequestBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query

/** The routes the native chat uses, each naming the backend function that answers it. */
interface ChatApi {
    /** backend/api/enhanced_chat_api.py:list_chat_sessions */
    @GET("api/enhanced-chat/sessions")
    suspend fun sessions(@Query("limit") limit: Int = 50, @Query("offset") offset: Int = 0): Response<SessionsDto>

    /** backend/api/enhanced_chat_api.py:delete_chat_session */
    @DELETE("api/enhanced-chat/sessions/{id}")
    suspend fun deleteSession(@Path("id") id: String): Response<JsonObject>

    /** backend/api/enhanced_chat_api.py:get_chat_history */
    @GET("api/enhanced-chat/{id}/history")
    suspend fun history(@Path("id") id: String, @Query("limit") limit: Int = 100, @Query("before_id") beforeId: String? = null): Response<HistoryDto>

    /** backend/api/unified_chat_api.py:unified_chat; the reply streams over the socket. */
    @POST("api/chat/unified")
    suspend fun send(@Body body: SendBody): Response<SendAck>

    /** backend/api/unified_chat_api.py:abort_chat */
    @POST("api/chat/unified/{id}/abort")
    suspend fun abort(@Path("id") id: String): Response<JsonObject>

    /** backend/api/agent_control_api.py:kill, what the web UI's Stop also calls. */
    @POST("api/agent-control/kill")
    suspend fun killAgent(): Response<JsonObject>

    /** backend/api/unified_chat_api.py:chat_config */
    @GET("api/chat/config")
    suspend fun config(): Response<Envelope<ChatConfigDto>>

    /** backend/api/model_api.py:list_models (refresh=true, as Settings asks) */
    @GET("api/model/list")
    suspend fun models(@Query("refresh") refresh: Boolean = true): Response<Envelope<ModelListDto>>

    /** backend/api/model_api.py:get_current_model */
    @GET("api/model/")
    suspend fun currentModel(): Response<Envelope<CurrentModelDto>>

    /** backend/api/model_api.py:set_current_model; 202, then model_switch socket events. */
    @POST("api/model/set")
    suspend fun setModel(@Body body: SetModelBody): Response<JsonObject>

    /** backend/api/gpu_orchestrator_api.py:gpu_intent */
    @POST("api/gpu/memory/intent")
    suspend fun gpuIntent(@Body body: GpuIntentBody): Response<JsonObject>

    /** backend/api/unified_chat_api.py:pending_approvals */
    @GET("api/chat/pending-approvals")
    suspend fun pendingApprovals(@Query("session_id") sessionId: String): Response<PendingApprovalsDto>

    /** backend/api/chat_sessions_api.py:get_session_mode */
    @GET("api/chat-sessions/{id}/mode")
    suspend fun sessionMode(@Path("id") id: String): Response<SessionModeDto>

    /** backend/api/chat_sessions_api.py:set_plan_mode */
    @PATCH("api/chat-sessions/{id}/plan-mode")
    suspend fun setPlanMode(@Path("id") id: String, @Body body: PlanModeBody): Response<SessionModeDto>

    /** backend/api/chat_plans_api.py:get_plan */
    @GET("api/chat/plans/{id}")
    suspend fun plan(@Path("id") id: String): Response<PlanEnvelope>

    /** backend/api/chat_plans_api.py:approve_plan; mode "ask" or "allow_plan_tools". */
    @POST("api/chat/plans/{id}/approve")
    suspend fun approvePlan(@Path("id") id: String, @Body body: ApprovePlanBody): Response<JsonObject>

    /** backend/api/chat_plans_api.py:reject_plan */
    @POST("api/chat/plans/{id}/reject")
    suspend fun rejectPlan(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/chat_plans_api.py:continue_plan; action "retry" or "skip". */
    @POST("api/chat/plans/{id}/continue")
    suspend fun continuePlan(@Path("id") id: String, @Body body: ContinuePlanBody): Response<JsonObject>

    /** backend/api/chat_plans_api.py:replan */
    @POST("api/chat/plans/{id}/replan")
    suspend fun replan(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/chat_plans_api.py:edit_plan; answers with the new revision. */
    @POST("api/chat/plans/{id}/edit")
    suspend fun editPlan(@Path("id") id: String, @Body body: EditPlanBody): Response<PlanEnvelope>

    /** backend/api/docs_api.py:upload_document, as utils/chatDocumentUpload.js uploads chat documents. */
    @Multipart
    @POST("api/docs/upload")
    suspend fun upload(
        @Part file: MultipartBody.Part,
        @Part("tags") tags: RequestBody,
        @Part("metadata") metadata: RequestBody,
    ): Response<JsonObject>

    /** backend/api/docs_api.py:manage_document (index_status, error_message) */
    @GET("api/docs/{id}")
    suspend fun document(@Path("id") id: Int): Response<JsonObject>
}

/** backend/utils/response_utils.py:make_response: {success, message, data}. */
@Serializable
data class Envelope<T>(val success: Boolean = true, val message: String? = null, val data: T? = null)

@Serializable
data class SessionsDto(val sessions: List<SessionDto> = emptyList(), val total: Int = 0)

@Serializable
data class SessionDto(
    @SerialName("session_id") val sessionId: String,
    @SerialName("project_id") val projectId: Int? = null,
    val mode: String = "chat",
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("last_activity") val lastActivity: String? = null,
    @SerialName("message_count") val messageCount: Int = 0,
    val preview: String = "",
    @SerialName("response_preview") val responsePreview: String = "",
)

@Serializable
data class HistoryDto(
    val messages: List<HistoryMessageDto> = emptyList(),
    @SerialName("has_more") val hasMore: Boolean = false,
    @SerialName("total_count") val totalCount: Int = 0,
)

/**
 * One saved message. backend/api/enhanced_chat_api.py:get_chat_history flattens
 * a few extra_data fields (generatedImages, imageUrl(s), web_search_offer,
 * messageType) and keeps tool steps as toolCalls; the rest stays in extra_data.
 */
@Serializable
data class HistoryMessageDto(
    val id: String,
    @SerialName("message_id") val messageId: Long? = null,
    val role: String,
    val content: String = "",
    val timestamp: String? = null,
    val toolCalls: List<StepDto>? = null,
    val generatedImages: List<JsonObject>? = null,
    val imageUrl: String? = null,
    val imageUrls: List<String>? = null,
    val messageType: String? = null,
    @SerialName("web_search_offer") val webSearchOffer: JsonElement? = null,
    @SerialName("extra_data") val extraData: JsonObject? = null,
)

/** A loop iteration: {iteration, thoughts, tool_calls: [...]}, in chat:complete's steps and in history. */
@Serializable
data class StepDto(
    val iteration: Int? = null,
    val thoughts: String? = null,
    @SerialName("tool_calls") val toolCalls: List<StepCallDto> = emptyList(),
    val synthesized: Boolean = false,
)

@Serializable
data class StepCallDto(
    @SerialName("tool_name") val toolName: String? = null,
    val name: String? = null,
    val params: JsonElement? = null,
    val success: Boolean? = null,
    @SerialName("duration_ms") val durationMs: Double? = null,
    @SerialName("output_preview") val outputPreview: String? = null,
    val artifact: JsonElement? = null,
)

/** The body ChatPage sends (api/unifiedChatService.js:sendMessage). */
@Serializable
data class SendBody(
    @SerialName("session_id") val sessionId: String,
    val message: String,
    val options: JsonObject = JsonObject(emptyMap()),
    @SerialName("project_id") val projectId: Int? = null,
    @SerialName("is_voice_message") val isVoiceMessage: Boolean = false,
    /** One picture as base64; several go in [images], never both. */
    val image: String? = null,
    val images: List<String>? = null,
)

@Serializable
data class SendAck(
    val success: Boolean = false,
    @SerialName("request_id") val requestId: String? = null,
    @SerialName("session_id") val sessionId: String? = null,
    val error: String? = null,
)

@Serializable
data class ChatConfigDto(@SerialName("attachment_max_bytes") val attachmentMaxBytes: Long? = null)

@Serializable
data class ModelListDto(
    val models: List<ModelDto> = emptyList(),
    @SerialName("ollama_offline") val ollamaOffline: Boolean = false,
)

@Serializable
data class ModelDto(val name: String, val size: Long? = null)

@Serializable
data class CurrentModelDto(val model: String? = null)

@Serializable
data class SetModelBody(val model: String)

@Serializable
data class GpuIntentBody(val route: String)

@Serializable
data class PendingApprovalsDto(val pending: List<JsonObject> = emptyList())

/**
 * A chat's tool approval cards still waiting on the machine (the route answers for one
 * session and refuses a call without it). The socket sends a card once, so
 * this is how a chat that reconnects finds one. A machine older than the route has
 * none to offer.
 */
suspend fun GxClient.pendingApprovals(sessionId: String): List<ChatEvent.ApprovalRequest> =
    try {
        on(chat, "/api/chat/pending-approvals") { pendingApprovals(sessionId) }.pending
            .mapNotNull { ChatEvent.parse("chat:tool_approval_request", it.toString()) as? ChatEvent.ApprovalRequest }
    } catch (_: GxError.NotFound) {
        emptyList()
    }

/**
 * The chat models, asking the machine to bring its model service back if it reports
 * it offline. The web UI announces every page it opens (hooks/useGpuIntent.js), which
 * is what swaps Ollama back in after an image or video page; the app announces /chat
 * only when chat could not work otherwise. backend/services/plugin_bridge.py keeps the
 * rules: a service switched off on the Plugins page stays off, and an active video
 * render is not stopped for it.
 */
suspend fun GxClient.chatModels(): ModelListDto? {
    val list = on(chat, "/api/model/list") { models() }.data
    if (list?.ollamaOffline != true) return list
    runCatching { on(chat, "/api/gpu/memory/intent") { gpuIntent(GpuIntentBody("/chat")) } }
    return on(chat, "/api/model/list") { models() }.data
}

@Serializable
data class SessionModeDto(
    val success: Boolean = true,
    val mode: String = "chat",
    @SerialName("plan_mode") val planMode: Boolean = false,
    @SerialName("plan_mode_available") val planModeAvailable: Boolean = false,
    @SerialName("plan_mode_reason") val planModeReason: String? = null,
)

@Serializable
data class PlanModeBody(val on: Boolean)

@Serializable
data class PlanEnvelope(val success: Boolean = true, val plan: PlanDto? = null, val error: String? = null)

/** backend/models.py:ChatPlan.to_dict */
@Serializable
data class PlanDto(
    val id: String,
    @SerialName("session_id") val sessionId: String? = null,
    val revision: Int = 1,
    val status: String = "awaiting_approval",
    @SerialName("paused_reason") val pausedReason: String? = null,
    val objective: String? = null,
    val goal: String? = null,
    val steps: List<PlanStepDto> = emptyList(),
    val checks: List<String> = emptyList(),
    val risks: List<String> = emptyList(),
    val questions: List<String> = emptyList(),
    val warnings: List<String> = emptyList(),
    val markdown: String? = null,
    @SerialName("approval_mode") val approvalMode: String? = null,
) {
    /** Every tool the steps name, as PlanCard lists them for "approve and allow". */
    val tools: List<String> get() = steps.flatMap { it.tools }.distinct()
}

@Serializable
data class PlanStepDto(
    val index: Int = 0,
    val title: String = "",
    val action: String = "",
    val kind: String = "other",
    val tools: List<String> = emptyList(),
    val status: String = "pending",
    val error: String? = null,
)

@Serializable
data class ApprovePlanBody(val mode: String, val revision: Int)

@Serializable
data class ContinuePlanBody(val action: String)

@Serializable
data class EditPlanBody(val revision: Int, val goal: String, val steps: List<EditStep>)

@Serializable
data class EditStep(val title: String, val action: String, val kind: String, val tools: List<String> = emptyList())

/** Step kinds the backend knows (backend/services/plan_mode_data.py STEP_KINDS), as PlanCard offers them. */
val PLAN_STEP_KINDS = listOf("write", "file", "code_change", "image", "video", "audio", "desktop", "lookup", "memory", "other")
