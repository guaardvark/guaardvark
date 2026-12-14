package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * Following the coding swarm (backend/api/swarm_api.py, a proxy to plugins/swarm/service/app.py;
 * frontend/src/api/swarmService.js) and training jobs (backend/api/training/routes.py,
 * frontend/src/api/trainingService.js), with the stop each page offers. Launching and building
 * datasets stay in the web UI.
 */
interface WorkApi {
    /** swarm_api.py:all_status: {data: {swarms, count}}; an offline service answers an empty list. */
    @GET("api/swarm/status")
    suspend fun swarms(): Response<Envelope<SwarmsDto>>

    /** swarm_api.py:cancel */
    @POST("api/swarm/cancel")
    suspend fun cancelSwarm(@Body body: SwarmIdBody): Response<Envelope<JsonObject>>

    /** training/routes.py:list_jobs: {data: [job]} */
    @GET("api/training/jobs")
    suspend fun trainingJobs(): Response<Envelope<List<TrainingJobDto>>>

    /** training/routes.py:cancel_job: pending or running only; 400 otherwise. */
    @POST("api/training/jobs/{id}/cancel")
    suspend fun cancelTraining(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>
}

@Serializable
data class SwarmIdBody(@SerialName("swarm_id") val swarmId: String)

@Serializable
data class SwarmsDto(val swarms: List<SwarmDto> = emptyList(), val count: Int = 0)

/** plugins/swarm/service/orchestrator.py:get_status */
@Serializable
data class SwarmDto(
    @SerialName("swarm_id") val swarmId: String,
    val status: String = "not_started",
    val error: String? = null,
    val tasks: List<SwarmTaskDto> = emptyList(),
    @SerialName("tasks_by_status") val tasksByStatus: Map<String, Int> = emptyMap(),
    @SerialName("running_count") val runningCount: Int = 0,
    @SerialName("elapsed_seconds") val elapsedSeconds: Double = 0.0,
    @SerialName("flight_mode") val flightMode: Boolean = false,
) {
    val running: Boolean get() = status == "running"

    /** SwarmPage.jsx: done and merged count as finished. */
    val doneCount: Int get() = (tasksByStatus["done"] ?: 0) + (tasksByStatus["merged"] ?: 0)
}

/** plugins/swarm/service/models.py:SwarmTask.to_dict */
@Serializable
data class SwarmTaskDto(
    val id: String,
    val title: String? = null,
    val status: String = "pending",
    val elapsed: String? = null,
    val error: String? = null,
)

/** backend/models.py:TrainingJob.to_dict, the fields the jobs tab shows. */
@Serializable
data class TrainingJobDto(
    val id: Int,
    val name: String? = null,
    @SerialName("base_model") val baseModel: String? = null,
    @SerialName("pipeline_stage") val pipelineStage: String? = null,
    val status: String = "pending",
    val progress: Double? = null,
    @SerialName("current_step") val currentStep: Int? = null,
    @SerialName("total_steps") val totalSteps: Int? = null,
    @SerialName("error_message") val errorMessage: String? = null,
)
