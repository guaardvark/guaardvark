package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * Long Take (LongTakePage, api/longTakeService.js): one continuous camera move, planned, then
 * its keyframes made, then rendered and joined. Each stage is started on its own and the take is
 * polled while its status is "running". Answers are bare objects (no envelope); a refusal is
 * {"error": text} with 400, 404 (unknown take) or 409 (a stage is running, or no plan yet).
 */
interface LongTakeApi {
    /** backend/api/long_shot_api.py:list_all; recent takes and what a new one can be asked with. */
    @GET("api/long-shot")
    suspend fun list(): Response<LongTakesDto>

    /** backend/api/long_shot_api.py:create; 202 with the take, its plan stage claimed. */
    @POST("api/long-shot")
    suspend fun create(@Body body: JsonObject): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:get_one */
    @GET("api/long-shot/{id}")
    suspend fun take(@Path("id") id: String): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:patch_plan; refused with 409 while a stage runs. */
    @PATCH("api/long-shot/{id}/plan")
    suspend fun patchPlan(@Path("id") id: String, @Body body: JsonObject): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:stop; answers the take as it is when nothing was running. */
    @POST("api/long-shot/{id}/stop")
    suspend fun stop(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:delete; {"deleted": id} */
    @DELETE("api/long-shot/{id}")
    suspend fun delete(@Path("id") id: String): Response<JsonObject>

    /** backend/api/long_shot_api.py:replan (202) */
    @POST("api/long-shot/{id}/replan")
    suspend fun replan(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:keyframes (202, GPU); body {only?: [index]} */
    @POST("api/long-shot/{id}/keyframes")
    suspend fun keyframes(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:segments (202, GPU); body {only?: [index], join?: true} */
    @POST("api/long-shot/{id}/segments")
    suspend fun segments(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<LongTakeDto>

    /** backend/api/long_shot_api.py:join (202, CPU); body {blend_frames?} */
    @POST("api/long-shot/{id}/join")
    suspend fun join(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<LongTakeDto>
}

/** backend/services/long_shot.py: the take's status words, plus [UNKNOWN] for one a newer machine adds. */
enum class LongTakeState(val wire: String?) {
    NEW("new"), RUNNING("running"), PLANNED("planned"), KEYFRAMES_READY("keyframes_ready"), DONE("done"),
    FAILED("failed"), STOPPED("stopped"), READY("ready"), UNKNOWN(null);

    companion object {
        fun of(status: String?): LongTakeState = entries.firstOrNull { it.wire != null && it.wire == status } ?: UNKNOWN
    }
}

/** A keyframe's or segment's own status. "stale": it has a file the plan no longer matches. */
enum class LongTakeRowState(val wire: String?) {
    PENDING("pending"), RUNNING("running"), DONE("done"), STALE("stale"), FAILED("failed"), UNKNOWN(null);

    companion object {
        fun of(status: String?): LongTakeRowState = entries.firstOrNull { it.wire != null && it.wire == status } ?: UNKNOWN
    }
}

/** long_shot.py STAGES, in the order a take goes through them. */
val LONG_TAKE_STAGES = listOf("plan", "keyframes", "segments", "join")

/** long_shot.py:segment_layout */
@Serializable
data class LongTakeLayoutDto(
    val segments: Int? = null,
    val keyframes: Int? = null,
    @SerialName("frames_per_segment") val framesPerSegment: Int? = null,
    val fps: Double? = null,
    @SerialName("segment_s") val segmentS: Double? = null,
    @SerialName("total_frames") val totalFrames: Int? = null,
    @SerialName("total_s") val totalS: Double? = null,
)

/** long_shot.py:render_estimate; [seconds] is wall-clock time for the render. */
@Serializable
data class LongTakeEstimateDto(
    val seconds: Double? = null,
    @SerialName("speed_profile") val speedProfile: String? = null,
    /** True only for a length, size and speed the machine has rendered and timed. */
    val measured: Boolean = false,
    @SerialName("card_vram_gb") val cardVramGb: Double? = null,
)

/** The running stage's last heartbeat; null when nothing runs or no worker has picked it up. */
@Serializable
data class LongTakeBeatDto(val phase: String? = null, @SerialName("age_s") val ageS: Double? = null)

@Serializable
data class LongTakeKeyframeDto(
    val index: Int = 0,
    /** Seconds into the take. */
    val t: Double? = null,
    val frame: String = "",
    /** "render" (a still of its own), "nest" (built from its neighbour) or "file" (a picture the person gave). */
    val source: String? = null,
    val status: String = "pending",
    val error: String? = null,
    /** The picture's path on the machine's port, or null until it is made. */
    val url: String? = null,
    @SerialName("can_nest") val canNest: Boolean = false,
    @SerialName("render_s") val renderS: Double? = null,
) {
    val state: LongTakeRowState get() = LongTakeRowState.of(status)
}

@Serializable
data class LongTakeSegmentDto(
    val index: Int = 0,
    val motion: String = "",
    val status: String = "pending",
    val error: String? = null,
    val seed: Long? = null,
    @SerialName("render_s") val renderS: Double? = null,
    /** Set for a take rendered segment by segment; a single-pass take has only the joined video. */
    val url: String? = null,
) {
    val state: LongTakeRowState get() = LongTakeRowState.of(status)
}

/** long_shot.py:choreograph, as long_shot_api.py:_view serves it. */
@Serializable
data class LongTakePlanDto(
    val title: String? = null,
    /** One of long_shot.py MOVES: push_in, pull_back, pan_left, pan_right, crane_up, crane_down, static, other. */
    val move: String? = null,
    val camera: String? = null,
    val look: String? = null,
    val motion: String? = null,
    val keyframes: List<LongTakeKeyframeDto> = emptyList(),
    val segments: List<LongTakeSegmentDto> = emptyList(),
)

/**
 * A take as long_shot_api.py:_view serves it. A row of [LongTakesDto.takes] has only id, title,
 * brief, duration, status, stage, the two dates and the joined video's path and URL.
 * [settings] stays JSON: the page sends back only the keys it changes.
 */
@Serializable
data class LongTakeDto(
    val id: String = "",
    val title: String? = null,
    val brief: String? = null,
    val style: String? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    val status: String = "new",
    /** The stage that runs, or ran last: one of [LONG_TAKE_STAGES]. */
    val stage: String? = null,
    val error: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    /** The queued stage's task, in a 202 answer. */
    @SerialName("task_id") val taskId: String? = null,
    val layout: LongTakeLayoutDto? = null,
    val settings: JsonObject? = null,
    val plan: LongTakePlanDto? = null,
    /** The joined video: its path on the machine's port. A machine that lists takes without it gives it on the take itself. */
    @SerialName("final_url") val finalUrl: String? = null,
    /** True when the plan changed after the video was joined. */
    @SerialName("final_stale") val finalStale: Boolean = false,
    @SerialName("raw_url") val rawUrl: String? = null,
    @SerialName("start_image_url") val startImageUrl: String? = null,
    @SerialName("end_image_url") val endImageUrl: String? = null,
    val estimate: LongTakeEstimateDto? = null,
    /** The take's shape and size among the offered ones; null for a size set by hand. */
    @SerialName("aspect_ratio") val aspectRatio: String? = null,
    val size: String? = null,
    val heartbeat: LongTakeBeatDto? = null,
    @SerialName("lightning_installed") val lightningInstalled: Boolean? = null,
    @SerialName("nest_model") val nestModel: String? = null,
) {
    val state: LongTakeState get() = LongTakeState.of(status)
    val running: Boolean get() = state == LongTakeState.RUNNING
}

@Serializable
data class LongTakeLengthDto(
    val segments: Int? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    @SerialName("total_frames") val totalFrames: Int? = null,
    /** estimates[ratio][size][speed]; null where the machine has no timing to estimate from. */
    val estimates: Map<String, Map<String, Map<String, LongTakeEstimateDto?>>> = emptyMap(),
)

@Serializable
data class LongTakeLimitsDto(
    @SerialName("min_s") val minS: Double? = null,
    @SerialName("max_s") val maxS: Double? = null,
    @SerialName("segment_s") val segmentS: Double? = null,
    val lengths: List<LongTakeLengthDto> = emptyList(),
)

@Serializable
data class LongTakeModelDto(val id: String = "", val label: String? = null)

/** A Cast Library member that holds a LoRA, with the image models it fits. */
@Serializable
data class LongTakeCastDto(val id: Int = 0, val name: String = "", val kind: String? = null, val models: List<String> = emptyList())

/** backend/api/long_shot_api.py:list_all */
@Serializable
data class LongTakesDto(
    @SerialName("long_shots") val takes: List<LongTakeDto> = emptyList(),
    val limits: LongTakeLimitsDto? = null,
    @SerialName("lightning_installed") val lightningInstalled: Boolean? = null,
    /** canvases[ratio][size] = [width, height]; sizes are "full", "draft" and "quick". */
    val canvases: Map<String, Map<String, List<Int>>> = emptyMap(),
    @SerialName("default_keyframe_model") val defaultKeyframeModel: String? = null,
    @SerialName("segment_model") val segmentModel: String? = null,
    @SerialName("keyframe_models") val keyframeModels: List<LongTakeModelDto> = emptyList(),
    val cast: List<LongTakeCastDto> = emptyList(),
    val nest: JsonObject? = null,
    val shift: JsonObject? = null,
)

/**
 * The body StartLongTakeDialog posts. [startImage] and [endImage] are library document ids or
 * file names; [runThrough] makes the keyframes and the render follow the plan on their own.
 */
fun longTakeRequest(
    brief: String,
    durationS: Double,
    style: String? = null,
    startImage: String? = null,
    endImage: String? = null,
    aspectRatio: String? = null,
    size: String? = null,
    runThrough: Boolean = false,
): JsonObject {
    val settings = listOfNotNull(aspectRatio?.let { "aspect_ratio" to JsonPrimitive(it) }, size?.let { "size" to JsonPrimitive(it) })
    val fields = mutableMapOf<String, JsonElement>("brief" to JsonPrimitive(brief.trim()), "duration_s" to JsonPrimitive(durationS))
    style?.trim()?.takeIf { it.isNotEmpty() }?.let { fields["style"] = JsonPrimitive(it) }
    startImage?.let { fields["start_image"] = JsonPrimitive(it) }
    endImage?.let { fields["end_image"] = JsonPrimitive(it) }
    if (settings.isNotEmpty()) fields["settings"] = JsonObject(settings.toMap())
    if (runThrough) fields["run_through"] = JsonPrimitive(true)
    return JsonObject(fields)
}

/** {only: [index]} for keyframes and segments: just those rows; null makes every one that is not done. */
fun longTakeOnly(indices: List<Int>?): JsonObject =
    if (indices == null) JsonObject(emptyMap()) else JsonObject(mapOf("only" to JsonArray(indices.map { JsonPrimitive(it) })))
