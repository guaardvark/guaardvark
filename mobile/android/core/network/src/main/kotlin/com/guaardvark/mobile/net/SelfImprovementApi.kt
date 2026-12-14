package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Self-Improvement page (pages/SelfImprovementPage.jsx; api/selfImprovementService.js,
 * selfEditService.js and ragAutoresearchService.getStatus for the code keeps), answered by
 * backend/api/self_improvement_api.py and self_edit_api.py. Applying a fix and reverting a
 * self-edit write the machine's own code, so those need the machine or the key.
 */
interface SelfImprovementApi {
    @GET("api/self-improvement/status")
    suspend fun status(): Response<Envelope<SiStatusDto>>

    @POST("api/self-improvement/toggle")
    suspend fun toggle(@Body body: JsonObject): Response<JsonObject>

    @POST("api/self-improvement/lock-codebase")
    suspend fun lockCodebase(@Body body: JsonObject): Response<JsonObject>

    @GET("api/self-improvement/runs")
    suspend fun runs(@Query("limit") limit: Int = 50, @Query("offset") offset: Int = 0): Response<Envelope<SiRunsDto>>

    /** Dispatches the self-check to Celery: {task_id, status: "dispatched"}. */
    @POST("api/self-improvement/trigger")
    suspend fun trigger(@Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    @POST("api/self-improvement/scans/{id}/cancel")
    suspend fun cancelScan(@Path("id") id: Long, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** {waiting}; with detail=1 also {out_of_date, finished}. */
    @GET("api/self-improvement/pending-fixes/count")
    suspend fun countFixes(@Query("detail") detail: Int? = null): Response<Envelope<FixCountsDto>>

    @GET("api/self-improvement/pending-fixes")
    suspend fun fixes(@Query("limit") limit: Int = 100, @Query("status") status: String? = null): Response<Envelope<List<PendingFixDto>>>

    @POST("api/self-improvement/pending-fixes/{id}/approve")
    suspend fun approveFix(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    @POST("api/self-improvement/pending-fixes/{id}/reject")
    suspend fun rejectFix(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** 409 FIX_FILE_CHANGED without accept_changed_file when the file changed after the fix was written. */
    @POST("api/self-improvement/pending-fixes/{id}/apply")
    suspend fun applyFix(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** {only: "out_of_date"} rejects just those; answers {rejected}. */
    @POST("api/self-improvement/pending-fixes/reject-all")
    suspend fun rejectAll(@Body body: JsonObject): Response<Envelope<JsonObject>>

    /** Takes applied and rejected fixes off the list: {cleared}. */
    @POST("api/self-improvement/pending-fixes/clear")
    suspend fun clearFinished(@Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** self_edit_api.py: {edits: [...]} newest first. */
    @GET("api/self-edits")
    suspend fun selfEdits(@Query("limit") limit: Int = 50): Response<SelfEditsDto>

    /** 409 {conflicts: [path]} when a file changed again since; force puts it back anyway. */
    @POST("api/self-edits/{id}/revert")
    suspend fun revertSelfEdit(@Path("id") editOrGroup: String, @Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class SiStatusDto(
    val enabled: Boolean = false,
    @SerialName("codebase_locked") val codebaseLocked: Boolean = false,
    @SerialName("successful_runs") val successfulRuns: Int = 0,
    @SerialName("fixes_applied") val fixesApplied: Int = 0,
    @SerialName("last_run") val lastRun: SiRunDto? = null,
    /** A scan in flight, when the machine reports one (scanProgressState.scanStatusFromPayload). */
    val status: String? = null,
)

@Serializable
data class SiRunsDto(val runs: List<SiRunDto> = emptyList(), val total: Int = 0)

@Serializable
data class SiRunDto(
    val id: Long,
    val status: String? = null,
    val trigger: String? = null,
    val timestamp: String? = null,
    @SerialName("duration_seconds") val durationSeconds: Double? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("uncle_reviewed") val uncleReviewed: Boolean = false,
    @SerialName("uncle_feedback") val uncleFeedback: String? = null,
    @SerialName("changes_made") val changesMade: JsonElement? = null,
    @SerialName("test_results_before") val testResultsBefore: JsonElement? = null,
    @SerialName("scan_id") val scanId: Long? = null,
) {
    /** changes_made as lines: a string, or each entry's file or description. */
    val changes: List<String>
        get() = when (val c = changesMade) {
            is JsonArray -> c.map { e ->
                (e as? JsonPrimitive)?.contentOrNull
                    ?: (e as? JsonObject)?.let { o -> o.str("file") ?: o.str("description") }
                    ?: e.toString()
            }
            is JsonPrimitive -> listOfNotNull(c.contentOrNull?.takeIf { it.isNotBlank() })
            else -> emptyList()
        }

    val baseline: TestBaseline?
        get() = (testResultsBefore as? JsonObject)?.let { o ->
            val failures = (o["failures"] as? JsonArray).orEmpty().map { f ->
                (f as? JsonPrimitive)?.contentOrNull ?: (f as? JsonObject)?.let { it.str("test") ?: it.str("name") } ?: f.toString()
            }
            TestBaseline((o["return_code"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull(), (o["total_failures"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull() ?: 0, failures)
        }
}

data class TestBaseline(val returnCode: Int?, val totalFailures: Int, val failures: List<String>)

private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull

@Serializable
data class FixCountsDto(val waiting: Int = 0, @SerialName("out_of_date") val outOfDate: Int? = null, val finished: Int? = null)

@Serializable
data class PendingFixDto(
    val id: Int,
    val status: String? = null,
    val severity: String? = null,
    @SerialName("file_path") val filePath: String? = null,
    @SerialName("fix_description") val fixDescription: String? = null,
    @SerialName("proposed_diff") val proposedDiff: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("applied_at") val appliedAt: String? = null,
    @SerialName("reviewed_by") val reviewedBy: String? = null,
    @SerialName("reviewed_at") val reviewedAt: String? = null,
    @SerialName("review_notes") val reviewNotes: String? = null,
    @SerialName("run_id") val runId: Long? = null,
    val freshness: FreshnessDto? = null,
    val inbound: JsonObject? = null,
) {
    /** How a waiting fix stands against today's code; "current" when the machine says nothing. */
    val freshnessState: String get() = freshness?.state ?: "current"
    val inboundVerdict: String? get() = inbound?.str("verdict")
}

@Serializable
data class FreshnessDto(
    val state: String? = null,
    val reason: String? = null,
    val detail: String? = null,
    @SerialName("file_modified_at") val fileModifiedAt: String? = null,
)

@Serializable
data class SelfEditsDto(val edits: List<SelfEditDto> = emptyList())

@Serializable
data class SelfEditDto(
    val id: String,
    val group: String? = null,
    val status: String? = null,
    val title: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    val files: List<SelfEditFileDto> = emptyList(),
    val checks: List<SelfEditCheckDto> = emptyList(),
    @SerialName("restart_needed") val restartNeeded: Boolean = false,
    @SerialName("reload_needed") val reloadNeeded: Boolean = false,
    val error: String? = null,
)

@Serializable
data class SelfEditFileDto(val path: String = "")

@Serializable
data class SelfEditCheckDto(val check: String = "", val ok: Boolean = false, val detail: String? = null)
