package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * VarkVid (VarkVidPage, api/varkvidService.js): plan a narrated video, read and change the
 * plan, render it. A plan, a render and a revision each start a tool job; the job is read at
 * [toolJob] and a render's stage at [progress]. Every model here takes a missing or null field,
 * so an older machine's answer still parses.
 */
interface VarkVidApi {
    /** backend/api/varkvid_api.py:status_route (services/varkvid/service.py:status) */
    @GET("api/varkvid/status")
    suspend fun status(): Response<Envelope<VarkVidStatusDto>>

    /** backend/api/varkvid_api.py:plan_route; 202 with the job, whose result.output is the plan. */
    @POST("api/varkvid/plan")
    suspend fun plan(@Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/varkvid_api.py:make_route; 202 with the job, its run_id and progress_key. */
    @POST("api/varkvid/make")
    suspend fun make(@Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/varkvid_api.py:review_route; what would stop the plan rendering, shot by shot. */
    @POST("api/varkvid/review")
    suspend fun review(@Body body: JsonObject): Response<Envelope<VarkVidReviewDto>>

    /** backend/api/varkvid_api.py:render_route; 202 with the job and its progress_key. */
    @POST("api/varkvid/render")
    suspend fun render(@Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/varkvid_api.py:runs_route; rendered runs only, newest first. */
    @GET("api/varkvid/runs")
    suspend fun runs(): Response<Envelope<VarkVidRunsDto>>

    /** backend/api/varkvid_api.py:run_route; a plan kept for review answers with empty shapes. */
    @GET("api/varkvid/runs/{id}")
    suspend fun run(@Path("id") id: String): Response<Envelope<VarkVidRunDto>>

    /** backend/api/varkvid_api.py:run_plan_route; body {plan}, for a run not yet rendered. */
    @PUT("api/varkvid/runs/{id}/plan")
    suspend fun savePlan(@Path("id") id: String, @Body body: JsonObject): Response<Envelope<VarkVidRunDto>>

    /** backend/api/varkvid_api.py:run_render_route */
    @POST("api/varkvid/runs/{id}/render")
    suspend fun renderRun(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<ToolJobDto>>

    /** backend/api/varkvid_api.py:run_revise_route; the changed plan is kept as a new run. */
    @POST("api/varkvid/runs/{id}/revise")
    suspend fun reviseRun(@Path("id") id: String, @Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/varkvid_api.py:progress_route */
    @GET("api/varkvid/progress/{key}")
    suspend fun progress(@Path("key") key: String): Response<Envelope<VarkVidProgressDto>>

    /** backend/api/varkvid_api.py:stop_route */
    @POST("api/varkvid/progress/{key}/stop")
    suspend fun stop(@Path("key") key: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** backend/api/varkvid_api.py:job_stop_route; 404 when the job is not a VarkVid job running there. */
    @POST("api/varkvid/jobs/{id}/stop")
    suspend fun stopJob(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /**
     * backend/api/tools_api.py:tool_job_status, a tool-endpoint route (the key, or network access
     * on the machine). 404 carries reason "restarted" or "unknown": tool jobs live in the backend's
     * memory. [waitS] holds the answer until the job ends, at most 60 s.
     */
    @GET("api/tools/jobs/{id}")
    suspend fun toolJob(@Path("id") id: String, @Query("wait_s") waitS: Int? = null): Response<Envelope<ToolJobDto>>
}

/** backend/services/tool_jobs.py:_Job.status, plus [UNKNOWN] for a word a newer machine may add. */
enum class ToolJobState(val wire: String?) {
    QUEUED("queued"), RUNNING("running"), DONE("done"), FAILED("failed"), UNKNOWN(null);

    /** The job has ended and its result will not change. An unknown word counts as still going. */
    val finished: Boolean get() = this == DONE || this == FAILED

    companion object {
        fun of(status: String?): ToolJobState = entries.firstOrNull { it.wire != null && it.wire == status } ?: UNKNOWN
    }
}

/**
 * backend/services/tool_jobs.py:_Job.snapshot. The VarkVid routes add [progressKey]
 * (render, make, run render, revise), [runId] (make, run render, revise) and [seconds] and
 * [document] (make).
 */
@Serializable
data class ToolJobDto(
    @SerialName("job_id") val jobId: String = "",
    val tool: String = "",
    val status: String = "queued",
    /** Set while a running job waits for the GPU; the status then reads "queued". */
    val note: String? = null,
    /** 0 to 100, for work that says how far it is. */
    val progress: Double? = null,
    /** A step before the work itself: "installing" while the machine downloads what the work needs. */
    val stage: String? = null,
    val created: Double? = null,
    @SerialName("elapsed_s") val elapsedS: Double? = null,
    val result: ToolResultDto? = null,
    @SerialName("progress_key") val progressKey: String? = null,
    @SerialName("run_id") val runId: String? = null,
    val seconds: Double? = null,
    val document: String? = null,
) {
    val state: ToolJobState get() = ToolJobState.of(status)
}

/**
 * backend/services/agent_tools.py:ToolResult.to_dict. [output] is the plan for a plan job, the
 * run (as [VarkVidRunDto]) for a render started from a plan card, and a sentence for make, run
 * render and revise, which carry their plan and run in [metadata] instead.
 */
@Serializable
data class ToolResultDto(
    val success: Boolean = false,
    val output: JsonElement? = null,
    val error: String? = null,
    val metadata: JsonObject? = null,
) {
    /** The plan as the machine wrote it, unknown keys kept, to post back unchanged. */
    val planJson: JsonObject? get() = (output as? JsonObject)?.takeIf { it["shots"] is JsonArray } ?: metadata?.get("plan") as? JsonObject
    val plan: VarkVidPlanDto? get() = planJson?.let(::varkVidPlan)
    val runId: String? get() = metadata.text("run_id") ?: (output as? JsonObject)?.takeIf { it["shapes"] is JsonObject }.text("id")
    /** True when the job stopped at a kept plan and rendered nothing. */
    val forReview: Boolean get() = (metadata?.get("review") as? JsonPrimitive)?.contentOrNull == "true"
    /** Shape to the video's path on the machine ("/api/varkvid/files/..."), once rendered. */
    val videos: Map<String, String>
        get() = (metadata?.get("videos") as? JsonObject)?.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { k to it } }?.toMap()
            ?: run?.shapes?.mapNotNull { (k, v) -> v.video?.let { k to it } }?.toMap().orEmpty()
    val run: VarkVidRunDto? get() = (output as? JsonObject)?.takeIf { it["shapes"] is JsonObject }?.let { runCatching { GxJson.decodeFromJsonElement<VarkVidRunDto>(it) }.getOrNull() }
    val text: String? get() = (output as? JsonPrimitive)?.contentOrNull
    /** backend/services/job_types.py RenderErrorKind, when the job failed for a known reason. */
    val errorKind: String? get() = metadata.text("error_kind")
}

private fun JsonObject?.text(key: String): String? = (this?.get(key) as? JsonPrimitive)?.contentOrNull

/** A plan read without throwing: null when it is not a plan at all. */
fun varkVidPlan(json: JsonObject): VarkVidPlanDto? = runCatching { GxJson.decodeFromJsonElement<VarkVidPlanDto>(json) }.getOrNull()

@Serializable
data class VarkVidVoiceDto(val id: String = "", val label: String? = null)

@Serializable
data class VarkVidVoiceGroupDto(val label: String = "", val voices: List<VarkVidVoiceDto> = emptyList())

@Serializable
data class VarkVidLookDto(
    val id: String = "",
    val label: String? = null,
    val dark: Boolean = false,
    val base: String? = null,
    val accent: String? = null,
    val blurb: String? = null,
)

@Serializable
data class VarkVidTrackDto(val id: String = "", val title: String? = null, val mood: String? = null)

@Serializable
data class VarkVidLimitsDto(
    @SerialName("brief_min") val briefMin: Int? = null,
    val brief: Int? = null,
    val facts: Int? = null,
    val notes: Int? = null,
)

/** backend/services/varkvid/service.py:status */
@Serializable
data class VarkVidStatusDto(
    /** Whether the machine can render at all (melt is installed). */
    val melt: Boolean = false,
    val shotcut: Boolean = false,
    /** "kokoro" (Audio Foundry is running) and "piper": what can read the script now. */
    val engines: Map<String, Boolean> = emptyMap(),
    /** Voice ids by engine: "saved", "kokoro", "piper". */
    val voices: Map<String, List<String>> = emptyMap(),
    @SerialName("saved_voices") val savedVoices: List<VarkVidVoiceDto> = emptyList(),
    @SerialName("voice_groups") val voiceGroups: List<VarkVidVoiceGroupDto> = emptyList(),
    /** The chat model that writes plans; null when none is set. */
    val model: String? = null,
    @SerialName("mood_looks") val moodLooks: Map<String, String> = emptyMap(),
    val looks: List<VarkVidLookDto> = emptyList(),
    val lengths: List<Int> = emptyList(),
    val templates: List<String> = emptyList(),
    val tracks: List<VarkVidTrackDto> = emptyList(),
    val limits: VarkVidLimitsDto? = null,
) {
    val canSpeak: Boolean get() = engines.values.any { it }
    val canRender: Boolean get() = melt && canSpeak
}

/** What a plan was asked with, kept in the plan as "asked" (service.py:start_video). */
@Serializable
data class VarkVidAskedDto(
    val brief: String? = null,
    val facts: String? = null,
    val seconds: Double? = null,
    val shapes: List<String> = emptyList(),
    val look: String? = null,
    val voice: String? = null,
    val track: String? = null,
    val document: String? = null,
    @SerialName("seconds_auto") val secondsAuto: Boolean = false,
)

@Serializable
data class VarkVidEstimateDto(val seconds: Double? = null, @SerialName("from_renders") val fromRenders: Int? = null)

/**
 * backend/services/varkvid/plan.py:normalise. A shot's fields depend on its template, so
 * [shots] stay JSON; [VarkVidShot] reads the ones every shot has. "level" in [notes] is
 * "changed" or "check".
 */
@Serializable
data class VarkVidPlanDto(
    val title: String? = null,
    val summary: String? = null,
    val mood: String? = null,
    val look: String? = null,
    val music: String? = null,
    val seconds: Double? = null,
    @SerialName("estimated_seconds") val estimatedSeconds: Double? = null,
    val shots: List<JsonObject> = emptyList(),
    val notes: List<JsonObject> = emptyList(),
    /** Speaker name to voice id for a conversation; absent for a single narrator. */
    val cast: JsonElement? = null,
    val estimate: VarkVidEstimateDto? = null,
    val asked: VarkVidAskedDto? = null,
) {
    val scenes: List<VarkVidShot> get() = shots.map(::VarkVidShot)
    val checks: List<JsonObject> get() = notes.filter { it.text("level") == "check" }
}

/** One shot of a plan: its layout ("template"), what is said and the words on screen. */
class VarkVidShot(val json: JsonObject) {
    val template: String? get() = json.text("template")
    val narration: String? get() = json.text("narration")
    val heading: String? get() = json.text("heading")
}

/** One rendered shape of a run. [project] is a path on the machine, of use only there. */
@Serializable
data class VarkVidShapeDto(
    val video: String? = null,
    val captions: String? = null,
    val poster: String? = null,
    val project: String? = null,
    val bytes: Long? = null,
)

/**
 * backend/services/varkvid/service.py:_describe. [plan] is kept as sent, so it can be edited
 * and posted back (savePlan, render) with keys this version does not know; [planned] reads it.
 */
@Serializable
data class VarkVidRunDto(
    val id: String = "",
    val title: String? = null,
    val summary: String? = null,
    /** Seconds since 1970, the run folder's last change. */
    val created: Double? = null,
    /** "wide" and "tall"; empty for a plan kept for review. */
    val shapes: Map<String, VarkVidShapeDto> = emptyMap(),
    val plan: JsonObject? = null,
) {
    val rendered: Boolean get() = shapes.isNotEmpty()
    val planned: VarkVidPlanDto? get() = plan?.let(::varkVidPlan)
}

@Serializable
data class VarkVidRunsDto(val runs: List<VarkVidRunDto> = emptyList())

@Serializable
data class VarkVidReviewDto(val problems: List<JsonObject> = emptyList())

/** service.py:_STAGE_CODES, plus [UNKNOWN]; [IDLE] is a key with no progress yet (code null). */
enum class VarkVidStage(val wire: String?) {
    IDLE(null), WAITING("waiting"), PLANNING("planning"), VOICE("voice"), DRAW("draw"), RENDER("render"), DONE("done"), UNKNOWN(null);

    companion object {
        fun of(code: String?): VarkVidStage = if (code == null) IDLE else entries.firstOrNull { it.wire == code } ?: UNKNOWN
    }
}

/** service.py:_set_progress. [share] is 0..1 over every shape; [stage] is the machine's sentence. */
@Serializable
data class VarkVidProgressDto(
    val stage: String = "",
    val code: String? = null,
    val share: Double = 0.0,
    val shape: String? = null,
    val position: Int? = null,
    val count: Int? = null,
) {
    val state: VarkVidStage get() = VarkVidStage.of(code)
}

// ---------------------------------------------------------------------------
// Request bodies, built as VarkVidPage builds them.

/** backend/services/varkvid/plan.py LENGTHS and render.py SHAPES; status.lengths is what the machine offers. */
val VARKVID_LENGTHS = listOf(30, 60, 90, 120)
val VARKVID_SHAPES = listOf("wide", "tall")

/** backend/api/varkvid_api.py ENGINES */
val VARKVID_ENGINES = listOf("auto", "kokoro", "piper")

data class VarkVidAsk(
    val brief: String,
    val facts: String = "",
    /** One of the offered lengths. Null lets make choose from the brief; plan then uses 60. */
    val seconds: Int? = null,
    val shapes: List<String> = listOf("wide"),
    val look: String? = null,
    /** A voice id from status.voices, or null for the machine's choice. */
    val voice: String? = null,
    /** A track id from status.tracks, "auto" or "none". */
    val track: String? = null,
)

private fun body(vararg pairs: Pair<String, JsonElement?>): JsonObject =
    JsonObject(pairs.filter { it.second != null }.associate { it.first to it.second!! })

private fun strings(v: List<String>) = JsonArray(v.map { JsonPrimitive(it) })

/** POST /plan. [previous] with [notes] changes that plan instead of starting over. */
fun varkVidPlanRequest(a: VarkVidAsk, notes: String = "", previous: JsonObject? = null): JsonObject = body(
    "brief" to JsonPrimitive(a.brief.trim()),
    "facts" to JsonPrimitive(a.facts),
    "notes" to JsonPrimitive(notes),
    "seconds" to a.seconds?.let { JsonPrimitive(it) },
    "shapes" to strings(a.shapes),
    "look" to a.look?.let { JsonPrimitive(it) },
    "previous" to previous,
)

/** POST /make. [review] stops once the plan is kept as a run; [document] is a library document id or exact filename. */
fun varkVidMakeRequest(a: VarkVidAsk, review: Boolean, document: String? = null): JsonObject = body(
    "brief" to JsonPrimitive(a.brief.trim()),
    "facts" to JsonPrimitive(a.facts),
    "seconds" to a.seconds?.let { JsonPrimitive(it) },
    "shapes" to strings(a.shapes),
    "look" to a.look?.let { JsonPrimitive(it) },
    "voice" to a.voice?.let { JsonPrimitive(it) },
    "track" to a.track?.let { JsonPrimitive(it) },
    "document" to document?.let { JsonPrimitive(it) },
    "review" to JsonPrimitive(review),
)

/** POST /render and POST /review: the plan as the machine sent it, with the person's edits. */
fun varkVidRenderRequest(plan: JsonObject, shapes: List<String> = listOf("wide"), voice: String? = null, engine: String = "auto", track: String? = null): JsonObject = body(
    "plan" to plan,
    "shapes" to strings(shapes),
    "voice" to voice?.let { JsonPrimitive(it) },
    "engine" to JsonPrimitive(engine),
    "track" to track?.let { JsonPrimitive(it) },
)

/** POST /runs/<id>/render: what is given replaces what the run was asked with. */
fun varkVidRunRenderRequest(voice: String? = null, track: String? = null, shapes: List<String>? = null): JsonObject = body(
    "voice" to voice?.let { JsonPrimitive(it) },
    "track" to track?.let { JsonPrimitive(it) },
    "shapes" to shapes?.let(::strings),
)

/** POST /runs/<id>/revise */
fun varkVidReviseRequest(instruction: String, review: Boolean): JsonObject = body(
    "instruction" to JsonPrimitive(instruction.trim()),
    "review" to JsonPrimitive(review),
)
