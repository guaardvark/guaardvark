package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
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
 * The Websites page and its website detail page (pages/WebsitesPage.jsx, WebsiteDetailPage.jsx,
 * components/modals/WebsiteActionModal.jsx and IndexingDialog.jsx, components/website) against
 * backend/api/websites_api.py and google_indexing_api.py (/api/search-console).
 */
interface WebsitesApi {
    /** get_websites_route: a bare list. */
    @GET("api/websites")
    suspend fun list(): Response<List<WebsiteDto>>

    @GET("api/websites/{id}")
    suspend fun get(@Path("id") id: Int): Response<WebsiteDto>

    /** create_website_route: url and project_id are required. */
    @POST("api/websites/")
    suspend fun create(@Body body: JsonObject): Response<WebsiteDto>

    @PUT("api/websites/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<WebsiteDto>

    @DELETE("api/websites/{id}")
    suspend fun delete(@Path("id") id: Int): Response<JsonObject>

    /** scrape_website_route: queues a crawl run (202 with {message, ...}); 503 without a worker. */
    @POST("api/websites/{id}/scrape")
    suspend fun crawl(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** list_website_pages_route */
    @GET("api/websites/{id}/pages")
    suspend fun pages(@Path("id") id: Int, @Query("status") status: String? = null, @Query("limit") limit: Int = 200): Response<CrawledPagesDto>

    /** get_website_page_route: with its content. */
    @GET("api/websites/{id}/pages/{page}")
    suspend fun page(@Path("id") id: Int, @Path("page") page: Int): Response<CrawledPageDto>

    /** google_indexing_service.get_status */
    @GET("api/search-console/{id}/status")
    suspend fun indexingStatus(@Path("id") id: Int): Response<IndexingStatusDto>

    /** submit_route with {sync: true}: syncs the sitemap, then submits up to today's quota. */
    @POST("api/search-console/{id}/submit")
    suspend fun submitToIndex(@Path("id") id: Int, @Body body: JsonObject): Response<IndexingSubmitDto>

    /** submissions_route: the newest first. */
    @GET("api/search-console/{id}/submissions")
    suspend fun submissions(@Path("id") id: Int, @Query("status") status: String? = null): Response<List<IndexingSubmissionDto>>

    /** config_route: {enabled} turns the daily drip on or off. */
    @POST("api/search-console/{id}/config")
    suspend fun indexingConfig(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class IdName(val id: Int, val name: String = "", @SerialName("logo_path") val logoPath: String? = null)

/** websites_api.py:website_to_dict */
@Serializable
data class WebsiteDto(
    val id: Int,
    val url: String = "",
    val sitemap: String? = null,
    @SerialName("competitor_url") val competitorUrl: String? = null,
    @SerialName("local_path") val localPath: String? = null,
    val status: String? = null,
    @SerialName("last_crawled") val lastCrawled: String? = null,
    @SerialName("project_id") val projectId: Int? = null,
    val project: IdName? = null,
    @SerialName("client_id") val clientId: Int? = null,
    val client: IdName? = null,
    /** A number, or "N/A" when the backend could not count (website_to_dict). */
    @SerialName("document_count") val documentCountRaw: kotlinx.serialization.json.JsonElement? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
) {
    val documentCount: Int? get() = (documentCountRaw as? kotlinx.serialization.json.JsonPrimitive)?.content?.toIntOrNull()
}

@Serializable
data class CrawledPagesDto(val total: Int = 0, val pages: List<CrawledPageDto> = emptyList())

/** models.py:WebsitePage.to_dict; content only from the single-page route. */
@Serializable
data class CrawledPageDto(
    val id: Int,
    val url: String = "",
    val title: String? = null,
    @SerialName("meta_description") val metaDescription: String? = null,
    val status: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("crawled_at") val crawledAt: String? = null,
    val content: String? = null,
)

@Serializable
data class IndexingQueueDto(val pending: Int = 0, val success: Int = 0, val failed: Int = 0)

@Serializable
data class IndexingStatusDto(
    val enabled: Boolean = false,
    @SerialName("daily_cap") val dailyCap: Int = 0,
    @SerialName("submitted_today") val submittedToday: Int = 0,
    @SerialName("quota_remaining") val quotaRemaining: Int = 0,
    val queue: IndexingQueueDto = IndexingQueueDto(),
    @SerialName("last_sitemap_sync") val lastSitemapSync: String? = null,
    @SerialName("last_run_at") val lastRunAt: String? = null,
    @SerialName("credentials_ok") val credentialsOk: Boolean = false,
)

@Serializable
data class IndexingSubmitDto(val message: String? = null, val status: IndexingStatusDto? = null)

@Serializable
data class IndexingSubmissionDto(
    val id: Int,
    val url: String = "",
    val status: String? = null,
    @SerialName("http_status") val httpStatus: Int? = null,
    val error: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("submitted_at") val submittedAt: String? = null,
)
