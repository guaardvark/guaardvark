package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Infographic tab (components/images/InfographicGenerator.jsx, api/infographicService.js):
 * the models it renders with (backend/api/infographic_api.py), the batch it queues on the image
 * batch queue, and that queue and its batches read back through /api/batch-image
 * (backend/api/batch_image_generation_api.py), as the page reads them.
 */
interface InfographicApi {
    /** infographic_api.py:status: {ready, default_model, models} with no envelope. */
    @GET("api/infographic/status")
    suspend fun status(): Response<InfographicStatusDto>

    /** infographic_api.py:list_models, for the models dialog. */
    @GET("api/infographic/models")
    suspend fun models(): Response<InfographicStatusDto>

    /** infographic_api.py:queue_batch: 201 {success, batch_id, total_images, model}; 409 when the model is missing. */
    @POST("api/infographic/batch")
    suspend fun queue(@Body body: JsonObject): Response<InfographicQueuedDto>

    /** infographic_api.py:preview: the prompt the form becomes and the size; renders nothing. */
    @POST("api/infographic/preview")
    suspend fun preview(@Body body: JsonObject): Response<InfographicPreviewDto>

    /** batch_image_generation_api.py:get_image_batch_queue: image and infographic batches share one line. */
    @GET("api/batch-image/queue")
    suspend fun queueRows(): Response<Envelope<ImageQueueDto>>

    @GET("api/batch-image/status/{id}")
    suspend fun batch(@Path("id") id: String, @Query("include_results") results: String? = "true"): Response<Envelope<InfographicBatchDto>>

    /** Every batch on disk; the page keeps kind == "infographic". */
    @GET("api/batch-image/list")
    suspend fun batches(): Response<Envelope<BatchListDto>>

    @POST("api/batch-image/cancel/{id}")
    suspend fun cancel(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<Envelope<JsonObject>>

    /** Install, behind the models dialog's visible Install button; 409 while another download runs. */
    @POST("api/batch-image/models/download")
    suspend fun install(@Body body: JsonObject): Response<Envelope<JsonObject>>

    @GET("api/batch-image/models/download-status")
    suspend fun downloadStatus(): Response<Envelope<ModelDownloadDto>>
}

/** backend/services/infographic_generator.py:models, one row. [canvas] maps an aspect to [width, height]. */
@Serializable
data class InfographicModelDto(
    val id: String,
    val name: String? = null,
    val description: String? = null,
    val installed: Boolean = false,
    val gated: Boolean = false,
    @SerialName("size_gb") val sizeGb: Double? = null,
    val default: Boolean = false,
    @SerialName("license_note") val licenseNote: String? = null,
    @SerialName("crowded_at") val crowdedAt: Int? = null,
    val canvas: Map<String, List<Int>> = emptyMap(),
) {
    val shown: String get() = name ?: id
}

@Serializable
data class InfographicStatusDto(
    val ready: Boolean = false,
    @SerialName("default_model") val defaultModel: String? = null,
    val models: List<InfographicModelDto> = emptyList(),
)

@Serializable
data class InfographicQueuedDto(
    @SerialName("batch_id") val batchId: String,
    @SerialName("total_images") val totalImages: Int = 0,
    val model: String? = null,
)

@Serializable
data class InfographicPreviewDto(
    val prompt: String = "",
    val model: String? = null,
    @SerialName("model_name") val modelName: String? = null,
    val width: Int? = null,
    val height: Int? = null,
)

/** batch_image_generator.py:list_queue, one row. */
@Serializable
data class ImageQueueRowDto(
    @SerialName("batch_id") val batchId: String,
    val position: Int = 0,
    val status: String = "queued",
    @SerialName("total_images") val total: Int = 0,
    @SerialName("completed_images") val completed: Int = 0,
    @SerialName("failed_images") val failed: Int = 0,
    @SerialName("is_running") val isRunning: Boolean = false,
    @SerialName("display_name") val displayName: String? = null,
    val kind: String? = null,
    val error: String? = null,
    @SerialName("gpu_wait_reason") val gpuWaitReason: String? = null,
)

@Serializable
data class ImageQueueDto(val queue: List<ImageQueueRowDto> = emptyList())

@Serializable
data class BatchResultDto(
    @SerialName("prompt_id") val promptId: String? = null,
    val success: Boolean = false,
    @SerialName("image_path") val imagePath: String? = null,
    val error: String? = null,
    val metadata: JsonObject? = null,
) {
    val seed: Long? get() = (metadata?.get("seed_used") as? JsonPrimitive)?.longOrNull
    val title: String? get() = ((metadata?.get("infographic") as? JsonObject)?.get("title") as? JsonPrimitive)?.contentOrNull?.ifBlank { null }
    val fileName: String get() = (imagePath ?: "").replace('\\', '/').substringAfterLast('/')
}

/** get_batch_generation_status with include_results. */
@Serializable
data class InfographicBatchDto(
    @SerialName("batch_id") val batchId: String,
    val status: String = "queued",
    @SerialName("total_images") val total: Int = 0,
    @SerialName("completed_images") val completed: Int = 0,
    @SerialName("failed_images") val failed: Int = 0,
    val error: String? = null,
    @SerialName("display_name") val displayName: String? = null,
    val kind: String? = null,
    @SerialName("retry_data") val retryData: JsonObject? = null,
    @SerialName("gpu_wait_reason") val gpuWaitReason: String? = null,
    val failure: FailureDto? = null,
    val results: List<BatchResultDto> = emptyList(),
) {
    val running: Boolean get() = status in POLLABLE_BATCH_STATUSES

    /** resultsOf: the pictures that landed. */
    val images: List<BatchResultDto> get() = results.filter { it.success && !it.imagePath.isNullOrBlank() }

    /** The model the batch was sent with, for its "Rendering with" line. */
    val model: String? get() = ((retryData?.get("params") as? JsonObject)?.get("model") as? JsonPrimitive)?.contentOrNull

    /** The first spec's aspect, for the placeholders still to come. */
    val aspect: String? get() = (((retryData?.get("specs") as? JsonArray)?.firstOrNull() as? JsonObject)?.get("aspect") as? JsonPrimitive)?.contentOrNull
}

/** list_batch_generations, one row. */
@Serializable
data class BatchSummaryDto(
    @SerialName("batch_id") val batchId: String,
    @SerialName("display_name") val displayName: String? = null,
    val kind: String? = null,
    val status: String = "completed",
    @SerialName("total_images") val total: Int = 0,
    @SerialName("completed_images") val completed: Int = 0,
    @SerialName("failed_images") val failed: Int = 0,
    @SerialName("start_time") val startTime: String? = null,
    @SerialName("can_retry") val canRetry: Boolean = false,
    @SerialName("thumbnail_urls") val thumbnailUrls: List<String> = emptyList(),
) {
    /** The first picture as a small thumbnail ("/api/files/document/<id>/download" names the document). */
    val thumbnailPath: String?
        get() = thumbnailUrls.firstOrNull()?.let { u ->
            Regex("""/api/files/document/(\d+)/""").find(u)?.groupValues?.get(1)?.let { "api/files/thumbnail?document_id=$it&size=240" } ?: u
        }
}

@Serializable
data class BatchListDto(val batches: List<BatchSummaryDto> = emptyList())

/** The image downloader's run (get_download_status). */
@Serializable
data class ModelDownloadDto(
    @SerialName("is_downloading") val isDownloading: Boolean = false,
    @SerialName("current_model") val currentModel: String? = null,
    val progress: Double = 0.0,
    val status: String? = null,
    @SerialName("speed_mbps") val speedMbps: Double = 0.0,
    @SerialName("downloaded_gb") val downloadedGb: Double = 0.0,
    @SerialName("total_gb") val totalGb: Double = 0.0,
    val error: String? = null,
)

/** hooks/useImageBatchQueue.js POLLABLE_STATUSES and TERMINAL_BATCH_STATUSES. */
val POLLABLE_BATCH_STATUSES = setOf("queued", "pending", "running")
val TERMINAL_BATCH_STATUSES = setOf("completed", "error", "cancelled")

/** The batch image page's path for one picture of a batch (InfographicGenerator.jsx imageUrl). */
fun batchImagePath(batchId: String, imagePath: String, thumbnail: Boolean = false): String {
    val name = imagePath.replace('\\', '/').substringAfterLast('/')
    return "api/batch-image/image/$batchId/" + java.net.URLEncoder.encode(name, "UTF-8").replace("+", "%20") + if (thumbnail) "?thumbnail=true" else ""
}

/** INFOGRAPHIC_STYLES (api/infographicService.js) with their options.infographic keys. */
enum class InfographicStyle(val wire: String, val key: String) {
    EDITORIAL("editorial", "editorial"),
    FLAT_VECTOR("flat_vector", "flatVector"),
    PHOTO_REAL("photo_real", "photoReal"),
    COMIC("comic", "comic"),
}

/** INFOGRAPHIC_ASPECTS with their ratio and options.infographic key. */
enum class InfographicAspect(val wire: String, val ratio: Float, val key: String) {
    WIDE("16:9", 16f / 9f, "wide"),
    SQUARE("1:1", 1f, "square"),
    VERTICAL("9:16", 9f / 16f, "vertical"),
    PORTRAIT("4:5", 4f / 5f, "portrait"),
    LANDSCAPE("3:2", 3f / 2f, "landscape"),
    ;

    companion object {
        fun of(wire: String?) = entries.firstOrNull { it.wire == wire } ?: WIDE
    }
}

/** The form as the page holds it; [toUiConfig] is the page's formConfig(), so Adjust & Retry works in either. */
data class InfographicForm(
    val freeform: Boolean = false,
    val title: String = "",
    val scene: String = "",
    val footer: String = "",
    val hashtags: String = "",
    val callouts: String = "",
    val rawPrompt: String = "",
    val style: String = InfographicStyle.EDITORIAL.wire,
    val aspect: String = InfographicAspect.WIDE.wire,
    val model: String = "",
    val quantity: Int = 1,
    val seedText: String = "",
) {
    /** specFields: the form's own fields, by mode. */
    fun specFields(): JsonObject = buildJsonObject {
        if (freeform) {
            put("raw_prompt", rawPrompt)
        } else {
            put("title", title); put("scene", scene); put("footer", footer); put("hashtags", hashtags); put("callouts", callouts)
        }
        put("style", style); put("aspect", aspect); put("model", model)
    }

    fun toUiConfig(): JsonObject = buildJsonObject {
        put("mode", if (freeform) "freeform" else "structured")
        put("title", title); put("scene", scene); put("footer", footer); put("hashtags", hashtags); put("callouts", callouts)
        put("rawPrompt", rawPrompt); put("style", style); put("aspect", aspect); put("model", model)
        put("quantity", quantity); put("seedText", seedText)
    }

    /** batchRequest: the fields, the count, a typed seed when it is one, and the form as typed. */
    fun batchRequest(): JsonObject {
        val seed = parseSeed(seedText)
        return JsonObject(specFields() + buildJsonObject {
            put("quantity", quantity)
            if (seed != null) put("seed", seed)
            put("ui_config", toUiConfig())
        })
    }

    /** applySpec: a filed spec (InfographicSpec.record) into the form. */
    fun withSpec(spec: JsonObject?): InfographicForm {
        if (spec == null) return this
        fun s(k: String) = (spec[k] as? JsonPrimitive)?.contentOrNull
        fun list(k: String): List<String>? = (spec[k] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
        val raw = s("raw_prompt")
        var f = if (!raw.isNullOrEmpty()) copy(freeform = true, rawPrompt = raw) else copy(
            freeform = false,
            title = s("title") ?: "", scene = s("scene") ?: "", footer = s("footer") ?: "",
            hashtags = list("hashtags")?.joinToString(" ") { "#$it" } ?: s("hashtags") ?: "",
            callouts = list("callouts")?.joinToString("\n") ?: s("callouts") ?: "",
        )
        s("style")?.takeIf { it.isNotEmpty() }?.let { f = f.copy(style = it) }
        s("aspect")?.takeIf { it.isNotEmpty() }?.let { f = f.copy(aspect = it) }
        return f
    }

    /**
     * handleAdjustRetry for a whole batch: the filed spec first, then the form as it was typed on
     * top, so a snapshot missing a field still loads the spec's value. Null when the batch kept no
     * settings. The model is returned apart: it applies only while it is installed.
     */
    fun withRetry(retry: JsonObject?): Pair<InfographicForm, String?>? {
        retry ?: return null
        val params = retry["params"] as? JsonObject
        fun p(o: JsonObject?, k: String) = (o?.get(k) as? JsonPrimitive)
        var f = withSpec((retry["specs"] as? JsonArray)?.firstOrNull() as? JsonObject)
        var model = p(params, "model")?.contentOrNull
        f = f.copy(
            quantity = clampQuantity(p(params, "quantity")?.intOrNull ?: 1),
            seedText = p(params, "seed")?.contentOrNull ?: "",
        )
        (params?.get("ui_config") as? JsonObject)?.let { cfg ->
            fun c(k: String) = (cfg[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
            c("mode")?.let { f = f.copy(freeform = it == "freeform") }
            f = f.copy(
                title = c("title") ?: f.title, scene = c("scene") ?: f.scene, footer = c("footer") ?: f.footer,
                hashtags = c("hashtags") ?: f.hashtags, callouts = c("callouts") ?: f.callouts,
                rawPrompt = c("rawPrompt") ?: f.rawPrompt, seedText = c("seedText") ?: f.seedText,
            )
            c("style")?.takeIf { it.isNotEmpty() }?.let { f = f.copy(style = it) }
            c("aspect")?.takeIf { it.isNotEmpty() }?.let { f = f.copy(aspect = it) }
            c("model")?.takeIf { it.isNotEmpty() }?.let { model = it }
            p(cfg, "quantity")?.intOrNull?.let { f = f.copy(quantity = clampQuantity(it)) }
        }
        return f to model
    }
}

/** components/images/infographic/infographicForm.js, read the way the backend reads the form. */
object InfographicText {
    fun labelLines(callouts: String): List<String> = callouts.split('\n').map { it.trim() }.filter { it.isNotEmpty() }

    fun hashtagList(hashtags: String): List<String> = hashtags.replace(',', ' ').split(Regex("\\s+")).filter { it.isNotEmpty() }

    // "…", “…” and '…'. An apostrophe inside a word (DOESN'T) opens nothing.
    private val QUOTED = Regex("\"[^\"\\n]+\"|“[^”\\n]+”|(?<![A-Za-z])'[^'\\n]+'(?![A-Za-z])")

    fun quotedTextCount(rawPrompt: String): Int = QUOTED.findAll(rawPrompt).count()

    data class Lettered(val title: Boolean, val labels: Int, val footer: Boolean, val hashtags: Int)

    fun lettered(f: InfographicForm) = Lettered(f.title.isNotBlank(), labelLines(f.callouts).size, f.footer.isNotBlank(), hashtagList(f.hashtags).size)

    data class Crowded(val limit: Int, val model: InfographicModelDto, val alternative: InfographicModelDto?)

    /** More labels than the chosen model keeps apart, and an installed model without that limit. */
    fun crowded(models: List<InfographicModelDto>, modelId: String, labels: Int): Crowded? {
        val chosen = models.firstOrNull { it.id == modelId } ?: return null
        val limit = chosen.crowdedAt ?: return null
        if (labels < limit) return null
        val alt = models.firstOrNull { m -> m.installed && m.id != modelId && m.licenseNote == null && (m.crowdedAt == null || labels < m.crowdedAt) }
        return Crowded(limit, chosen, alt)
    }

    /** Why Generate is off, as a translation key; null when it can run. */
    fun blockedReason(f: InfographicForm, hasInstalled: Boolean): String? = when {
        !hasInstalled -> "images.infographic.blocked.noModel"
        f.model.isEmpty() -> "images.infographic.blocked.pickModel"
        f.freeform -> if (f.rawPrompt.isNotBlank()) null else "images.infographic.blocked.noPrompt"
        else -> if (f.scene.isNotBlank()) null else "images.infographic.blocked.noScene"
    }

    /** refreshStatus: keep a choice still installed, otherwise follow the default, else the first installed. */
    fun pickModel(status: InfographicStatusDto, wanted: String?): String {
        val installed = status.models.filter { it.installed }.map { it.id }
        return wanted?.takeIf { it in installed } ?: status.defaultModel ?: installed.firstOrNull() ?: ""
    }
}
