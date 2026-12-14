package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query
import retrofit2.http.Streaming

/**
 * The System Dashboard (pages/DevToolsPage.jsx; api/devtoolsService.js, progressService.js,
 * taskService.js, settingsService.js, claudeAdvisorService.js) beyond the four health reads,
 * which are in [OpsApi]. /api/meta writes are mutation-protected and the service restart is
 * protected, so a machine with a key refuses them without it.
 */
interface DashboardApi {
    /** backend/api: celery tasks per worker, {data: {active, reserved, scheduled}}. */
    @GET("api/celery/tasks")
    suspend fun celeryTasks(): Response<JsonObject>

    /** The task list filtered to failed, as getTasks(null, "failed"): a bare array. */
    @GET("api/tasks")
    suspend fun tasks(@Query("status") status: String): Response<List<FailedTaskDto>>

    /** jobs_api.py: active_jobs, stuck_jobs, system_healthy. */
    @GET("api/meta/active_jobs")
    suspend fun activeJobs(): Response<ActiveJobsDto>

    /** jobs_api.py:cleanup_stuck_jobs_route */
    @POST("api/meta/cleanup_stuck_jobs")
    suspend fun cleanupStuck(@Body body: JsonObject = JsonObject(emptyMap())): Response<CleanupDto>

    /** entity_indexing_api.py: index-all, {success, results: {clients, projects, websites, tasks, errors}}. */
    @POST("api/entity-indexing/index-all")
    suspend fun indexEntities(@Body body: JsonObject = JsonObject(emptyMap())): Response<EntityIndexDto>

    /** diagnostics_api.py: selftest, body as runSelfTest sends it by default. */
    @POST("api/meta/selftest")
    suspend fun selfTest(@Body body: JsonObject): Response<JsonObject>

    /** The backend log's last lines, plain text. */
    @GET("api/logs/tail")
    suspend fun logTail(@Query("lines") lines: Int = 100): Response<ResponseBody>

    /**
     * reboot_api.py: answers with an event stream that ends when the services go down, so the
     * caller reads only the status and closes it.
     */
    @Streaming
    @POST("api/reboot")
    suspend fun restartServices(@Body body: JsonObject = JsonObject(emptyMap())): Response<ResponseBody>

    /** interconnector_api.py:get_nodes (master mode only; 400 otherwise). */
    @GET("api/interconnector/nodes")
    suspend fun familyNodes(): Response<JsonObject>

    /** claude_advisor: {data: {available, model, usage: {budget_used_percent}}}. */
    @GET("api/claude/status")
    suspend fun advisorStatus(): Response<JsonObject>
}

/** backend/models.py:Task.to_dict, what the failed list shows. */
@Serializable
data class FailedTaskDto(val id: Int, val name: String? = null, val status: String? = null)

@Serializable
data class ActiveJobsDto(
    @SerialName("active_jobs") val activeJobs: List<ProgressJobDto> = emptyList(),
    @SerialName("stuck_jobs") val stuckJobs: List<JsonElement> = emptyList(),
    @SerialName("system_healthy") val systemHealthy: Boolean = true,
)

/** One progress job as the page's table reads it; several names for each field, as the page accepts. */
@Serializable
data class ProgressJobDto(
    val id: JsonElement? = null,
    @SerialName("job_id") val jobId: String? = null,
    @SerialName("process_type") val processType: String? = null,
    val type: String? = null,
    val status: String? = null,
    @SerialName("is_complete") val isComplete: Boolean = false,
    val progress: JsonElement? = null,
    @SerialName("last_update_utc") val lastUpdateUtc: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val timestamp: String? = null,
    val message: String? = null,
    val description: String? = null,
) {
    val name: String? get() = (id as? JsonPrimitive)?.contentOrNull ?: jobId
    val kind: String? get() = processType ?: type
    val percent: Double get() = (progress as? JsonPrimitive)?.doubleOrNull ?: 0.0
    val lastUpdate: String? get() = lastUpdateUtc ?: updatedAt ?: timestamp
    val text: String? get() = message ?: description
}

@Serializable
data class CleanupDto(
    val message: String? = null,
    @SerialName("cleaned_count") val cleanedCount: Int = 0,
    @SerialName("stuck_jobs_found") val stuckJobsFound: Int = 0,
    val error: String? = null,
)

@Serializable
data class EntityIndexDto(val success: Boolean = false, val results: EntityCountsDto? = null, val error: String? = null)

@Serializable
data class EntityCountsDto(val clients: Int = 0, val projects: Int = 0, val websites: Int = 0, val tasks: Int = 0, val errors: Int = 0)

/** An Interconnector node as the Family Network list shows it. */
data class FamilyNode(
    val id: String,
    val name: String,
    val model: String?,
    val specialties: List<String>,
    val vramFree: Int,
    val vramTotal: Int,
    val status: String?,
) {
    companion object {
        private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }
        private fun JsonObject.int(k: String) = (this[k] as? JsonPrimitive)?.let { it.intOrNull ?: it.doubleOrNull?.toInt() } ?: 0

        /** The page reads data, then nodes. specialties is a JSON array stored as text. */
        fun list(body: JsonObject): List<FamilyNode> {
            val arr = (body["data"] as? JsonArray) ?: (body["nodes"] as? JsonArray) ?: return emptyList()
            return arr.mapNotNull { e ->
                val o = e as? JsonObject ?: return@mapNotNull null
                val id = o.str("node_id") ?: return@mapNotNull null
                val specs = o.str("specialties")?.let { s ->
                    runCatching { (GxJson.parseToJsonElement(s) as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull } }.getOrNull()
                }.orEmpty()
                FamilyNode(id, o.str("node_name") ?: id, o.str("model_name"), specs, o.int("vram_free"), o.int("vram_total"), o.str("status"))
            }
        }
    }
}

/** The Uncle Claude line of the Family Network: model, online, share of the budget used. */
data class AdvisorStatus(val model: String?, val available: Boolean, val budgetUsedPercent: Double?) {
    companion object {
        fun of(body: JsonObject): AdvisorStatus? {
            val d = body["data"] as? JsonObject ?: return null
            val usage = d["usage"] as? JsonObject
            return AdvisorStatus(
                (d["model"] as? JsonPrimitive)?.contentOrNull,
                (d["available"] as? JsonPrimitive)?.contentOrNull == "true",
                (usage?.get("budget_used_percent") as? JsonPrimitive)?.doubleOrNull,
            )
        }
    }
}

/** Active and queued counts from /api/celery/tasks: tasks across every worker. */
fun celeryCounts(body: JsonObject): Pair<Int, Int> {
    val d = body["data"] as? JsonObject ?: body
    fun count(k: String) = (d[k] as? JsonObject)?.values?.sumOf { (it as? JsonArray)?.size ?: 0 } ?: 0
    return count("active") to count("reserved")
}
