package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

/**
 * Video to GIF (the Media page's Make GIF, api/videoGifService.js): an animated GIF of a stretch
 * of a library video, filed as a new document under Videos / GIF. The source is never changed.
 * The conversion runs inside the request (the backend allows ffmpeg 180 s), so [convert] waits.
 */
interface VideoGifApi {
    /** backend/api/video_gif_api.py:gif_limits (services/video_to_gif.py:limits_dict) */
    @GET("api/video-gif/limits")
    suspend fun limits(): Response<Envelope<GifLimitsDto>>

    /**
     * backend/api/video_gif_api.py:probe. The source's facts, the settings suggested for it and
     * every crop with its sizes. Options given are kept in the suggestion as given.
     */
    @GET("api/video-gif/probe")
    suspend fun probe(
        @Query("document_id") documentId: Int,
        @Query("aspect") aspect: String? = null,
        @Query("start") start: Double? = null,
        @Query("duration") duration: Double? = null,
        @Query("fps") fps: Int? = null,
        @Query("width") width: Int? = null,
    ): Response<Envelope<GifProbeDto>>

    /** backend/api/video_gif_api.py:convert; 201 with the new document and its "gif" block. */
    @POST("api/video-gif/convert")
    suspend fun convert(@Body body: JsonObject): Response<Envelope<GifMadeDto>>
}

/** services/video_to_gif.py:GifLimits, the ranges a request is checked against, and ASPECTS. */
@Serializable
data class GifLimitsDto(
    @SerialName("default_duration_s") val defaultDurationS: Double? = null,
    @SerialName("max_duration_s") val maxDurationS: Double? = null,
    @SerialName("default_fps") val defaultFps: Int? = null,
    @SerialName("min_fps") val minFps: Int? = null,
    @SerialName("max_fps") val maxFps: Int? = null,
    @SerialName("default_width") val defaultWidth: Int? = null,
    @SerialName("min_width") val minWidth: Int? = null,
    @SerialName("max_width") val maxWidth: Int? = null,
    /** Width x height x frames a request may not exceed, whatever mix reaches it. */
    @SerialName("max_pixel_frames") val maxPixelFrames: Long? = null,
    /** Crop choices: "original", "1:1", "4:5", "9:16", "16:9". */
    val aspects: List<String> = emptyList(),
)

/** services/video_to_gif.py:SourceFacts.to_dict; sizes as displayed, [duration] in seconds. */
@Serializable
data class GifSourceDto(
    val duration: Double? = null,
    val width: Int? = null,
    val height: Int? = null,
    val fps: Double? = null,
    val aspect: String? = null,
    @SerialName("aspect_ratio") val aspectRatio: Double? = null,
)

/** services/video_to_gif.py:suggest_gif */
@Serializable
data class GifSuggestionDto(
    val start: Double? = null,
    val duration: Double? = null,
    val fps: Double? = null,
    val width: Int? = null,
    val height: Int? = null,
    val aspect: String? = null,
    @SerialName("crop_width") val cropWidth: Int? = null,
    @SerialName("crop_height") val cropHeight: Int? = null,
    val frames: Int? = null,
    @SerialName("estimated_bytes") val estimatedBytes: Long? = null,
    /** Measured on a short sample of this source when [ratioMeasured], else the fallback. */
    @SerialName("bytes_per_pixel_frame") val bytesPerPixelFrame: Double? = null,
    @SerialName("ratio_measured") val ratioMeasured: Boolean = false,
    /** Why each value was chosen, in the machine's words. */
    val notes: List<String> = emptyList(),
)

@Serializable
data class GifSizeDto(val label: String = "", val width: Int = 0, val height: Int = 0)

@Serializable
data class GifAspectDto(
    val id: String = "",
    @SerialName("crop_width") val cropWidth: Int? = null,
    @SerialName("crop_height") val cropHeight: Int? = null,
    val sizes: List<GifSizeDto> = emptyList(),
)

@Serializable
data class GifProbeDto(
    @SerialName("document_id") val documentId: Int? = null,
    val filename: String? = null,
    val source: GifSourceDto? = null,
    val suggestion: GifSuggestionDto? = null,
    val aspects: List<GifAspectDto> = emptyList(),
    val limits: GifLimitsDto? = null,
)

/** What the conversion wrote (video_to_gif.py:make_gif); the same values are in the document's metadata. */
@Serializable
data class GifInfoDto(
    @SerialName("size_bytes") val sizeBytes: Long? = null,
    val frames: Int? = null,
    val width: Int? = null,
    val height: Int? = null,
    val fps: Double? = null,
    val start: Double? = null,
    val duration: Double? = null,
    val loop: Boolean = true,
    val aspect: String? = null,
)

/**
 * The new GIF's document (backend/models.py:Document.to_dict) with the "gif" block. It is read
 * and saved like any library file: /api/files/document/<id>/download.
 */
@Serializable
data class GifMadeDto(
    val id: Int? = null,
    val filename: String = "",
    val type: String? = null,
    val size: Long? = null,
    @SerialName("folder_id") val folderId: Int? = null,
    val metadata: JsonObject? = null,
    @SerialName("uploaded_at") val uploadedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val gif: GifInfoDto? = null,
)

/**
 * The convert body. Options left null take the machine's suggestion for the source; [loop]
 * false plays once. Refused with INVALID_FIELD when an option is outside [GifLimitsDto].
 */
fun gifRequest(
    documentId: Int,
    start: Double? = null,
    duration: Double? = null,
    fps: Int? = null,
    width: Int? = null,
    aspect: String? = null,
    loop: Boolean = true,
): JsonObject {
    val fields = mutableMapOf<String, JsonElement>("document_id" to JsonPrimitive(documentId), "loop" to JsonPrimitive(loop))
    start?.let { fields["start"] = JsonPrimitive(it) }
    duration?.let { fields["duration"] = JsonPrimitive(it) }
    fps?.let { fields["fps"] = JsonPrimitive(it) }
    width?.let { fields["width"] = JsonPrimitive(it) }
    aspect?.let { fields["aspect"] = JsonPrimitive(it) }
    return JsonObject(fields)
}

/** video_to_gif.py:estimate_bytes, for a size estimate that follows the sliders without a request. */
fun estimatedGifBytes(width: Int, height: Int, frames: Int, bytesPerPixelFrame: Double): Long =
    (bytesPerPixelFrame * width * height * maxOf(1, frames)).toLong()
