package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

/** One JSON configuration for every response: the backend adds keys freely. */
val GxJson = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
    // Request bodies carry their defaults (the idle timeout, plan revision), as the web UI sends them.
    encodeDefaults = true
    coerceInputValues = true
    isLenient = true
}

/** The routes native screens use. Each names the backend function that answers it. */
interface GuaardvarkApi {
    /** backend/app.py:get_version */
    @GET("api/version")
    suspend fun version(): Response<VersionDto>

    /** backend/api/auth_api.py:auth_status */
    @GET("api/auth/status")
    suspend fun authStatus(): Response<AuthStatusDto>

    /** backend/api/auth_api.py:sign_in */
    @POST("api/auth/session")
    suspend fun signIn(@Body body: SignInBody): Response<AuthSessionDto>

    /** backend/api/auth_api.py:sign_out */
    @DELETE("api/auth/session")
    suspend fun signOut(): Response<AuthSessionDto>

    /** backend/api/gpu_orchestrator_api.py:gpu_status, the in-memory model registry plus one VRAM read. */
    @GET("api/gpu/memory/status")
    suspend fun gpuMemoryStatus(): Response<GpuSnapshotDto>

    /** backend/api/unified_jobs_resource_api.py:list_jobs */
    @GET("api/jobs/")
    suspend fun jobs(@Query("limit") limit: Int? = null): Response<JobsDto>

    /** backend/api/docs_api.py:list_documents */
    @GET("api/docs/")
    suspend fun documents(@Query("page") page: Int = 1, @Query("per_page") perPage: Int = 10): Response<DocumentsDto>
}

/** "timestamp" is a fixed string in the backend and is not read. */
@Serializable
data class VersionDto(val version: String, val name: String? = null, val description: String? = null)

@Serializable
data class AuthStatusDto(
    @SerialName("key_required") val keyRequired: Boolean = false,
    @SerialName("this_machine") val thisMachine: Boolean = false,
    @SerialName("key_ok") val keyOk: Boolean = false,
    @SerialName("session_ok") val sessionOk: Boolean = false,
    @SerialName("session_rejected") val sessionRejected: Boolean = false,
    @SerialName("can_run_protected") val canRunProtected: Boolean = false,
    @SerialName("can_manage_key") val canManageKey: Boolean = false,
    @SerialName("restart_needed") val restartNeeded: Boolean = false,
    @SerialName("tool_endpoints_protected") val toolEndpointsProtected: Boolean = true,
    val protected: List<String> = emptyList(),
    val machine: String? = null,
    @SerialName("network_access") val networkAccess: Boolean = false,
    @SerialName("on_local_network") val onLocalNetwork: Boolean = false,
)

@Serializable
data class SignInBody(val key: String)

@Serializable
data class AuthSessionDto(val session: Boolean = false)

@Serializable
data class GpuSnapshotDto(
    val vram: VramDto? = null,
    val models: List<JsonObject> = emptyList(),
    @SerialName("quality_tier") val qualityTier: String? = null,
)

@Serializable
data class VramDto(
    @SerialName("total_mb") val totalMb: Double? = null,
    @SerialName("used_mb") val usedMb: Double? = null,
    @SerialName("free_mb") val freeMb: Double? = null,
    @SerialName("gpu_name") val gpuName: String? = null,
    @SerialName("utilization_percent") val utilizationPercent: Double? = null,
    val queried: Boolean = false,
)

@Serializable
data class JobsDto(val jobs: List<JobDto> = emptyList(), val total: Int = 0)

/** backend/services/job_types.py:Job.to_dict; history rows (backend/models.py:JobHistory) have the same keys. */
@Serializable
data class JobDto(
    val id: String,
    val kind: String,
    val status: String,
    val label: String = "",
    @SerialName("native_id") val nativeId: kotlinx.serialization.json.JsonElement? = null,
    val progress: Double? = null,
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("finished_at") val finishedAt: String? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    val cancellable: Boolean = false,
    @SerialName("parent_id") val parentId: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    val metadata: JsonObject? = null,
) {
    /** [label] as a person reads it in a list; the id when there is none. The detail view keeps the label as sent. */
    val title: String get() = readableJobLabel(label).ifEmpty { id }

    /** What a notification calls the job: [title] without the step a tool job's label carries while it runs ("3D model: denoising 4/12"). */
    val name: String get() = if (kind == "unified") TOOL_JOB_STEP.replace(title, "$1") else title
}

// tool_jobs.py TOOL_TITLES: the machine lists such a job by its title, then "<title>: <latest message>".
private val TOOL_JOB_STEP = Regex("""^(New scene, same face|Image edit|Expand image|Remove background|Animation|3D model): .*$""", RegexOption.DOT_MATCHES_ALL)

private val PROMPT_TAG = Regex("""\[?</?[A-Za-z][A-Za-z0-9_-]{0,15}>""")
// job_registry's video batch label: "VideoGen: <prompt>" or "VideoGen [<stage>]: <prompt>". The row already says Video.
private val VIDEO_BATCH_PREFIX = Regex("""^VideoGen(?: \[[^\]]*])?:\s*""")
private val FULL_UUID = Regex("""\b([0-9a-fA-F]{8})-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b""")

/**
 * A job's label without what only the machine needs: the markup a prompt carries for the model
 * (<d>, </d>, an opening bracket left before one), all but the first block of a long id, and the
 * generator's name in front of a video batch's prompt.
 */
fun readableJobLabel(label: String): String =
    FULL_UUID.replace(PROMPT_TAG.replace(VIDEO_BATCH_PREFIX.replace(label, ""), ""), "$1").replace(Regex("""[ \t]{2,}"""), " ").trim()

@Serializable
data class DocumentsDto(
    val documents: List<JsonObject> = emptyList(),
    val total: Int = 0,
    val pages: Int = 0,
    @SerialName("current_page") val currentPage: Int = 1,
)
