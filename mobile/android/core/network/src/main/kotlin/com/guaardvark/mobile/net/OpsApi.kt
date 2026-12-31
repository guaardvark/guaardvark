package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * Jobs, system status, the kill switch and the agent screen. Each route names
 * the backend function that answers it.
 */
interface OpsApi {
    /** backend/api/unified_jobs_resource_api.py:list_jobs; kind and status are comma lists. */
    @GET("api/jobs/")
    suspend fun jobs(@Query("kind") kind: String? = null, @Query("status") status: String? = null, @Query("limit") limit: Int = 200): Response<JobsDto>

    /** backend/api/unified_jobs_resource_api.py:job_history; one kind per call, as JobsList asks. */
    @GET("api/jobs/history")
    suspend fun history(@Query("kind") kind: String? = null, @Query("limit") limit: Int = 200): Response<JobHistoryDto>

    /** backend/api/unified_jobs_resource_api.py:job_detail */
    @GET("api/jobs/{id}")
    suspend fun job(@Path("id", encoded = false) id: String): Response<JobDto>

    /** backend/api/unified_jobs_resource_api.py:cancel_job_route (mutation-protected) */
    @POST("api/jobs/{id}/cancel")
    suspend fun cancel(@Path("id", encoded = false) id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<CancelDto>

    /** backend/api/batch_video_generation_api.py:retry_batch, the web UI's "Retry batch" (hooks/useBatchVideo.js). */
    @POST("api/batch-video/retry/{batchId}")
    suspend fun retryVideoBatch(@Path("batchId") batchId: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** backend/api/diagnostics_api.py:get_system_metrics (SystemMetricsBar, SystemMetricsModal) */
    @GET("api/meta/metrics")
    suspend fun metrics(): Response<MetricsDto>

    /** backend/app.py:health_check (HealthContext) */
    @GET("api/health")
    suspend fun health(): Response<JsonObject>

    /** backend/app.py:health_db */
    @GET("api/health/db")
    suspend fun healthDb(): Response<JsonObject>

    /** backend/app.py:health_redis */
    @GET("api/health/redis")
    suspend fun healthRedis(): Response<JsonObject>

    /** backend/app.py:health_celery */
    @GET("api/health/celery")
    suspend fun healthCelery(): Response<JsonObject>

    /** backend/api/voice_api.py:get_system_status (KillSwitchModal "Get system status") */
    @GET("api/voice/system-status")
    suspend fun systemStatus(): Response<SystemStatusEnvelope>

    /** backend/api/voice_api.py:kill_all_llm_processes, the kill switch. */
    @POST("api/voice/kill-all-processes")
    suspend fun killAll(@Body body: JsonObject = JsonObject(emptyMap())): Response<KillResultDto>

    /** backend/api/voice_api.py:cleanup_dead_processes */
    @POST("api/voice/cleanup-processes")
    suspend fun cleanup(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/agent_control_api.py:get_status (last_result tells a finished or failed screen task) */
    @GET("api/agent-control/status")
    suspend fun agentStatus(): Response<AgentStatusEnvelope>

    /** backend/api/agent_control_api.py:start_display (api/agentDisplayService.js:startDisplay) */
    @POST("api/agent-control/start-display")
    suspend fun startDisplay(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/agent_control_api.py:display_idle_arm; the viewer arms 300 s when it closes. */
    @POST("api/agent-control/display-idle-arm")
    suspend fun armIdle(@Body body: IdleBody = IdleBody()): Response<JsonObject>

    /** backend/api/agent_control_api.py:display_idle_disarm */
    @POST("api/agent-control/display-idle-disarm")
    suspend fun disarmIdle(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/agent_control_api.py:learn_status */
    @GET("api/agent-control/learn/status")
    suspend fun learnStatus(): Response<LearnStatusDto>

    /** backend/api/agent_control_api.py:learn_list_demonstrations */
    @GET("api/agent-control/learn/demonstrations")
    suspend fun demonstrations(): Response<DemonstrationsDto>

    /** backend/api/agent_control_api.py:learn_start */
    @POST("api/agent-control/learn/start")
    suspend fun startRecording(@Body body: StartRecordingBody): Response<JsonObject>

    /** backend/api/agent_control_api.py:learn_stop */
    @POST("api/agent-control/learn/stop")
    suspend fun stopRecording(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/agent_control_api.py:learn_attempt_demonstration */
    @POST("api/agent-control/learn/demonstrations/{id}/attempt")
    suspend fun attempt(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/agent_control_api.py:learn_delete_demonstration */
    @DELETE("api/agent-control/learn/demonstrations/{id}")
    suspend fun deleteDemonstration(@Path("id") id: Int): Response<JsonObject>

    /** backend/api/agent_control_api.py:learn_answer, the REST path TrainingFloater uses without a socket. */
    @POST("api/agent-control/learn/answer")
    suspend fun answer(@Body body: AnswerBody): Response<JsonObject>
}

/** The capture endpoint answers JPEG bytes, so it is read with OkHttp directly (see [GxClient.captureFrame]). */
const val CAPTURE_PATH = "api/agent-control/capture/raw"

@Serializable
data class JobHistoryDto(val history: List<JobDto> = emptyList(), val total: Int = 0)

@Serializable
data class CancelDto(val id: String? = null, val cancelled: Boolean = false, val reason: String? = null)

/** One job_progress event (backend/utils/unified_progress_system.py:ProgressEvent.to_dict). */
@Serializable
data class ProgressEventDto(
    @SerialName("job_id") val jobId: String,
    val progress: Double? = null,
    val message: String? = null,
    val status: String = "",
    @SerialName("process_type") val processType: String? = null,
    val timestamp: String? = null,
    // ProgressEvent.to_dict spreads the producer's additional_data into the top level; a relayed
    // event may keep it nested. Read both through standIn and batchKey.
    val fallback: Boolean? = null,
    @SerialName("batch_id") val batchId: String? = null,
    @SerialName("gpu_wait_reason") val gpuWaitReasonTop: String? = null,
    @SerialName("additional_data") val additionalData: JsonObject? = null,
) {
    /** Why the work waits, when its producer says (additional_data.gpu_wait_reason). */
    val gpuWaitReason: String? get() = gpuWaitReasonTop ?: (additionalData?.get("gpu_wait_reason") as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull

    /** Opened by a GPU claim only so the work is never invisible (footer_jobs.ensure(fallback=True)). */
    val standIn: Boolean get() = fallback ?: ((additionalData?.get("fallback") as? JsonPrimitive)?.contentOrNull == "true")

    /** The video batch a clip's video_render steps belong to, when the producer named it. */
    val batchKey: String? get() = batchId ?: (additionalData?.get("batch_id") as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
}

/** backend/api/diagnostics_api.py:get_system_metrics: every value may be null when unreadable. */
@Serializable
data class MetricsDto(
    @SerialName("cpu_percent") val cpuPercent: Double? = null,
    @SerialName("cpu_temp") val cpuTemp: Double? = null,
    @SerialName("cpu_mem") val cpuMem: Double? = null,
    @SerialName("cpu_mem_used_gb") val cpuMemUsedGb: Double? = null,
    @SerialName("cpu_mem_total_gb") val cpuMemTotalGb: Double? = null,
    @SerialName("gpu_percent") val gpuPercent: Double? = null,
    @SerialName("gpu_temp") val gpuTemp: Double? = null,
    @SerialName("gpu_mem") val gpuMem: Double? = null,
    @SerialName("gpu_mem_used_gb") val gpuMemUsedGb: Double? = null,
    @SerialName("gpu_mem_total_gb") val gpuMemTotalGb: Double? = null,
    @SerialName("gpu_tools_available") val gpuToolsAvailable: Boolean? = null,
    @SerialName("gpu_check_error") val gpuCheckError: String? = null,
    val error: String? = null,
)

@Serializable
data class SystemStatusEnvelope(val status: String? = null, @SerialName("system_status") val systemStatus: SystemStatusDto? = null, val error: String? = null)

/** backend/utils (process monitor) get_system_status, as KillSwitchModal reads it. */
@Serializable
data class SystemStatusDto(
    @SerialName("cpu_percent") val cpuPercent: Double = 0.0,
    @SerialName("memory_percent") val memoryPercent: Double = 0.0,
    @SerialName("memory_available_gb") val memoryAvailableGb: Double = 0.0,
    @SerialName("disk_percent") val diskPercent: Double = 0.0,
    @SerialName("disk_free_gb") val diskFreeGb: Double = 0.0,
    @SerialName("active_processes") val activeProcesses: Int = 0,
    @SerialName("system_overloaded") val systemOverloaded: Boolean = false,
)

/** backend/api/voice_api.py:kill_all_llm_processes */
@Serializable
data class KillResultDto(
    val status: String? = null,
    val message: String? = null,
    @SerialName("web_access") val webAccess: WebAccessDto? = null,
    @SerialName("killed_processes") val killedProcesses: List<ProcessDto> = emptyList(),
    @SerialName("failed_processes") val failedProcesses: List<ProcessDto> = emptyList(),
    @SerialName("total_killed") val totalKilled: Int = 0,
    @SerialName("total_failed") val totalFailed: Int = 0,
    /** Chat replies the kill switch stopped; null from a machine whose kill switch does not stop them yet. */
    @SerialName("stopped_chats") val stoppedChats: Int? = null,
    /** Ollama models it unloaded, by name. */
    @SerialName("unloaded_models") val unloadedModels: List<String> = emptyList(),
    /** Why stopping chats or unloading models failed, in the machine's words. */
    @SerialName("model_work_errors") val modelWorkErrors: List<String> = emptyList(),
    val error: String? = null,
)

@Serializable
data class WebAccessDto(
    @SerialName("allow_web_search") val allowWebSearch: Boolean? = null,
    val error: String? = null,
    @SerialName("agent_browser") val agentBrowser: AgentBrowserDto? = null,
)

@Serializable
data class AgentBrowserDto(@SerialName("task_stopped") val taskStopped: Boolean = false, @SerialName("browser_closed") val browserClosed: Int = 0)

@Serializable
data class ProcessDto(val pid: Int = 0, val type: String? = null, val duration: Double? = null, val error: String? = null)

@Serializable
data class AgentStatusEnvelope(val success: Boolean = true, val status: AgentStatusDto? = null)

/** backend/services/agent_control_service.py:get_status */
@Serializable
data class AgentStatusDto(
    val active: Boolean = false,
    val learning: Boolean = false,
    val killed: Boolean = false,
    @SerialName("current_task") val currentTask: String? = null,
    val iteration: Int? = null,
    @SerialName("last_result") val lastResult: AgentResultDto? = null,
)

@Serializable
data class AgentResultDto(
    val success: Boolean = false,
    val reason: String? = null,
    val steps: Int? = null,
    val time: Double? = null,
    @SerialName("run_id") val runId: String? = null,
)

@Serializable
data class IdleBody(val seconds: Int = 300)

@Serializable
data class LearnStatusDto(val success: Boolean = true, val learning: Boolean = false, @SerialName("demonstration_id") val demonstrationId: Int? = null, @SerialName("steps_count") val stepsCount: Int = 0)

@Serializable
data class DemonstrationsDto(val demonstrations: List<DemonstrationDto> = emptyList())

/** backend/models.py:Demonstration.to_dict */
@Serializable
data class DemonstrationDto(
    val id: Int,
    val name: String? = null,
    val description: String? = null,
    @SerialName("autonomy_level") val autonomyLevel: String? = null,
    @SerialName("attempt_count") val attemptCount: Int = 0,
    @SerialName("success_count") val successCount: Int = 0,
    val steps: List<JsonElement> = emptyList(),
)

@Serializable
data class StartRecordingBody(val name: String? = null)

@Serializable
data class AnswerBody(@SerialName("question_id") val questionId: JsonElement, val answer: String)

/** The JSON value of a field as text, for ids that arrive as numbers or strings. */
fun JsonElement?.asText(): String? = (this as? JsonPrimitive)?.contentOrNull

/**
 * Whether a health status says the service works. backend/app.py's checks answer up, down,
 * degraded or busy; "busy" is a service whose workers are occupied and answered late, not one
 * that is down. A word this app does not know counts as not working.
 */
fun serviceAnswers(status: String?): Boolean =
    status?.lowercase(java.util.Locale.ROOT) in setOf("ok", "healthy", "connected", "up", "running", "busy")
