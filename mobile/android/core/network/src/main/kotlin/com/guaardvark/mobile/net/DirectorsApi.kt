package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * The two directors' gates: Film Crew (backend/api/production_api.py, frontend/src/api/
 * productionService.js) and Music Video (backend/api/music_video_api.py, api/musicVideoService.js).
 * None is in auth_guard's lists. Every gate is a POST the person makes; the app never makes one
 * on its own.
 */
interface DirectorsApi {
    /** production_api.py:list_productions */
    @GET("api/production")
    suspend fun productions(): Response<ProductionsDto>

    /** production_api.py:get_production */
    @GET("api/production/{id}")
    suspend fun production(@Path("id") id: Int): Response<ProductionDto>

    /** production_api.py:get_production_subjects */
    @GET("api/production/{id}/subjects")
    suspend fun subjects(@Path("id") id: Int): Response<SubjectsDto>

    /** production_api.py:confirm_casting: 400 {error, incomplete_subjects} or {error, stale_subjects}. */
    @POST("api/production/{id}/casting/confirm")
    suspend fun confirmCasting(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** production_api.py:approve_storyboard: 409 {error, flagged_shots} until confirm_flagged is sent. */
    @POST("api/production/{id}/storyboard/approve")
    suspend fun approveStoryboard(@Path("id") id: Int, @Body body: ApproveStoryboardBody): Response<JsonObject>

    /** production_api.py:regenerate_shot: the storyboard gate's "no" for one frame. */
    @POST("api/production/{id}/storyboard/shot/{shot}/regenerate")
    suspend fun regenerateShot(@Path("id") id: Int, @Path("shot") shot: Int, @Body body: RegenerateShotBody): Response<JsonObject>

    /** production_api.py:retry_production */
    @POST("api/production/{id}/retry")
    suspend fun retryProduction(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** music_video_api.py:list_music_videos */
    @GET("api/music-video")
    suspend fun musicVideos(): Response<MusicVideosDto>

    /** music_video_api.py:get_music_video */
    @GET("api/music-video/{id}")
    suspend fun musicVideo(@Path("id") id: Int): Response<MusicVideoDto>

    /** music_video_api.py:approve: the cost gate. 409 before analysis, 503 without ComfyUI. */
    @POST("api/music-video/{id}/approve")
    suspend fun approveMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<MusicVideoDto>

    /** music_video_api.py:cancel_music_video */
    @POST("api/music-video/{id}/cancel")
    suspend fun cancelMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<MusicVideoDto>

    /** music_video_api.py:approve_held_cut */
    @POST("api/music-video/{id}/cut/{idx}/approve")
    suspend fun approveCut(@Path("id") id: Int, @Path("idx") idx: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<MusicVideoDto>

    /** music_video_api.py:rerender_held_cut */
    @POST("api/music-video/{id}/cut/{idx}/rerender")
    suspend fun rerenderCut(@Path("id") id: Int, @Path("idx") idx: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<MusicVideoDto>

    /** music_video_api.py:delete_music_video: clears the entry; a rendered output file stays. */
    @DELETE("api/music-video/{id}")
    suspend fun deleteMusicVideo(@Path("id") id: Int): Response<JsonObject>

    /** music_video_api.py:update_music_video: {name} for a rename. */
    @PATCH("api/music-video/{id}")
    suspend fun updateMusicVideo(@Path("id") id: Int, @Body body: JsonObject): Response<MusicVideoDto>

    /** music_video_api.py:analyze: Continue & Analyze, Retry Analysis. */
    @POST("api/music-video/{id}/analyze")
    suspend fun analyzeMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** music_video_api.py:revise: back to plan review keeping rendered clips (Edit & Re-render Changes). */
    @POST("api/music-video/{id}/revise")
    suspend fun reviseMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<MusicVideoDto>

    /** music_video_api.py:replan: Re-render Everything. */
    @POST("api/music-video/{id}/replan")
    suspend fun replanMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** music_video_api.py:reassemble: Assemble again. */
    @POST("api/music-video/{id}/reassemble")
    suspend fun reassembleMusicVideo(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>
}

@Serializable
data class ProductionsDto(val productions: List<ProductionSummaryDto> = emptyList())

@Serializable
data class ProductionSummaryDto(
    val id: Int,
    val name: String = "",
    val status: String? = null,
    @SerialName("current_stage") val currentStage: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    /** production_api.py:_gpu_wait: {stage, reason, since} while the stage waits for the card; null otherwise. */
    @SerialName("gpu_wait") val gpuWait: JsonObject? = null,
) {
    val waitingForGpu: Boolean get() = gpuWait != null
}

@Serializable
data class CuratorAdvice(val verdict: String? = null, val reason: String? = null)

@Serializable
data class ShotDto(
    val id: Int,
    @SerialName("scene_number") val sceneNumber: Int? = null,
    @SerialName("shot_number") val shotNumber: Int? = null,
    val description: String? = null,
    val approved: Boolean = false,
    @SerialName("approved_by") val approvedBy: String? = null,
    @SerialName("curator_advice") val curatorAdvice: CuratorAdvice? = null,
    @SerialName("storyboard_image_url") val storyboardImageUrl: String? = null,
    @SerialName("regen_count") val regenCount: Int? = null,
    @SerialName("character_name") val characterName: String? = null,
    @SerialName("dialogue_text") val dialogueText: String? = null,
    /** At the storyboard gate: the picture was made with other image LoRAs than the ones now chosen. */
    @SerialName("image_loras_stale") val imageLorasStale: Boolean = false,
    /** A talking shot's lip-sync record, when it has one. */
    @SerialName("lip_sync") val lipSync: JsonObject? = null,
) {
    /** StoryboardGrid.jsx:isCuratorFlagged: rendering it needs a yes from a person. */
    val curatorFlagged: Boolean get() = curatorAdvice?.verdict == "flag" && !(approved && approvedBy == "person")
}

@Serializable
data class FinalVideoDto(@SerialName("document_id") val documentId: Int? = null, val filename: String? = null, val url: String? = null)

@Serializable
data class ProductionDto(
    val id: Int,
    val name: String = "",
    val status: String? = null,
    @SerialName("current_stage") val currentStage: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("error_blob") val errorBlob: JsonElement? = null,
    @SerialName("final_video") val finalVideo: FinalVideoDto? = null,
    val shots: List<ShotDto> = emptyList(),
    /** production_api.py:_gpu_wait: {stage, reason, since} while the stage waits for the card; null otherwise. */
    @SerialName("gpu_wait") val gpuWait: JsonObject? = null,
) {
    val failed: Boolean get() = status?.startsWith("failed") == true

    /** Why the stage waits for the card, in the machine's words; null when it is not waiting. */
    val gpuWaitReason: String? get() = gpuWait?.let { it.str("reason") ?: "" }

    /** ProductionDetail.jsx's errText, without the fallback the screen words itself. */
    val errorText: String?
        get() = when (val b = errorBlob) {
            is JsonObject -> b.str("error") ?: b.str("message")
            is JsonPrimitive -> b.contentOrNull
            else -> null
        }

    /** The 5 s poll stops at a gate, when finished and when failed (FilmCrewPage.jsx). */
    val active: Boolean get() = !failed && status != "complete" && currentStage != "casting" && currentStage != "awaiting_approval"
}

@Serializable
data class SubjectsDto(val subjects: List<SubjectDto> = emptyList())

@Serializable
data class SubjectDto(
    val id: Int,
    val name: String = "",
    val kind: String? = null,
    @SerialName("lora_path") val loraPath: String? = null,
    @SerialName("training_status") val trainingStatus: String? = null,
    @SerialName("cast_required") val castRequired: Boolean? = null,
) {
    /** CastingPanel.jsx:subjectReady without a choice made in the form (choices stay in the web UI). */
    val ready: Boolean
        get() = !(castRequired ?: (kind == "character")) || loraPath != null || trainingStatus in setOf("training", "trained")
}

@Serializable
data class ApproveStoryboardBody(@SerialName("confirm_flagged") val confirmFlagged: Boolean = false)

@Serializable
data class RegenerateShotBody(@SerialName("prompt_override") val promptOverride: String? = null)

@Serializable
data class MusicVideosDto(@SerialName("music_videos") val musicVideos: List<MusicVideoDto> = emptyList())

@Serializable
data class EstimateDto(@SerialName("estimated_human") val estimatedHuman: String? = null, @SerialName("clips_to_generate") val clipsToGenerate: Int? = null)

@Serializable
data class ClipReviewDto(val state: String? = null, val reasons: List<String> = emptyList())

@Serializable
data class ClipDto(
    val index: Int,
    val status: String? = null,
    val review: ClipReviewDto? = null,
    val rerenders: Int? = null,
    val prompt: String? = null,
    val kind: String? = null,
    val locked: Boolean = false,
    @SerialName("storyboard_path") val storyboardPath: String? = null,
    @SerialName("clip_path") val clipPath: String? = null,
    @SerialName("duration_seconds") val durationSeconds: Double? = null,
    /** Why the cut failed, when its status is "failed". */
    val error: String? = null,
    /** lip_sync_score.py: {state, ...} for a cut with a singer on camera. */
    @SerialName("lip_sync") val lipSync: JsonObject? = null,
) {
    val held: Boolean get() = review?.state == "needs_review"

    /** in_sync, correctable, offset, low, no_face or not_scored; null when the cut was not scored. */
    val lipSyncState: String? get() = (lipSync?.get("state") as? JsonPrimitive)?.contentOrNull

    /** music_video_api.py: a rendered cut that is off the voice can be rendered again without being held. */
    val offVoice: Boolean get() = status == "done" && lipSyncState in setOf("offset", "low")
}

/** One cut of the plan (music_video_service: start_s, end_s, energy, section_label; sung lines when a singer is on camera). */
@Serializable
data class CutPlanDto(
    val index: Int? = null,
    @SerialName("start_s") val startS: Double? = null,
    @SerialName("end_s") val endS: Double? = null,
    val start: Double? = null,
    val end: Double? = null,
    val energy: Double? = null,
    @SerialName("section_label") val sectionLabel: String? = null,
    val section: String? = null,
    val kind: String? = null,
    val sung: String? = null,
)

@Serializable
data class SongSectionDto(val label: String? = null)

@Serializable
data class SongAnalysisDto(
    @SerialName("tempo_bpm") val tempoBpm: Double? = null,
    @SerialName("beat_count") val beatCount: Int? = null,
    @SerialName("bar_count") val barCount: Int? = null,
    @SerialName("duration_seconds") val durationSeconds: Double? = null,
    val sections: List<SongSectionDto> = emptyList(),
)

@Serializable
data class MvStageDetailDto(@SerialName("clip_count") val clipCount: Int? = null)

/** music_video_progress.py: one stage row. */
@Serializable
data class MvStageDto(
    val key: String = "",
    val label: String? = null,
    val state: String? = null,
    val pct: Double? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    val message: String? = null,
    val detail: MvStageDetailDto? = null,
)

@Serializable
data class MvCurrentClipDto(
    val index: Int? = null,
    val position: Int? = null,
    @SerialName("substage_label") val substageLabel: String? = null,
    val step: Int? = null,
    val steps: Int? = null,
    val queued: Boolean = false,
    val pct: Double? = null,
)

/** music_video_progress.py:compute_progress */
@Serializable
data class MvProgressDto(
    @SerialName("overall_pct") val overallPct: Double? = null,
    val stage: String? = null,
    val stages: List<MvStageDto>? = null,
    @SerialName("current_clip") val currentClip: MvCurrentClipDto? = null,
    @SerialName("eta_seconds") val etaSeconds: Double? = null,
    @SerialName("eta_basis") val etaBasis: String? = null,
    @SerialName("elapsed_seconds") val elapsedSeconds: Double? = null,
)

/** music_video_api.py:_mv_dict, the fields the phone shows. */
@Serializable
data class MusicVideoDto(
    val id: Int,
    val name: String = "",
    val status: String? = null,
    @SerialName("current_stage") val currentStage: String? = null,
    @SerialName("cut_count") val cutCount: Int = 0,
    @SerialName("clip_count") val clipCount: Int = 0,
    @SerialName("clips_done") val clipsDone: Int = 0,
    @SerialName("clips_needing_review") val clipsNeedingReview: Int = 0,
    @SerialName("cuts_to_render") val cutsToRender: Int? = null,
    @SerialName("output_document_id") val outputDocumentId: Int? = null,
    @SerialName("error_blob") val errorBlob: JsonElement? = null,
    val clips: List<ClipDto> = emptyList(),
    val estimate: EstimateDto? = null,
    val progress: MvProgressDto? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("style_prompt") val stylePrompt: String? = null,
    @SerialName("project_name") val projectName: String? = null,
    @SerialName("cut_plan") val cutPlan: List<CutPlanDto> = emptyList(),
    @SerialName("song_analysis") val songAnalysis: SongAnalysisDto? = null,
    @SerialName("director_treatment") val directorTreatment: String? = null,
    @SerialName("user_treatment") val userTreatment: String? = null,
    @SerialName("planning_mode") val planningMode: String? = null,
    @SerialName("director_model") val directorModel: String? = null,
    @SerialName("keyframe_model") val keyframeModel: String? = null,
    @SerialName("i2v_model") val i2vModel: String? = null,
    @SerialName("use_lora_consistency") val useLoraConsistency: Boolean? = null,
    @SerialName("storyboard_generating") val storyboardGenerating: Boolean = false,
    /** Why the last storyboard run stopped, in the machine's words. */
    @SerialName("storyboard_error") val storyboardError: String? = null,
    /**
     * In the answer to approve and to a held cut's approve or re-render: false with [warning]
     * when the change was saved but its work could not be queued (pipeline_service.py).
     */
    val dispatched: Boolean? = null,
    val warning: String? = null,
) {
    val failed: Boolean get() = status?.startsWith("failed") == true

    /** The machine's warning when a gate's change was saved and its work was not queued; null when it was queued. */
    val unqueuedWarning: String? get() = warning?.takeIf { dispatched == false && it.isNotBlank() }
    val cancelled: Boolean get() = status?.startsWith("cancelled") == true || currentStage == "cancelled"
    val hasPlan: Boolean get() = cutCount > 0

    /** MusicVideoPage.jsx: approval shows only with a plan and an estimate. */
    val atGate: Boolean get() = currentStage == "awaiting_approval" && hasPlan && estimate != null
    val cancellable: Boolean get() = currentStage in setOf("analyzing", "awaiting_approval", "generating", "assembling") && !cancelled
    val active: Boolean get() = currentStage in setOf("analyzing", "generating", "assembling") && !failed && !cancelled
    val errorText: String? get() = (errorBlob as? JsonObject)?.str("error")

    /** The stage a failure names, else the status. */
    val errorStage: String? get() = (errorBlob as? JsonObject)?.str("stage") ?: status

    /** MusicVideoPage.isRunning: working right now. */
    val running: Boolean get() = currentStage in setOf("analyzing", "generating", "assembling") && !failed && !cancelled

    /** Finished, failed or cancelled with a plan: Revise and Re-render Everything are offered. */
    val reopenable: Boolean get() = hasPlan && (currentStage == "complete" || failed || cancelled)
}

private fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.contentOrNull

/** The flagged shots a 409 from approve_storyboard lists, or empty. */
fun flaggedShots(e: GxError): List<JsonObject> =
    ((e as? GxError.Server)?.body?.get("flagged_shots") as? kotlinx.serialization.json.JsonArray)
        ?.mapNotNull { runCatching { it.jsonObject }.getOrNull() }.orEmpty()

/** confirm_casting's 400: the error with the names CastingPanel.jsx appends. */
fun castingRefusal(e: GxError.Server): String {
    val list = (e.body?.get("incomplete_subjects") ?: e.body?.get("stale_subjects")) as? kotlinx.serialization.json.JsonArray
    val names = list?.mapNotNull { el ->
        val o = el as? JsonObject ?: return@mapNotNull null
        val n = o.str("name") ?: return@mapNotNull null
        o.str("training_status")?.let { "$n ($it)" } ?: n
    }.orEmpty()
    val msg = e.serverMessage ?: ""
    return if (names.isEmpty()) msg else "$msg: ${names.joinToString(", ")}"
}
