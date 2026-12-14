package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Social Posts page (pages/SocialPostsPage.jsx, api/connectionsService.js) against
 * backend/api/connections_api.py. Approving and rejecting stay on the Approvals screen.
 */
interface SocialApi {
    /** list_publishes: status may name several, comma separated. */
    @GET("api/connections/publishes")
    suspend fun publishes(
        @Query("connection_id") connectionId: Int? = null,
        @Query("status") status: String? = null,
        @Query("limit") limit: Int = 200,
    ): Response<SocialPublishesDto>

    /** Cancel a publish that waits, is queued or is scheduled by Guaardvark. */
    @POST("api/connections/publishes/{id}/cancel")
    suspend fun cancel(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** Checks a post against each target without queueing it (the composer's live feedback). */
    @POST("api/connections/publish/preflight")
    suspend fun preflight(@Body body: JsonObject): Response<PublishPreflightDto>

    /** Queues a post to each target: 202 with count and requires_approval. */
    @POST("api/connections/publish")
    suspend fun publish(@Body body: JsonObject): Response<JsonObject>

    /** Changes a publish that waits for approval: the changed fields plus revision; it keeps waiting. */
    @PATCH("api/connections/publishes/{id}")
    suspend fun edit(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    @POST("api/connections/publishes/{id}/preflight")
    suspend fun editPreflight(@Path("id") id: Int, @Body body: JsonObject): Response<PublishPreflightDto>

    /** Delete on platform: a posted post, or one the platform holds for its time. */
    @POST("api/connections/publishes/{id}/delete-remote")
    suspend fun deleteRemote(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>
}

@Serializable
data class SocialPublishesDto(val publishes: List<SocialPublishDto> = emptyList())

/** models.py:PublishRecord.to_dict, with what Social Posts shows. */
@Serializable
data class SocialPublishDto(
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
    @SerialName("scheduled_at") val scheduledAt: String? = null,
    @SerialName("scheduled_natively") val scheduledNatively: Boolean = false,
    @SerialName("posted_at") val postedAt: String? = null,
    @SerialName("remote_id") val remoteId: String? = null,
    @SerialName("remote_url") val remoteUrl: String? = null,
    @SerialName("ai_disclosure") val aiDisclosure: Boolean = false,
    val revision: Int = 0,
    val tags: List<String> = emptyList(),
    @SerialName("requested_by") val requestedBy: String? = null,
) {
    fun asPublish() = PublishDto(id = id, connectionId = connectionId, platform = platform, mediaRefs = mediaRefs, title = title, body = body,
        linkUrl = linkUrl, visibility = visibility, status = status, errorMessage = errorMessage, scheduledAt = scheduledAt,
        aiDisclosure = aiDisclosure, revision = revision)
}

@Serializable
data class PreflightDisclosureDto(val required: Boolean = false, val rule: String = "", val mechanism: String = "", val text: String = "")

@Serializable
data class PreflightScheduleDto(val note: String? = null)

@Serializable
data class PreflightEntryDto(
    val label: String? = null,
    val violations: List<String> = emptyList(),
    val body: String? = null,
    @SerialName("ai_disclosure") val aiDisclosure: PreflightDisclosureDto? = null,
    val schedule: PreflightScheduleDto? = null,
)

/** publish_service.preflight: violations for every target, and per connection id. */
@Serializable
data class PublishPreflightDto(
    val ok: Boolean = false,
    val violations: List<String> = emptyList(),
    @SerialName("per_connection") val perConnection: Map<String, PreflightEntryDto> = emptyMap(),
)
