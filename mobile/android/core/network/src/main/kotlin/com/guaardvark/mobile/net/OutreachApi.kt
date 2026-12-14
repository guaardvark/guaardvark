package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Outreach page (pages/OutreachPage.jsx, api/outreachService.js) against
 * backend/api/social_outreach_api.py. Approving posts nothing: approved Reddit, YouTube and
 * Facebook drafts go out from Post now on the Approvals screen, and the Discord bot sends Discord's.
 */
interface OutreachApi {
    @GET("api/social-outreach/status")
    suspend fun status(): Response<OutreachStatusDto>

    /** The drafts waiting for a decision. */
    @GET("api/social-outreach/queue")
    suspend fun queue(): Response<List<OutreachRowDto>>

    /** Approved drafts not yet posted. */
    @GET("api/social-outreach/approved")
    suspend fun approved(): Response<List<OutreachRowDto>>

    @GET("api/social-outreach/audit")
    suspend fun audit(@Query("limit") limit: Int = 200): Response<List<OutreachRowDto>>

    /** The kill switch: enable turns outreach on, kill turns it off. */
    @POST("api/social-outreach/enable")
    suspend fun enable(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @POST("api/social-outreach/kill")
    suspend fun kill(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** The stop on all public posting, outreach and Connections; answers held_publishes and in_flight_publishes. */
    @POST("api/social-outreach/stop-posting")
    suspend fun stopPosting(@Body body: JsonObject = JsonObject(emptyMap())): Response<StopPostingDto>

    @POST("api/social-outreach/resume-posting")
    suspend fun resumePosting(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** {draft_text}: the text as edited is what is approved. */
    @POST("api/social-outreach/approve/{id}")
    suspend fun approve(@Path("id") id: Int, @Body body: JsonObject): Response<OutreachRowDto>

    @POST("api/social-outreach/reject/{id}")
    suspend fun reject(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** {draft_text, platform}: the draft stays in the queue. */
    @PATCH("api/social-outreach/drafts/{id}")
    suspend fun patchDraft(@Path("id") id: Int, @Body body: JsonObject): Response<OutreachRowDto>

    /** The drafter: {platform, thread_context, target_url, target_thread_id, tone, mode}; answers when drafted. */
    @POST("api/social-outreach/draft-comment")
    suspend fun draftComment(@Body body: JsonObject): Response<RedraftDto>

    /** create_draft: a drafted row from the New draft dialog. */
    @POST("api/social-outreach/drafts")
    suspend fun createDraft(@Body body: JsonObject): Response<OutreachRowDto>

    /** scout_url: the thread's opening post and top comments as context, its id and the platform it suggests. */
    @POST("api/social-outreach/scout-url")
    suspend fun scoutUrl(@Body body: JsonObject): Response<ScoutDto>

    /** The local "what you promote" profile behind drafts, links and snippets. */
    @GET("api/social-outreach/profile")
    suspend fun profile(): Response<OutreachProfileEnvelope>

    /** Replaces the profile; 400 with a plain message when a value is not accepted. */
    @retrofit2.http.PUT("api/social-outreach/profile")
    suspend fun saveProfile(@Body body: ProfileSaveBody): Response<OutreachProfileEnvelope>

    /** {platform, chain_draft?, topics?, when?, at?}: adds a pass to the Job Queue, now or scheduled. */
    @POST("api/social-outreach/run-pass")
    suspend fun runPass(@Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class CadenceDto(
    @SerialName("daily_cap") val dailyCap: Int = 0,
    @SerialName("posts_in_24h") val postsIn24h: Int = 0,
    @SerialName("last_post_seconds_ago") val lastPostSecondsAgo: Long? = null,
    val redis: String? = null,
)

@Serializable
data class OutreachStatusDto(
    val enabled: Boolean = false,
    val supervised: Boolean = true,
    @SerialName("posting_stopped") val postingStopped: Boolean = false,
    @SerialName("posting_stop_reason") val postingStopReason: String? = null,
    val cadence: Map<String, CadenceDto> = emptyMap(),
)

/** models.py:SocialOutreachLog.to_dict plus text, what would post. */
@Serializable
data class OutreachRowDto(
    val id: Int,
    @SerialName("created_at") val createdAt: String? = null,
    val platform: String = "",
    val action: String? = null,
    @SerialName("target_url") val targetUrl: String? = null,
    @SerialName("target_thread_id") val targetThreadId: String? = null,
    @SerialName("draft_text") val draftText: String? = null,
    @SerialName("posted_text") val postedText: String? = null,
    val text: String? = null,
    val status: String = "",
    @SerialName("grade_score") val gradeScore: Double? = null,
    @SerialName("abort_reason") val abortReason: String? = null,
    @SerialName("image_url") val imageUrl: String? = null,
    @SerialName("image_alt") val imageAlt: String? = null,
    @SerialName("task_id") val taskId: Int? = null,
    val next: String? = null,
)

@Serializable
data class StopPostingDto(
    @SerialName("held_publishes") val heldPublishes: Int = 0,
    @SerialName("in_flight_publishes") val inFlightPublishes: Int = 0,
)

@Serializable
data class RedraftDto(
    val draft: String? = null,
    val grade: Double? = null,
    val reason: String? = null,
    @SerialName("audit_id") val auditId: Int? = null,
)

@Serializable
data class OutreachProfileEnvelope(val profile: OutreachProfileDto? = null, val configured: Boolean = false)

@Serializable
data class ProfileVideoDto(val label: String = "", val url: String = "")

@Serializable
data class ProfileFeatureDto(val key: String = "", val blurb: String = "", val keywords: List<String> = emptyList())

/** backend/services/social_outreach/profile.py:Profile.to_dict */
@Serializable
data class OutreachProfileDto(
    val name: String = "",
    val pitch: String = "",
    @SerialName("site_url") val siteUrl: String = "",
    @SerialName("repo_url") val repoUrl: String = "",
    @SerialName("account_handle") val accountHandle: String = "",
    val videos: List<ProfileVideoDto> = emptyList(),
    val features: List<ProfileFeatureDto> = emptyList(),
)

@Serializable
data class ProfileSaveBody(val profile: OutreachProfileDto)

@Serializable
data class ScoutDto(
    @SerialName("thread_context") val threadContext: String? = null,
    @SerialName("target_thread_id") val targetThreadId: String? = null,
    @SerialName("suggested_platform") val suggestedPlatform: String? = null,
    val hostname: String? = null,
    val source: String? = null,
)
