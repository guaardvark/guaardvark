package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * WordPress sites (pages/WordPressSitesPage.jsx, components/modals/WordPressSiteModal.jsx, the
 * WordPress tab of WebsiteActionModal) against backend/api/wordpress_api.py. Every route answers
 * {success, data, error, message}; the routes are protected (auth_guard), so a machine with a key
 * refuses them without it.
 */
interface WordPressApi {
    @GET("api/wordpress/sites")
    suspend fun sites(): Response<WpEnvelope<List<WordPressSiteDto>>>

    /** register_wordpress_site: url and api_key are required (and username for a direct REST connection). */
    @POST("api/wordpress/sites")
    suspend fun register(@Body body: JsonObject): Response<WpEnvelope<WordPressSiteDto>>

    /** update_wordpress_site: an api_key left out keeps the stored one. */
    @PUT("api/wordpress/sites/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<WpEnvelope<WordPressSiteDto>>

    @DELETE("api/wordpress/sites/{id}")
    suspend fun delete(@Path("id") id: Int): Response<WpEnvelope<JsonElement>>

    /** test_wordpress_connection: 200 when the site answered, 400 with the reason when it did not. */
    @POST("api/wordpress/sites/{id}/test")
    suspend fun test(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<WpEnvelope<WordPressSiteDto>>

    /** list_wordpress_pages (WordPressPagesPage asks for 100). */
    @GET("api/wordpress/pages")
    suspend fun pages(
        @Query("site_id") siteId: Int,
        @Query("process_status") processStatus: String? = null,
        @Query("pull_status") pullStatus: String? = null,
        @Query("limit") limit: Int = 100,
    ): Response<WpEnvelope<WpPagesDto>>

    /** pull_page_list: {site_id, post_type, max_pages}; answers with total_pulled. */
    @POST("api/wordpress/pull/list")
    suspend fun pull(@Body body: JsonObject): Response<WpEnvelope<WpPullDto>>

    /** process_page_route: {type} (the page always sends "full"). */
    @POST("api/wordpress/process/page/{id}")
    suspend fun process(@Path("id") id: Int, @Body body: JsonObject): Response<WpEnvelope<JsonElement>>

    /** queue_pages_for_processing: {page_ids, type, site_id}; answers with queued. */
    @POST("api/wordpress/process/queue")
    suspend fun queue(@Body body: JsonObject): Response<WpEnvelope<WpQueuedDto>>

    /** execute_processing_queue: {site_id, type, max_pages}; processes up to max_pages before it answers. */
    @POST("api/wordpress/process/queue/execute")
    suspend fun executeQueue(@Body body: JsonObject): Response<WpEnvelope<WpExecutedDto>>
}

@Serializable
data class WpPagesDto(val pages: List<WpPageDto> = emptyList(), val total: Int = 0)

@Serializable
data class WpPullDto(@SerialName("total_pulled") val totalPulled: Int = 0)

@Serializable
data class WpQueuedDto(val queued: Int? = null)

@Serializable
data class WpExecutedDto(val succeeded: Int = 0, val total: Int = 0)

/** models.py:WordPressPage.to_dict, the parts the page shows. */
@Serializable
data class WpPageDto(
    val id: Int,
    @SerialName("wordpress_site_id") val siteId: Int? = null,
    @SerialName("wordpress_post_id") val postId: Int? = null,
    @SerialName("post_type") val postType: String? = null,
    val title: String? = null,
    val content: String? = null,
    val excerpt: String? = null,
    val slug: String? = null,
    val status: String? = null,
    val date: String? = null,
    val modified: String? = null,
    @SerialName("author_name") val authorName: String? = null,
    @SerialName("pull_status") val pullStatus: String? = null,
    @SerialName("pulled_at") val pulledAt: String? = null,
    @SerialName("process_status") val processStatus: String? = null,
    @SerialName("improved_title") val improvedTitle: String? = null,
    @SerialName("improved_content") val improvedContent: String? = null,
    @SerialName("improved_excerpt") val improvedExcerpt: String? = null,
    @SerialName("improved_meta_description") val improvedMetaDescription: String? = null,
    @SerialName("improved_meta_title") val improvedMetaTitle: String? = null,
    @SerialName("improved_schema") val improvedSchema: JsonElement? = null,
    @SerialName("improvement_summary") val improvementSummary: String? = null,
    @SerialName("processed_at") val processedAt: String? = null,
) {
    val hasImprovements: Boolean get() = !improvedContent.isNullOrBlank() || !improvedTitle.isNullOrBlank()
}

@Serializable
data class WpEnvelope<T>(
    val success: Boolean = false,
    val data: T? = null,
    val error: String? = null,
    val message: String? = null,
)

@Serializable
data class WpWebsiteRef(val id: Int, val url: String = "")

/** models.py:WordPressSite.to_dict: the key is never sent back, only whether one is stored and its hint. */
@Serializable
data class WordPressSiteDto(
    val id: Int,
    val url: String = "",
    @SerialName("site_name") val siteName: String? = null,
    val username: String? = null,
    @SerialName("has_api_key") val hasApiKey: Boolean = false,
    @SerialName("api_key_hint") val apiKeyHint: String? = null,
    @SerialName("api_key_encrypted") val apiKeyEncrypted: Boolean = false,
    @SerialName("connection_type") val connectionType: String? = null,
    @SerialName("client_id") val clientId: Int? = null,
    val client: IdName? = null,
    @SerialName("project_id") val projectId: Int? = null,
    val project: IdName? = null,
    @SerialName("website_id") val websiteId: Int? = null,
    val website: WpWebsiteRef? = null,
    @SerialName("pull_settings") val pullSettings: JsonElement? = null,
    @SerialName("push_settings") val pushSettings: JsonElement? = null,
    val status: String? = null,
    @SerialName("last_pull_at") val lastPullAt: String? = null,
    @SerialName("last_push_at") val lastPushAt: String? = null,
    @SerialName("last_test_at") val lastTestAt: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("page_count") val pageCount: Int = 0,
) {
    val label: String get() = siteName?.takeIf { it.isNotBlank() } ?: url
}
