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
 * The System Map page (pages/SystemMapPage.jsx; api/systemMapService.js), answered by
 * backend/api/system_map_api.py. A read never rebuilds: it returns the stored map, marked stale
 * while a rebuild runs, or {status: "computing"} before the first map exists.
 */
interface SystemMapApi {
    /** The whole map, about 2.5 MB on a large checkout. */
    @GET("api/system-map/snapshot")
    suspend fun snapshot(): Response<SystemMapDto>

    @GET("api/system-map/findings")
    suspend fun findings(@Query("severity") severity: String? = null): Response<FindingsDto>

    /** Starts a rebuild in the background; poll [snapshot] for it. */
    @POST("api/system-map/refresh")
    suspend fun refresh(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** Sends a finding to the self-improvement agent: {queued | success, reason}. */
    @POST("api/system-map/findings/{id}/dispatch")
    suspend fun dispatch(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    @POST("api/system-map/findings/{id}/dismiss")
    suspend fun dismiss(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    /** What the chat's system_map_query tool answers: mode module|callers|where…, q a path or a question. */
    @GET("api/system-map/query")
    suspend fun query(@Query("mode") mode: String, @Query("q") q: String): Response<MapQueryDto>

    @GET("api/system-map/code-index")
    suspend fun codeIndex(): Response<CodeIndexDto>

    /** Builds the code search index with the zvec_grep plugin; nothing is downloaded. */
    @POST("api/system-map/code-index")
    suspend fun buildCodeIndex(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>
}

@Serializable
data class SystemMapDto(
    @SerialName("file_count") val fileCount: Int? = null,
    val status: String? = null,
    val success: Boolean? = null,
    val error: String? = null,
    val reason: String? = null,
    @SerialName("_cache") val cache: MapCacheDto? = null,
    @SerialName("dependency_graph") val dependencyGraph: Map<String, List<String>> = emptyMap(),
    @SerialName("node_meta") val nodeMeta: Map<String, NodeMetaDto> = emptyMap(),
    val findings: List<FindingDto> = emptyList(),
    @SerialName("tool_graph") val toolGraph: ToolGraphDto? = null,
)

@Serializable
data class MapCacheDto(
    val hit: Boolean = false,
    val stale: Boolean = false,
    val refreshing: Boolean = false,
    @SerialName("age_seconds") val ageSeconds: Double? = null,
    @SerialName("computed_in_seconds") val computedInSeconds: Double? = null,
)

@Serializable
data class NodeMetaDto(
    val path: String? = null,
    val lang: String? = null,
    val lines: Int? = null,
    val importers: Int? = null,
    val imports: Int? = null,
    val lifecycle: String? = null,
    val subsystem: String? = null,
)

@Serializable
data class FindingDto(
    val id: String,
    val kind: String? = null,
    val severity: String? = null,
    val summary: String? = null,
    val paths: List<String> = emptyList(),
    val dismissed: Boolean = false,
    val dispatchable: Boolean = false,
    val evidence: JsonElement? = null,
)

@Serializable
data class FindingsDto(val findings: List<FindingDto> = emptyList())

@Serializable
data class ToolGraphDto(@SerialName("registered_tools") val registeredTools: List<JsonElement> = emptyList())

@Serializable
data class MapQueryDto(val answer: String? = null, val error: String? = null)

@Serializable
data class CodeIndexDto(
    val installed: Boolean = false,
    val indexed: Boolean = false,
    val running: Boolean = false,
    @SerialName("log_tail") val logTail: String? = null,
    val success: Boolean? = null,
    val reason: String? = null,
    val error: String? = null,
)
