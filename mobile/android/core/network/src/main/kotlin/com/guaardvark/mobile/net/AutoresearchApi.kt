package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Autoresearch page (pages/AutoresearchPage.jsx; api/ragAutoresearchService.js), answered
 * by backend/api/rag_autoresearch_api.py and research_runs_api.py. Bare JSON bodies, no envelope.
 */
interface AutoresearchApi {
    @GET("api/autoresearch/status")
    suspend fun status(): Response<ArStatusDto>

    @GET("api/autoresearch/runs")
    suspend fun runs(): Response<ArRunsDto>

    /** One run with its report_md. */
    @GET("api/autoresearch/runs/{id}")
    suspend fun run(@Path("id") id: String): Response<ArRunDto>

    /** The run's ledger as TSV text. */
    @GET("api/autoresearch/runs/{id}/ledger")
    suspend fun ledger(@Path("id") id: String): Response<ResponseBody>

    /** {mode, budget_hours}; 422 when refused before anything was queued, 409 when a run is under way. */
    @POST("api/autoresearch/runs")
    suspend fun createRun(@Body body: JsonObject): Response<JsonObject>

    @POST("api/autoresearch/stop")
    suspend fun stop(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @GET("api/autoresearch/settings")
    suspend fun settings(): Response<JsonObject>

    @PUT("api/autoresearch/settings")
    suspend fun updateSettings(@Body body: JsonObject): Response<JsonObject>

    @POST("api/autoresearch/config/reset")
    suspend fun resetConfig(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** Answers {count}. */
    @POST("api/autoresearch/eval-pairs/regenerate")
    suspend fun regenerateEvalPairs(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @GET("api/autoresearch/promotions")
    suspend fun promotions(): Response<ArPromotionsDto>

    @POST("api/autoresearch/promotions/{id}/activate")
    suspend fun activatePromotion(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** {status: "nothing_active"} when there was nothing to put back. */
    @POST("api/autoresearch/promotions/revert")
    suspend fun revertPromotion(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @GET("api/autoresearch/metrics")
    suspend fun metrics(@Query("limit") limit: Int = 50): Response<ArMetricsDto>
}

@Serializable
data class ArStatusDto(
    @SerialName("active_run") val activeRun: ArRunDto? = null,
    @SerialName("current_parameter") val currentParameter: String? = null,
    @SerialName("code_keeps") val codeKeeps: List<PendingFixDto> = emptyList(),
    @SerialName("eval_pairs") val evalPairs: EvalPairsDto? = null,
    val judge: JudgeDto? = null,
    val running: Boolean = false,
)

@Serializable
data class EvalPairsDto(val active: Int = 0, @SerialName("not_indexed") val notIndexed: Int = 0)

@Serializable
data class JudgeDto(
    val independent: Boolean? = null,
    val problem: String? = null,
    @SerialName("answer_model") val answerModel: String? = null,
)

@Serializable
data class ArRunsDto(val runs: List<ArRunDto> = emptyList())

@Serializable
data class ArRunDto(
    val id: String,
    @SerialName("run_tag") val runTag: String? = null,
    val mode: String? = null,
    val status: String? = null,
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("ended_at") val endedAt: String? = null,
    @SerialName("experiments_completed") val experimentsCompleted: Int? = null,
    @SerialName("experiments_planned") val experimentsPlanned: Int? = null,
    @SerialName("baseline_score") val baselineScore: Double? = null,
    @SerialName("latest_score") val latestScore: Double? = null,
    @SerialName("best_tried_score") val bestTriedScore: Double? = null,
    @SerialName("halt_reason") val haltReason: String? = null,
    @SerialName("wall_clock_budget_s") val wallClockBudgetS: Double? = null,
    @SerialName("budget_remaining_s") val budgetRemainingS: Double? = null,
    @SerialName("report_md") val reportMd: String? = null,
)

@Serializable
data class ArPromotionsDto(val promotions: List<ArPromotionDto> = emptyList())

@Serializable
data class ArPromotionDto(
    val id: JsonElement,
    @SerialName("created_at") val createdAt: String? = null,
    val source: String? = null,
    val status: String? = null,
    @SerialName("is_active") val isActive: Boolean = false,
    @SerialName("composite_score") val compositeScore: Double? = null,
    val params: JsonElement? = null,
)

@Serializable
data class ArMetricsDto(val experiments: List<ArExperimentDto> = emptyList())

@Serializable
data class ArExperimentDto(
    val id: String,
    @SerialName("created_at") val createdAt: String? = null,
    val parameter: String? = null,
    @SerialName("new_value") val newValue: JsonElement? = null,
    val hypothesis: String? = null,
    val status: String? = null,
    val delta: Double? = null,
    @SerialName("proposal_source") val proposalSource: String? = null,
    @SerialName("judge_model") val judgeModel: String? = null,
    @SerialName("composite_score") val compositeScore: Double? = null,
    @SerialName("run_tag") val runTag: String? = null,
    @SerialName("retrieval_metrics") val retrievalMetrics: JsonObject? = null,
)
