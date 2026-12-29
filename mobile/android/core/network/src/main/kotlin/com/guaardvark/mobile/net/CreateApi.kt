package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.Request
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import java.io.InputStream

/**
 * The generators behind the Plus button's Image, Video and Song, and the Media
 * page's Upscale. Each route names the backend function that answers it; the
 * bodies are built by the functions below as the web UI's pages build them.
 */
interface CreateApi {
    /** backend/api/batch_image_generation_api.py:list_models (BatchImageGeneratorPage loadImageModels) */
    @GET("api/batch-image/models")
    suspend fun imageModels(): Response<Envelope<ImageModelsDto>>

    /** backend/api/batch_image_generation_api.py:get_content_presets */
    @GET("api/batch-image/presets")
    suspend fun imagePresets(): Response<Envelope<ImagePresetsDto>>

    /** backend/api/batch_image_generation_api.py:validate_settings; starts no GPU work. */
    @POST("api/batch-image/validate-settings")
    suspend fun validateImageSettings(@Body body: JsonObject): Response<Envelope<ImageValidationDto>>

    /** backend/api/batch_image_generation_api.py:generate_from_prompts (201) */
    @POST("api/batch-image/generate/prompts")
    suspend fun generateImages(@Body body: JsonObject): Response<Envelope<ImageQueuedDto>>

    /** backend/api/batch_image_generation_api.py:get_batch_generation_status */
    @GET("api/batch-image/status/{id}")
    suspend fun imageStatus(@Path("id") id: String, @Query("include_results") results: String? = null): Response<Envelope<ImageStatusDto>>

    /** backend/api/batch_image_generation_api.py:cancel_batch_generation */
    @POST("api/batch-image/cancel/{id}")
    suspend fun cancelImages(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** backend/api/batch_video_generation_api.py:list_video_models */
    @GET("api/batch-video/models")
    suspend fun videoModels(): Response<Envelope<VideoModelsDto>>

    /** backend/api/batch_video_generation_api.py:generate_text_to_video_batch */
    @POST("api/batch-video/generate/text")
    suspend fun generateVideoFromText(@Body body: JsonObject): Response<Envelope<VideoQueuedDto>>

    /** backend/api/batch_video_generation_api.py:generate_image_to_video_batch */
    @POST("api/batch-video/generate/image")
    suspend fun generateVideoFromImages(@Body body: JsonObject): Response<Envelope<VideoQueuedDto>>

    /** backend/api/batch_video_generation_api.py:get_batch_status */
    @GET("api/batch-video/status/{id}")
    suspend fun videoStatus(@Path("id") id: String): Response<Envelope<VideoStatusDto>>

    /** backend/api/batch_video_generation_api.py:get_queue */
    @GET("api/batch-video/queue")
    suspend fun videoQueue(): Response<Envelope<VideoQueueDto>>

    /** backend/api/batch_video_generation_api.py:cancel_batch (the queue panel's cancel) */
    @POST("api/batch-video/batch/{id}/cancel")
    suspend fun cancelVideo(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** backend/api/audio_foundry_api.py:list_models; answers {success, plugin, models}, no envelope. */
    @GET("api/audio-foundry/models")
    suspend fun audioModels(): Response<AudioModelsDto>

    /** backend/api/audio_foundry_api.py:voices */
    @GET("api/audio-foundry/voices")
    suspend fun audioVoices(): Response<JsonObject>

    /** backend/api/audio_foundry_api.py:generate_music; 202 {job_id} with async, or the finished result. */
    @POST("api/audio-foundry/generate/music")
    suspend fun generateMusic(@Body body: JsonObject): Response<JsonObject>

    /** backend/api/audio_foundry_api.py:generate_fx */
    @POST("api/audio-foundry/generate/fx")
    suspend fun generateFx(@Body body: JsonObject): Response<JsonObject>

    /** backend/api/audio_foundry_api.py:generate_voice */
    @POST("api/audio-foundry/generate/voice")
    suspend fun generateVoice(@Body body: JsonObject): Response<JsonObject>

    /** backend/api/audio_foundry_api.py:plan_music (ACE-Step 1.5's arrangement; renders nothing) */
    @POST("api/audio-foundry/plan-music")
    suspend fun planMusic(@Body body: JsonObject): Response<JsonObject>

    /** backend/api/audio_foundry_api.py:job_status */
    @GET("api/audio-foundry/jobs/{id}")
    suspend fun audioJob(@Path("id") id: String): Response<AudioJobDto>

    /** backend/api/audio_foundry_api.py:job_cancel */
    @POST("api/audio-foundry/jobs/{id}/cancel")
    suspend fun cancelAudioJob(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** backend/api/plugins_api.py:start_plugin, what a down service's message tells the person to do. */
    @POST("api/plugins/{id}/start")
    suspend fun startPlugin(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /**
     * backend/api/plugins_api.py:comfyui_install_start: ComfyUI where there is none yet. 202 with the
     * job's status; 409 (COMFYUI_INSTALL_REFUSED, or a Network Access refusal) when it is not taken.
     */
    @POST("api/plugins/comfyui/install")
    suspend fun installComfyui(@Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<ComfyInstallDto>>

    /** backend/api/plugins_api.py:comfyui_update_status: the install job as it goes, and how it ended. */
    @GET("api/plugins/comfyui/update/status")
    suspend fun comfyuiInstallStatus(): Response<Envelope<ComfyInstallDto>>

    /** backend/api/upscaling_api.py:list_models (proxied from the plugin) */
    @GET("api/upscaling/models")
    suspend fun upscaleModels(): Response<Envelope<JsonElement>>
}

/**
 * comfyui_update_service.get_status: `state` is idle, running, succeeded, failed, rolled_back or
 * needs_repair; an unknown word reads as ended without success.
 */
@Serializable
data class ComfyInstallDto(
    val state: String? = null,
    val percent: Double? = null,
    @SerialName("phase_label") val phaseLabel: String? = null,
    val message: String? = null,
) {
    val running: Boolean get() = state == "running"
    val succeeded: Boolean get() = state == "succeeded"
}

// ---------------------------------------------------------------------------
// Image (BatchImageGeneratorPage)

@Serializable
data class ImageModelDto(
    val id: String,
    val label: String? = null,
    val name: String? = null,
    val description: String? = null,
    val recommended: Boolean = false,
    @SerialName("is_downloaded") val isDownloaded: Boolean = true,
    @SerialName("size_gb") val sizeGb: Double? = null,
    val family: String? = null,
    val reason: String? = null,
) {
    val shown: String get() = label ?: name ?: id
}

@Serializable
data class ImageModelsDto(
    val models: List<ImageModelDto> = emptyList(),
    @SerialName("unavailable_models") val unavailable: List<ImageModelDto> = emptyList(),
    @SerialName("default_model") val defaultModel: String = AUTO_MODEL,
    @SerialName("auto_model") val autoModel: String? = null,
)

@Serializable
data class ImagePresetDto(val name: String, val label: String? = null, val description: String? = null)

@Serializable
data class ImagePresetsDto(
    val presets: Map<String, ImagePresetDto> = emptyMap(),
    val styles: List<String> = emptyList(),
    @SerialName("default_preset") val defaultPreset: String? = null,
    @SerialName("default_style") val defaultStyle: String = "realistic",
)

@Serializable
data class ImageValidationDto(
    @SerialName("is_valid") val isValid: Boolean = true,
    val warnings: List<String> = emptyList(),
    val errors: List<String> = emptyList(),
    val recommendations: List<String> = emptyList(),
)

@Serializable
data class ImageQueuedDto(
    @SerialName("batch_id") val batchId: String,
    val message: String? = null,
    @SerialName("prompt_count") val promptCount: Int = 0,
    val validation: ImageQueuedValidation? = null,
)

@Serializable
data class ImageQueuedValidation(val warnings: List<String> = emptyList())

/** backend/services/job_types.py:describe_failure */
@Serializable
data class FailureDto(
    val kind: String? = null,
    val label: String? = null,
    val message: String? = null,
    val action: String? = null,
    val retryable: Boolean = false,
    /** Seconds to wait before each retry, one entry per attempt worth making; empty when a retry cannot help. */
    @SerialName("retry_after_s") val retryAfterS: List<Double> = emptyList(),
    /** What a license refusal asks the person to acknowledge; shaped by the machine, shown on the web UI page. */
    val license: JsonElement? = null,
    /** COMFYUI_NOT_INSTALLED on a comfyui_down failure: there is no ComfyUI to start. */
    val code: String? = null,
    /** With [code]: whether the machine would take an Install now. */
    val installable: Boolean? = null,
)

@Serializable
data class ImageStatusDto(
    @SerialName("batch_id") val batchId: String,
    val status: String = "queued",
    @SerialName("total_images") val total: Int = 0,
    @SerialName("completed_images") val completed: Int = 0,
    @SerialName("failed_images") val failed: Int = 0,
    @SerialName("progress_percentage") val percent: Int = 0,
    val error: String? = null,
    @SerialName("gpu_wait_reason") val gpuWaitReason: String? = null,
    @SerialName("display_name") val displayName: String? = null,
    val failure: FailureDto? = null,
)

// ---------------------------------------------------------------------------
// Video (VideoGeneratorPage)

@Serializable
data class VideoCapsDto(
    val modes: List<String> = emptyList(),
    @SerialName("supports_t2v") val t2v: Boolean = false,
    @SerialName("supports_i2v") val i2v: Boolean = false,
    @SerialName("audio_out") val audioOut: Boolean = false,
    @SerialName("min_vram_gb") val minVramGb: Double? = null,
)

@Serializable
data class VideoModelDto(
    val id: String,
    val name: String = "",
    val description: String? = null,
    val type: String? = null,
    @SerialName("vram_mb") val vramMb: Long? = null,
    @SerialName("is_downloaded") val isDownloaded: Boolean = false,
    @SerialName("is_ready") val isReady: Boolean = false,
    @SerialName("missing_files") val missingFiles: List<String> = emptyList(),
    @SerialName("install_size_gb") val installSizeGb: Double? = null,
    val capabilities: VideoCapsDto = VideoCapsDto(),
    val active: Boolean = false,
    /** The machine's card has less memory than the model needs; a render with it is refused. */
    @SerialName("below_card_floor") val belowCardFloor: Boolean = false,
) {
    /** A generation entry; companions (VAE, encoders, LoRAs) carry no modes. */
    val generates: Boolean get() = capabilities.t2v || capabilities.i2v
}

@Serializable
data class VideoModelsDto(
    val models: List<VideoModelDto> = emptyList(),
    @SerialName("active_t2v") val activeT2v: String? = null,
    @SerialName("active_i2v") val activeI2v: String? = null,
    @SerialName("total_vram_mb") val totalVramMb: Double? = null,
)

@Serializable
data class GpuHintDto(@SerialName("gpu_busy") val busy: Boolean = false, val message: String? = null)

@Serializable
data class VideoQueuedDto(
    @SerialName("batch_id") val batchId: String,
    val status: String? = null,
    val gpu: GpuHintDto? = null,
)

@Serializable
data class VideoResultDto(
    @SerialName("item_id") val itemId: String? = null,
    val success: Boolean = false,
    @SerialName("video_path") val videoPath: String? = null,
    val error: String? = null,
    val failure: FailureDto? = null,
    /** The quality check's verdict on the clip: {state: "needs_review" | "approved", ...} when it was held. */
    val review: JsonObject? = null,
)

@Serializable
data class VideoStatusDto(
    @SerialName("batch_id") val batchId: String,
    val status: String = "queued",
    val stage: String? = null,
    @SerialName("progress_pct") val percent: Double? = null,
    @SerialName("total_videos") val total: Int = 0,
    @SerialName("completed_videos") val completed: Int = 0,
    @SerialName("failed_videos") val failed: Int = 0,
    /** Finished clips the quality check flagged, and those of them still waiting for a person; the batch still ends "completed". */
    @SerialName("flagged_videos") val flagged: Int = 0,
    @SerialName("needs_review_videos") val needsReview: Int = 0,
    val error: String? = null,
    val failure: FailureDto? = null,
    val results: List<VideoResultDto> = emptyList(),
)

@Serializable
data class VideoQueueRowDto(
    val position: Int = 0,
    @SerialName("batch_id") val batchId: String,
    val status: String = "",
    val stage: String? = null,
    @SerialName("progress_pct") val percent: Double? = null,
    @SerialName("total_videos") val total: Int = 0,
    @SerialName("completed_videos") val completed: Int = 0,
    @SerialName("is_running") val running: Boolean = false,
)

@Serializable
data class VideoQueueDto(val queue: List<VideoQueueRowDto> = emptyList())

// ---------------------------------------------------------------------------
// Audio (AudioFoundryPage)

@Serializable
data class PluginStateDto(val running: Boolean = false, val enabled: Boolean = false, val status: String? = null)

@Serializable
data class AudioModelDto(
    val id: String,
    val name: String = "",
    val description: String? = null,
    val group: String? = null,
    val installed: Boolean = false,
    @SerialName("size_gb") val sizeGb: Double? = null,
    /** "video": MiniMax Music 3 runs through ComfyUI, not the Audio Foundry sidecar. */
    val delegate: String? = null,
)

@Serializable
data class AudioModelsDto(
    val success: Boolean = true,
    val plugin: PluginStateDto = PluginStateDto(),
    val models: List<AudioModelDto> = emptyList(),
)

@Serializable
data class AudioProgressDto(val current: Int = 0, val total: Int = 0, val stage: String? = null)

/**
 * plugins/audio_foundry/service/jobs.py:Job, and the same shape for a MiniMax Music 3 job
 * (audio_foundry_api.py:job_status). [status] is queued, running, done, error or cancelled.
 * [result] has path, document_id and duration_s from either; the service adds sample_rate and
 * meta (with actual_output_format), MiniMax adds model, attribution and seed.
 */
@Serializable
data class AudioJobDto(
    val id: String? = null,
    val status: String = "queued",
    val error: String? = null,
    /** backend/services/job_types.py RenderErrorKind, when the failure has a known kind. */
    @SerialName("error_kind") val errorKind: String? = null,
    val progress: AudioProgressDto? = null,
    val result: JsonObject? = null,
)

// ---------------------------------------------------------------------------
// Request bodies, built as the web UI builds them.

const val AUTO_MODEL = "auto"

/** utils/batchImageSettings.js MAX_QUANTITY and clampQuantity. */
const val IMAGE_MAX_QUANTITY = 100

fun clampQuantity(value: Int): Int = value.coerceIn(1, IMAGE_MAX_QUANTITY)

/** utils/batchImageSettings.js IMAGE_MAX_SEED and parseImageSeed: a whole number, else none. */
const val IMAGE_MAX_SEED = 4294967295L

fun parseSeed(text: String): Long? = text.trim().takeIf { it.isNotEmpty() && it.all(Char::isDigit) }?.toLongOrNull()?.takeIf { it <= IMAGE_MAX_SEED }

/**
 * utils/batchImageSettings.js buildFinalPrompts: the whole text as one prompt, or
 * one prompt per non-empty line; Look & Feel appended after a comma; each prompt
 * repeated [quantity] times (no counter: the encoder would read it as content).
 */
fun buildPrompts(text: String, perLine: Boolean, lookAndFeel: String, quantity: Int): List<String> {
    val look = lookAndFeel.trim()
    val base = if (perLine) text.lines().map { it.trim() }.filter { it.isNotEmpty() } else listOfNotNull(text.trim().ifEmpty { null })
    val copies = clampQuantity(quantity)
    return base.flatMap { p -> List(copies) { if (look.isEmpty()) p else "$p, $look" } }
}

/** The Image options sheet, opening on BatchImageGeneratorPage's initial state. */
data class ImageOptions(
    val model: String = AUTO_MODEL,
    val style: String = "realistic",
    /** null is the page's "auto" content type (auto-detect). */
    val contentPreset: String? = null,
    val quantity: Int = 1,
    val lookAndFeel: String = "",
    val negativePrompt: String = "",
    val seed: String = "",
    val autoEnhance: Boolean = true,
    val enhanceAnatomy: Boolean = true,
    val enhanceFaces: Boolean = true,
    val enhanceHands: Boolean = true,
)

private fun obj(vararg pairs: Pair<String, JsonElement?>): JsonObject =
    JsonObject(pairs.filter { it.second != null }.associate { it.first to it.second!! })

private fun str(v: String?) = v?.let { JsonPrimitive(it) }
private fun num(v: Number?) = v?.let { JsonPrimitive(it) }
private fun bool(v: Boolean) = JsonPrimitive(v)

/**
 * The body startGeneration posts to /batch-image/generate/prompts, minus width,
 * height, steps and guidance: left out, the backend fills them from the model
 * family's own defaults (stills_defaults.resolve_stills_defaults), so a model
 * never runs with another family's size or steps.
 */
fun imageRequest(prompts: List<String>, o: ImageOptions): JsonObject = obj(
    "prompts" to JsonArray(prompts.map { JsonPrimitive(it) }),
    "model" to str(o.model),
    "style" to str(o.style),
    "seed" to num(parseSeed(o.seed)),
    "subject_ids" to JsonArray(emptyList()),
    "adapters" to JsonArray(emptyList()),
    "content_preset" to (str(o.contentPreset) ?: JsonNull),
    "auto_enhance" to bool(o.autoEnhance),
    "negative_prompt" to str(o.negativePrompt.trim()),
    "enhance_anatomy" to bool(o.enhanceAnatomy),
    "enhance_faces" to bool(o.enhanceFaces),
    "enhance_hands" to bool(o.enhanceHands),
    "director_mode" to bool(false),
    "preserve_order" to bool(true),
    "generate_thumbnails" to bool(true),
    "save_metadata" to bool(true),
)

/** The Video options sheet, opening on VideoGeneratorPage's initial state. */
data class VideoOptions(
    /** null: the machine's active model for the mode (resolve_active_video_model). */
    val model: String? = null,
    val lookAndFeel: String = "",
    val negativePrompt: String = "",
    val enhancePrompt: Boolean = true,
    val promptStyle: String = "cinematic",
    val seed: String = "",
)

/**
 * The text or image body VideoGeneratorPage posts. Frames, fps, size and steps
 * are left out so the backend applies the model's native clip defaults for this
 * card (video_model_registry.clip_defaults_for).
 */
fun videoRequest(text: String, startImages: List<String>, o: VideoOptions, aspectRatio: String? = null): JsonObject {
    val look = o.lookAndFeel.trim()
    val common = listOf(
        "model" to str(o.model),
        "prompt_style" to str(o.promptStyle),
        "enhance_prompt" to bool(o.enhancePrompt),
        "fidelity_mode" to bool(false),
        "high_consistency" to bool(false),
        "negative_prompt" to str(o.negativePrompt.trim().ifEmpty { null }),
        "seed" to num(parseSeed(o.seed)),
    )
    return if (startImages.isEmpty()) {
        val prompts = text.lines().map { it.trim() }.filter { it.isNotEmpty() }.map { if (look.isEmpty()) it else "$it, $look" }
        obj("prompts" to JsonArray(prompts.map { JsonPrimitive(it) }), *common.toTypedArray())
    } else {
        val motion = text.trim()
        obj(
            "image_paths" to JsonArray(startImages.map { JsonPrimitive(it) }),
            "aspect_ratio" to str(aspectRatio),
            "prompt" to JsonPrimitive(if (look.isNotEmpty() && motion.isNotEmpty()) "$motion, $look" else motion),
            *common.toTypedArray(),
        )
    }
}

/**
 * The clip shape for a start picture: whichever of 16:9, 9:16 and 1:1 is nearest its own
 * shape, so a square or upright picture is not cropped to a wide frame. Every image-to-video
 * model the machine lists renders these three (aspect_ratios in /api/batch-video/models, or
 * none declared, which takes any). Null when the size is unknown, leaving the model's default.
 */
fun nearestVideoAspect(width: Int?, height: Int?): String? {
    if (width == null || height == null || width <= 0 || height <= 0) return null
    val r = kotlin.math.ln(width.toDouble() / height)
    return listOf("16:9" to 16.0 / 9, "9:16" to 9.0 / 16, "1:1" to 1.0).minBy { kotlin.math.abs(kotlin.math.ln(it.second) - r) }.first
}

enum class SoundKind { MUSIC, FX, SPEECH }

/** AudioFoundryPage's controls for the three tabs, opening on its initial state. */
data class SoundOptions(
    val musicModel: String = "ace-step",
    /** Forces an instrumental; an empty Lyrics box is one too, except on ACE-Step 1.5, whose plan writes the words ([sungInstrumental]). */
    val instrumental: Boolean = false,
    val lyrics: String = "",
    val musicSeconds: Int = 60,
    val fxSeconds: Int = 10,
    val voiceId: String = DEFAULT_VOICE,
    /** The song's file: "wav" or "mp3" (192 kbit/s). Sent only where [songFormatOffered]. */
    val musicFormat: String = "wav",
) {
    companion object {
        const val DEFAULT_VOICE = "default"
        /** The page's sliders: music 10 to 240 s in steps of 10, effects 1 to 47 s. */
        val MUSIC_SECONDS = 10..240
        const val MUSIC_STEP = 10
        val FX_SECONDS = 1..47
    }
}

/** ACE-Step 1.5 renders only an arrangement the person has seen (arrangement_accepted). */
@Serializable
data class ArrangementDto(
    val caption: String = "",
    val lyrics: String? = null,
    val bpm: JsonElement? = null,
    val keyscale: String? = null,
    val timesignature: JsonElement? = null,
    @SerialName("vocal_language") val vocalLanguage: String? = null,
) {
    val bpmInt: Int? get() = (bpm as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()?.toInt()
    val meter: String? get() = (timesignature as? JsonPrimitive)?.contentOrNull
}

/** The Sound screen refilled from a song or effect made before: its tab, the text for the box, its settings, and an ACE-Step 1.5 song's plan. */
data class SoundRemake(val kind: SoundKind, val prompt: String, val options: SoundOptions, val arrangement: ArrangementDto?)

/**
 * AudioFoundryPage's retry_doc: what a finished sound was made with, from its document's metadata.
 * A Stable Audio file reopens the effects tab with its prompt and length. A song gets its length,
 * the instrumental switch and its words back; an ACE-Step 1.5 song also gets the arrangement that
 * was accepted, so Generate renders it again without planning it anew. Null when the metadata
 * names nothing to start from.
 */
fun soundRemake(meta: JsonObject, current: SoundOptions): SoundRemake? {
    fun text(o: JsonObject?, k: String) = (o?.get(k) as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim().orEmpty()
    fun number(o: JsonObject?, k: String) = (o?.get(k) as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()
    val planned = meta["arrangement"] as? JsonObject
    val backend = text(meta, "backend")
    val seconds = (number(meta, "requested_duration_s") ?: number(meta, "duration_s"))?.let { Math.round(it).toInt() }?.takeIf { it > 0 }
    if (backend.startsWith("stable_audio")) {
        val prompt = text(meta, "prompt").ifEmpty { return null }
        val fx = seconds?.coerceIn(SoundOptions.FX_SECONDS) ?: current.fxSeconds
        return SoundRemake(SoundKind.FX, prompt, current.copy(fxSeconds = fx), null)
    }
    val lyrics = text(meta, "lyrics").ifEmpty { text(planned, "lyrics") }.let { if (it == "[Instrumental]") "" else it }
    val instrumental = (meta["instrumental_only"] as? JsonPrimitive)?.booleanOrNull ?: false
    val music = seconds?.let { s -> (Math.round(s / SoundOptions.MUSIC_STEP.toDouble()) * SoundOptions.MUSIC_STEP).toInt().coerceIn(SoundOptions.MUSIC_SECONDS) } ?: current.musicSeconds
    val base = current.copy(instrumental = instrumental, lyrics = lyrics, musicSeconds = music)
    if (backend == "ace_step_1.5_turbo") {
        val caption = text(planned, "caption").ifEmpty { text(meta, "style_prompt") }.ifEmpty { return null }
        val plan = ArrangementDto(
            caption = caption,
            lyrics = lyrics,
            bpm = planned?.get("bpm"),
            keyscale = text(planned, "keyscale").ifEmpty { null },
            timesignature = planned?.get("timesignature"),
            vocalLanguage = text(planned, "vocal_language").ifEmpty { null },
        )
        return SoundRemake(SoundKind.MUSIC, text(meta, "style_prompt").ifEmpty { caption }, base.copy(musicModel = ACE_STEP_15), plan)
    }
    val prompt = text(meta, "style_prompt").ifEmpty { text(meta, "caption") }.ifEmpty { return null }
    val model = if (text(meta, "source") == "music_generation") text(meta, "model").ifEmpty { MINIMAX_MUSIC3 } else "ace-step"
    return SoundRemake(SoundKind.MUSIC, prompt, base.copy(musicModel = model), null)
}

/** MiniMax Music 3's catalog id (AudioFoundryPage MUSIC3_ID). */
const val MINIMAX_MUSIC3 = "minimax-music3-int8"

/** AudioFoundryPage's `instrumental`: the switch, or an empty Lyrics box on a model that does not write its own words. */
fun sungInstrumental(o: SoundOptions): Boolean = o.instrumental || (o.musicModel != ACE_STEP_15 && o.lyrics.isBlank())

/** AudioFoundryPage generateMusic, generateAudio("fx") and generateAudio("voice"), always async. */
fun soundRequest(kind: SoundKind, prompt: String, o: SoundOptions, arrangement: ArrangementDto? = null): JsonObject = when (kind) {
    SoundKind.FX -> obj("prompt" to str(prompt), "duration_s" to num(o.fxSeconds), "async" to bool(true))
    SoundKind.SPEECH -> obj(
        "text" to str(prompt), "backend" to str("auto"),
        "voice_id" to str(o.voiceId.takeIf { it != SoundOptions.DEFAULT_VOICE }),
        "async" to bool(true),
    )
    SoundKind.MUSIC -> {
        val ace15 = o.musicModel == ACE_STEP_15
        val instrumental = sungInstrumental(o)
        val lyrics = if (instrumental) null else (if (ace15) arrangement?.lyrics else o.lyrics)?.trim()?.ifEmpty { null }
        obj(
            "style_prompt" to str(if (ace15) arrangement?.caption?.trim() ?: prompt else prompt),
            "duration_s" to num(o.musicSeconds),
            "instrumental_only" to bool(instrumental),
            "lyrics" to str(lyrics),
            "model" to str(o.musicModel.takeIf { it != "ace-step" }),
            "arrangement_accepted" to (if (ace15) bool(true) else null),
            "bpm" to num(if (ace15) arrangement?.bpmInt?.takeIf { it > 0 } else null),
            "keyscale" to str(if (ace15) arrangement?.keyscale?.ifEmpty { null } else null),
            "timesignature" to str(if (ace15) arrangement?.meter?.ifEmpty { null } else null),
            "vocal_language" to str(if (ace15) arrangement?.vocalLanguage?.takeIf { it.isNotEmpty() && it != "unknown" } else null),
            // WAV is what the service writes when the field is absent, so only MP3 is said.
            "output_format" to str("mp3".takeIf { o.musicFormat == "mp3" && songFormatOffered(o.musicModel) }),
            "async" to bool(true),
        )
    }
}

/**
 * Whether a song from [musicModel] can be asked for as WAV or MP3 (AudioFoundryPage's File format
 * choice): the Audio Foundry models write either; MiniMax Music 3 writes FLAC whatever is asked.
 */
fun songFormatOffered(musicModel: String): Boolean = !musicModel.startsWith("minimax-music3")

/**
 * The file format a finished sound has: the service's own word for it (result.meta.actual_output_format),
 * else the extension of the path it wrote. Null when the job has no file.
 */
fun audioFileFormat(result: JsonObject?): String? {
    val meta = runCatching { result?.get("meta")?.jsonObject }.getOrNull()
    val said = (meta?.get("actual_output_format") as? JsonPrimitive)?.contentOrNull?.ifEmpty { null }
    val path = (result?.get("path") as? JsonPrimitive)?.contentOrNull
    return said ?: path?.substringAfterLast('/')?.substringAfterLast('.', "")?.lowercase()?.ifEmpty { null }
}

/** The plan-music body arrangeMusic sends. */
fun planRequest(prompt: String, o: SoundOptions): JsonObject = obj(
    "style_prompt" to str(prompt.trim()),
    "lyrics" to str(if (o.instrumental) "" else o.lyrics.trim()),
    "instrumental_only" to bool(o.instrumental),
    "duration_s" to num(o.musicSeconds),
    "model" to str(ACE_STEP_15),
)

const val ACE_STEP_15 = "ace-step-1.5"

/** The audio document a finished job (or an inline answer) registered: result.document_id. */
fun audioDocumentId(result: JsonObject?): Int? =
    (result?.get("document_id") as? JsonPrimitive)?.contentOrNull?.toIntOrNull()

/**
 * Kokoro's voices as (id, label) from GET /api/audio-foundry/voices:
 * {kokoro: {default, groups: [{label, voices: [{id, label, installed}]}]}}
 * (audioFoundryService.js getVoiceCatalog).
 */
fun kokoroVoices(v: JsonObject?): List<Pair<String, String>> {
    val groups = runCatching { v?.get("kokoro")?.jsonObject?.get("groups") as? JsonArray }.getOrNull() ?: return emptyList()
    return groups.flatMap { g ->
        val voices = runCatching { g.jsonObject["voices"] as? JsonArray }.getOrNull().orEmpty()
        voices.mapNotNull { x ->
            val o = x as? JsonObject ?: return@mapNotNull null
            val id = (o["id"] as? JsonPrimitive)?.contentOrNull ?: return@mapNotNull null
            id to ((o["label"] as? JsonPrimitive)?.contentOrNull ?: id)
        }
    }
}

// ---------------------------------------------------------------------------
// Refusals

/** Which web UI page installs a missing model: Manage models lives there. */
enum class CreateSurface(val webPath: String, val plugin: String) {
    IMAGE("/batch-images", "comfyui"),
    VIDEO("/video", "comfyui"),
    SOUND("/audio", "audio_foundry"),
    UPSCALE("/upscaling", "upscaling"),
    MODEL_3D("/image-to-3d", "comfyui"),
}

/**
 * Why a generator refused, in the backend's words, and the one action the web
 * UI offers for it: start the stopped service (the Plugins page's Start),
 * install ComfyUI where the machine has none, or install the model (Manage
 * models, on the web UI page). Never a retry another way.
 */
data class CreateFailure(
    val message: String,
    val label: String? = null,
    val action: String? = null,
    val kind: String? = null,
    /** The plugin to start: the backend said its service is down. */
    val startPlugin: String? = null,
    /** The model is not installed; Manage models on this web UI page installs it. */
    val installAt: String? = null,
    /**
     * ComfyUI is not on the machine and it would take an Install now. When the machine has none
     * and would not (a kept older copy, an install already running) this is false and so is
     * [startPlugin]: the message alone says what to do.
     */
    val installComfyui: Boolean = false,
) {
    companion object {
        private val NOT_INSTALLED = setOf("model_not_installed", "companion_missing")

        /** The code a refusal carries when the machine has no ComfyUI (comfyui_update_service.not_installed). */
        const val COMFYUI_NOT_INSTALLED = "COMFYUI_NOT_INSTALLED"

        /** [e] as a [CreateFailure], or null when it is a refusal [GxError.Refused] explains (key, network). */
        fun from(e: GxError, surface: CreateSurface): CreateFailure? {
            if (e !is GxError.Server) return null
            val b = e.body
            val err = b?.get("error")
            val details = (err as? JsonObject)?.get("details")?.asObj()
            // The video routes put the failure record in error.details, the image route in error.context.
            val failure = details?.get("failure")?.asObj() ?: (err as? JsonObject)?.get("context")?.asObj()?.get("failure")?.asObj()
            val kind = failure?.s("kind") ?: b?.s("error_kind")
            val detail = b?.s("detail")
            val hint = b?.s("message")?.takeIf { (err as? JsonPrimitive) != null }
            val message = listOfNotNull(e.serverMessage ?: detail, hint).distinct().joinToString(" ").ifEmpty { e.message ?: "" }
            val pluginDown = b?.get("plugin_running")?.let { (it as? JsonPrimitive)?.booleanOrNull } == false
            val serviceDown = pluginDown || kind == "service_down" || kind == "comfyui_down" ||
                (surface == CreateSurface.UPSCALE && e.status == 503 && message.contains("not running", ignoreCase = true))
            val plugin = when {
                !serviceDown -> null
                kind == "comfyui_down" -> "comfyui"
                else -> surface.plugin
            }
            val needsInstall = kind in NOT_INSTALLED || b?.s("needs_install") != null
            // Under error.code (the standard body), error_code (the flat one) or in the failure record.
            val noComfyui = COMFYUI_NOT_INSTALLED in listOf((err as? JsonObject)?.s("code"), b?.s("error_code"), failure?.s("code"))
            val installable = listOf(failure?.b("installable"), b?.b("installable"), details?.b("installable")).firstOrNull { it != null }
            return CreateFailure(
                message = message,
                label = failure?.s("label"),
                action = failure?.s("action")?.ifEmpty { null },
                kind = kind ?: if (noComfyui) "comfyui_down" else if (e.status == 409) "vram_busy" else null,
                // Nothing to start when there is no ComfyUI: Start could only fail.
                startPlugin = if (noComfyui) null else plugin,
                installAt = if (needsInstall) surface.webPath else null,
                installComfyui = noComfyui && installable != false,
            )
        }

        /** A job's own failure record (status JSON), for one that stopped after it was queued. */
        fun of(f: FailureDto?, fallback: String?, surface: CreateSurface): CreateFailure? {
            if (f == null && fallback.isNullOrBlank()) return null
            val kind = f?.kind
            val noComfyui = f?.code == COMFYUI_NOT_INSTALLED
            return CreateFailure(
                message = f?.message?.ifEmpty { null } ?: fallback ?: "",
                label = f?.label, action = f?.action?.ifEmpty { null }, kind = kind,
                startPlugin = when {
                    noComfyui -> null
                    kind == "comfyui_down" -> "comfyui"
                    kind == "service_down" -> surface.plugin
                    else -> null
                },
                installAt = if (kind in NOT_INSTALLED) surface.webPath else null,
                installComfyui = f?.code == COMFYUI_NOT_INSTALLED && f.installable != false,
            )
        }

        private fun JsonElement.asObj(): JsonObject? = runCatching { jsonObject }.getOrNull()
        private fun JsonObject.s(k: String): String? = runCatching { this[k]?.jsonPrimitive?.contentOrNull }.getOrNull()
        private fun JsonObject.b(k: String): Boolean? = runCatching { this[k]?.jsonPrimitive?.booleanOrNull }.getOrNull()
    }
}

// ---------------------------------------------------------------------------
// Upscaling (UpscalingPage, api/upscalingService.js)

/** backend/api/upscaling_api.py ALLOWED_IMAGE_EXTENSIONS and ALLOWED_VIDEO_EXTENSIONS. */
val UPSCALE_IMAGE_EXTENSIONS = setOf("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff")
val UPSCALE_VIDEO_EXTENSIONS = setOf("mp4", "mkv", "avi", "mov", "webm", "flv", "wmv")

fun upscalable(filename: String): Boolean = filename.substringAfterLast('.', "").lowercase().let { it in UPSCALE_IMAGE_EXTENSIONS || it in UPSCALE_VIDEO_EXTENSIONS }

/**
 * Sends a file to upscaling as UpscalingPage does: a still to /upscale/image
 * (upscale_image, answered with the finished file), a video to /upload
 * (upload_and_upscale, answered with the queued job). [model] null lets the
 * plugin pick its default. Returns the answer's data.
 */
suspend fun GxClient.upscale(
    name: String,
    mime: String?,
    length: Long?,
    model: String?,
    progress: TransferProgress? = null,
    open: () -> InputStream,
): JsonObject = withContext(Dispatchers.IO) {
    val ext = name.substringAfterLast('.', "").lowercase()
    val video = ext in UPSCALE_VIDEO_EXTENSIONS
    val path = if (video) "/api/upscaling/upload" else "/api/upscaling/upscale/image"
    if (length != null && length > MACHINE_UPLOAD_LIMIT_BYTES) {
        throw GxError.Server(413, "$name is ${length / 1048576} MB; the machine accepts files up to ${MACHINE_UPLOAD_LIMIT_BYTES / 1048576} MB.", "TOO_LARGE")
    }
    val body = MultipartBody.Builder().setType(MultipartBody.FORM)
        .addFormDataPart("file", name, StreamingBody((mime ?: "application/octet-stream").toMediaTypeOrNull(), length, progress, open))
        .apply { model?.let { addFormDataPart("model", it) } }
        .build()
    val url = address.apiBase.resolve(path.trimStart('/')) ?: error("bad base")
    try {
        httpOnce.newBuilder().readTimeout(330, java.util.concurrent.TimeUnit.SECONDS).build()
            .newCall(Request.Builder().url(url).post(body).build()).execute().use { r ->
                val answer = r.body.string()
                if (!r.isSuccessful) throw RefusalParser.parse(r.code, answer, path)
                GxJson.parseToJsonElement(answer).jsonObject["data"]?.let { runCatching { it.jsonObject }.getOrNull() } ?: JsonObject(emptyMap())
            }
    } catch (e: GxError) {
        throw e
    } catch (t: Throwable) {
        throw GxError.from(t)
    }
}

/**
 * The installed upscaling models from /api/upscaling/models: the plugin's
 * {downloaded: [{name, scale, ...}], available: [...], default_model}
 * (plugins/upscaling/service/model_manager.py:list_models). Only installed ones
 * are offered, as UpscalingPage's model select does.
 */
fun upscaleModelNames(data: JsonElement?): List<String> {
    val downloaded = (data as? JsonObject)?.get("downloaded") as? JsonArray ?: return emptyList()
    return downloaded.mapNotNull { (it as? JsonObject)?.get("name")?.jsonPrimitive?.contentOrNull }
}
