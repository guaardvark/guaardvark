package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The routes behind the web UI's Approvals page (pages/ApprovalsPage.jsx and
 * components/approvals/), each naming the backend function that answers it.
 */
interface ApprovalsApi {
    /** backend/api/connections_api.py:list_connections_route (protected) */
    @GET("api/connections")
    suspend fun connections(): Response<ConnectionsDto>

    /** backend/api/connections_api.py:list_publishes (protected) */
    @GET("api/connections/publishes")
    suspend fun publishes(@Query("status") status: String, @Query("limit") limit: Int = 200): Response<PublishesDto>

    /** backend/api/connections_api.py:approve_publish; 409 code edited_since when it changed. */
    @POST("api/connections/publishes/{id}/approve")
    suspend fun approvePublish(@Path("id") id: Int, @Body body: RevisionBody): Response<JsonObject>

    /** backend/api/connections_api.py:reject_publish */
    @POST("api/connections/publishes/{id}/reject")
    suspend fun rejectPublish(@Path("id") id: Int, @Body body: ReasonBody): Response<JsonObject>

    /** backend/api/connections_api.py:cancel_publish */
    @POST("api/connections/publishes/{id}/cancel")
    suspend fun cancelPublish(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/social_outreach_api.py:get_queue (protected): drafts waiting for a person. */
    @GET("api/social-outreach/queue")
    suspend fun outreachQueue(): Response<List<OutreachDraftDto>>

    /** backend/api/social_outreach_api.py:approve; draft_text only when the person changed it. */
    @POST("api/social-outreach/approve/{id}")
    suspend fun approveDraft(@Path("id") id: Int, @Body body: DraftTextBody): Response<OutreachDraftDto>

    /** backend/api/social_outreach_api.py:reject */
    @POST("api/social-outreach/reject/{id}")
    suspend fun rejectDraft(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/inbound_guard_api.py:list_scans (git=0, as usePendingApprovals asks) */
    @GET("api/settings/inbound_guard/scans")
    suspend fun scans(@Query("status") status: String = "open", @Query("limit") limit: Int = 200, @Query("git") git: Int = 0): Response<Envelope<ScansDto>>

    /** backend/api/inbound_guard_api.py:get_scan, with the diff it would apply. */
    @GET("api/settings/inbound_guard/scans/{id}")
    suspend fun scan(@Path("id") id: Int): Response<Envelope<ScanDto>>

    /** backend/api/inbound_guard_api.py:approve_scan (mutation-protected) */
    @POST("api/settings/inbound_guard/scans/{id}/approve")
    suspend fun approveScan(@Path("id") id: Int, @Body body: ScanDecisionBody): Response<JsonObject>

    /** backend/api/inbound_guard_api.py:reject_scan (mutation-protected) */
    @POST("api/settings/inbound_guard/scans/{id}/reject")
    suspend fun rejectScan(@Path("id") id: Int, @Body body: NoteBody): Response<JsonObject>

    /** backend/api/settings_api.py:get_chat_tools_always_approved */
    @GET("api/settings/chat_tools_always_approved")
    suspend fun alwaysApproved(): Response<Envelope<ToolsDto>>

    /** backend/api/settings_api.py:set_chat_tools_always_approved; {"remove": [name]} makes a tool ask again. */
    @POST("api/settings/chat_tools_always_approved")
    suspend fun updateAlwaysApproved(@Body body: ToolsChangeBody): Response<Envelope<ToolsDto>>
}

@Serializable
data class ConnectionsDto(val connections: List<ConnectionDto> = emptyList())

@Serializable
data class ConnectionDto(
    val id: Int,
    @SerialName("display_name") val displayName: String? = null,
    val handle: String? = null,
    val platform: String? = null,
)

@Serializable
data class PublishesDto(val publishes: List<PublishDto> = emptyList())

/** backend/models.py:PublishRecord.to_dict */
@Serializable
data class PublishDto(
    val id: Int,
    @SerialName("connection_id") val connectionId: Int? = null,
    val platform: String = "",
    @SerialName("media_refs") val mediaRefs: List<JsonElement> = emptyList(),
    val title: String? = null,
    val body: String? = null,
    @SerialName("link_url") val linkUrl: String? = null,
    val visibility: String? = null,
    val status: String = "",
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("requested_by") val requestedBy: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("scheduled_at") val scheduledAt: String? = null,
    @SerialName("ai_disclosure") val aiDisclosure: Boolean = false,
    val revision: Int = 0,
    @SerialName("edited_at") val editedAt: String? = null,
)

@Serializable
data class RevisionBody(val revision: Int)

@Serializable
data class ReasonBody(val reason: String)

/** backend/models.py:SocialOutreachLog.to_dict */
@Serializable
data class OutreachDraftDto(
    val id: Int,
    @SerialName("created_at") val createdAt: String? = null,
    val platform: String = "",
    val action: String? = null,
    @SerialName("target_url") val targetUrl: String? = null,
    @SerialName("draft_text") val draftText: String? = null,
    val status: String = "",
    @SerialName("grade_score") val gradeScore: Double? = null,
    val next: String? = null,
)

@Serializable
data class DraftTextBody(@SerialName("draft_text") val draftText: String? = null)

@Serializable
data class ScansDto(val scans: List<ScanDto> = emptyList())

/** backend/models.py:InboundScan.to_dict, plus fix and diff from get_scan. */
@Serializable
data class ScanDto(
    val id: Int,
    @SerialName("created_at") val createdAt: String? = null,
    val source: String = "",
    val subject: String = "",
    val mode: String = "",
    val verdict: String = "",
    @SerialName("top_severity") val topSeverity: String? = null,
    val digest: String? = null,
    val findings: List<JsonElement> = emptyList(),
    val status: String = "",
    @SerialName("pending_fix_id") val pendingFixId: Int? = null,
    val landable: Boolean = false,
    val fix: ScanFixDto? = null,
    val diff: String? = null,
) {
    /** usePendingApprovals/heldChanges.js:isActionable: enforced holds and blocks still open. */
    val actionable: Boolean get() = status == "open" && mode == "enforce" && source != "watch-audit"

    /** HeldChangesPanel APPROVAL_EFFECT: what approving does. */
    val effect: String
        get() = when {
            source == "watch" -> "accept"
            pendingFixId != null || landable -> "apply"
            else -> "allow-again"
        }
}

@Serializable
data class ScanFixDto(
    val id: Int,
    val status: String? = null,
    @SerialName("file_path") val filePath: String? = null,
    val diff: String? = null,
    val description: String? = null,
)

@Serializable
data class ScanDecisionBody(val note: String = "", @SerialName("override_block") val overrideBlock: Boolean = false)

@Serializable
data class NoteBody(val note: String = "")

@Serializable
data class ToolsDto(val tools: List<String> = emptyList())

@Serializable
data class ToolsChangeBody(val add: List<String>? = null, val remove: List<String>? = null)
