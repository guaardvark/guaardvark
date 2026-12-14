package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Video Editor (pages/VideoEditorPage.jsx, api/videoEditorService.js; backend/api/
 * video_editor_api.py proxying the video_editor plugin on 8207, and backend/services/
 * video_editor_projects.py for named projects) and the Video Text page (pages/
 * VideoTextOverlayPage.jsx, api/videoOverlayService.js; backend/api/video_overlay_api.py).
 * None of these routes is in auth_guard's lists. The plan result and project payloads are
 * the plugin's own JSON and are kept as [JsonObject] so a save writes back what was read.
 */
interface EditorApi {
    /** video_overlay_api.py:list_videos: newest first, Document.to_dict plus thumbnail_url. */
    @GET("api/video-overlay/videos")
    suspend fun videos(@Query("limit") limit: Int = 200): Response<Envelope<MediaListDto>>

    /** video_overlay_api.py:list_audio_library */
    @GET("api/video-overlay/audio-library")
    suspend fun audio(@Query("limit") limit: Int = 200): Response<Envelope<MediaListDto>>

    /** video_overlay_api.py:list_image_library */
    @GET("api/video-overlay/image-library")
    suspend fun images(@Query("limit") limit: Int = 200): Response<Envelope<MediaListDto>>

    /** video_overlay_api.py:overlay_text: ffmpeg drawtext, answered (201) with the new Document when written. */
    @POST("api/video-overlay/text")
    suspend fun overlayText(@Body body: OverlayTextBody): Response<Envelope<FileDto>>

    /** unified_jobs_resource_api.py:gate_snapshot, which the editor's Render reads (useJobsGate). */
    @GET("api/jobs/gate")
    suspend fun gate(): Response<GateDto>

    /** video_editor_api.py:list_recipes */
    @GET("api/video-editor/recipes")
    suspend fun recipes(): Response<RecipesDto>

    /** video_editor_api.py:submit_plan: {job_id, status}; 400 when a clip or the song is gone. */
    @POST("api/video-editor/plan")
    suspend fun plan(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:get_job: {status, progress, message, result, error}. */
    @GET("api/video-editor/jobs/{id}")
    suspend fun planJob(@Path("id") id: String): Response<JsonObject>

    /** video_editor_api.py:rescan_clip: {analysis, frames, frame_count}. */
    @POST("api/video-editor/vision/rescan-clip")
    suspend fun rescanClip(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:get_clip_hash: {hash}. */
    @POST("api/video-editor/vision/clip-hash")
    suspend fun clipHash(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:shotcut_compose_arrangement: answers when the .mlt and .mp4 are written. */
    @POST("api/video-editor/shotcut/compose-arrangement")
    suspend fun render(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:open_in_shotcut: opens Shotcut on the machine's own desktop. */
    @POST("api/video-editor/open-in-shotcut")
    suspend fun openInShotcut(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:list_projects: {currentId, projects}. */
    @GET("api/video-editor/projects")
    suspend fun projects(): Response<EditorProjectsDto>

    /** video_editor_api.py:get_current_project: the working state (draft when newer) with _meta. */
    @GET("api/video-editor/projects/current")
    suspend fun currentProject(): Response<JsonObject>

    /** video_editor_api.py:open_project */
    @GET("api/video-editor/projects/{id}")
    suspend fun openProject(@Path("id") id: String): Response<JsonObject>

    /** video_editor_api.py:create_project (201): the new project, no _meta. */
    @POST("api/video-editor/projects")
    suspend fun createProject(@Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:autosave_project_draft: the draft of this id, never the saved file. */
    @PUT("api/video-editor/projects/{id}/draft")
    suspend fun saveDraft(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:save_project: the explicit Save. */
    @PUT("api/video-editor/projects/{id}")
    suspend fun saveProject(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:save_project_as (201) */
    @POST("api/video-editor/projects/{id}/save-as")
    suspend fun saveProjectAs(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:rename_project */
    @PATCH("api/video-editor/projects/{id}")
    suspend fun renameProject(@Path("id") id: String, @Body body: JsonObject): Response<JsonObject>

    /** video_editor_api.py:delete_project */
    @DELETE("api/video-editor/projects/{id}")
    suspend fun deleteProject(@Path("id") id: String): Response<JsonObject>

    /** files_api.py:browse_folder with fields=light, for the folders a phone upload lands in. */
    @GET("api/files/browse")
    suspend fun folders(@Query("path") path: String = "/", @Query("fields") fields: String = "light"): Response<Envelope<BrowseDto>>

    /** files_api.py:create_folder (mutation-protected); 409 when it already exists. */
    @POST("api/files/folder")
    suspend fun createFolder(@Body body: JsonObject): Response<Envelope<FolderDto>>
}

@Serializable
data class FolderRefDto(val id: Int? = null, val name: String = "", val path: String? = null)

/** Document.to_dict as the editor's lists send it, with the thumbnail the route picked. */
@Serializable
data class MediaRowDto(
    val id: Int,
    val filename: String = "",
    val size: Long? = null,
    @SerialName("folder_id") val folderId: Int? = null,
    val folder: FolderRefDto? = null,
    @SerialName("thumbnail_url") val thumbnailUrl: String? = null,
    @SerialName("uploaded_at") val uploadedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
) {
    val stamp: String get() = updatedAt ?: uploadedAt ?: ""
}

@Serializable
data class MediaListDto(
    val videos: List<MediaRowDto> = emptyList(),
    val audio: List<MediaRowDto> = emptyList(),
    val images: List<MediaRowDto> = emptyList(),
)

/** videoOverlayService.js:overlayText's body, with its defaults for what the page does not set. */
@Serializable
data class OverlayTextBody(
    @SerialName("document_id") val documentId: Int,
    val text: String,
    @SerialName("font_size") val fontSize: Int = 48,
    @SerialName("font_color") val fontColor: String = "white",
    val position: String = "bottom-center",
    val border: Boolean = true,
    @SerialName("border_width") val borderWidth: Int = 2,
    @SerialName("border_color") val borderColor: String = "black",
    @SerialName("box_background") val boxBackground: Boolean = false,
    @SerialName("box_color") val boxColor: String = "black@0.5",
    @SerialName("box_border_width") val boxBorderWidth: Int = 10,
)

/** VideoTextOverlayPage.jsx's positionOptions, in its order; the values are _VALID_POSITIONS. */
val OVERLAY_POSITIONS: List<Pair<String, String>> = listOf(
    "top-left" to "topLeft", "top-center" to "topCenter", "top-right" to "topRight",
    "middle-left" to "middleLeft", "center" to "center", "middle-right" to "middleRight",
    "bottom-left" to "bottomLeft", "bottom-center" to "bottomCenter", "bottom-right" to "bottomRight",
)

/** VideoTextOverlayPage.jsx's colorPresets: the value sent and the swatch's ARGB. */
val OVERLAY_COLORS: List<Triple<String, String, Long>> = listOf(
    Triple("white", "white", 0xFFFFFFFF), Triple("black", "black", 0xFF000000), Triple("yellow", "yellow", 0xFFFFFF00),
    Triple("red", "red", 0xFFFF0000), Triple("#22c55e", "green", 0xFF22C55E), Triple("#3b82f6", "blue", 0xFF3B82F6),
    Triple("#f97316", "orange", 0xFFF97316),
)

/** The text box's limit (_MAX_TEXT_LEN, and the page's maxLength). */
const val OVERLAY_MAX_TEXT = 500

@Serializable
data class GateHolderDto(val kind: String? = null, @SerialName("native_id") val nativeId: JsonElement? = null)

@Serializable
data class GateDto(
    @SerialName("gpu_busy") val gpuBusy: Boolean = false,
    @SerialName("gpu_holder") val gpuHolder: GateHolderDto? = null,
    @SerialName("gpu_cooldown_remaining_s") val cooldown: Double? = null,
) {
    /** useJobsGate's gpuBusy: held, or cooling down after the last job. */
    val busy: Boolean get() = gpuBusy || (cooldown ?: 0.0) > 0
}

@Serializable
data class RecipeDto(val name: String, val description: String? = null)

@Serializable
data class RecipesDto(val recipes: List<RecipeDto> = emptyList())

@Serializable
data class EditorProjectSummaryDto(
    val id: String,
    val name: String = "Untitled",
    val createdAt: String? = null,
    val updatedAt: String? = null,
    val posterDocumentId: Int? = null,
    val clipCount: Int? = null,
)

@Serializable
data class EditorProjectsDto(val currentId: String? = null, val projects: List<EditorProjectSummaryDto> = emptyList())

/** useJobsGate.js:HOLDER_ID_LABELS, in its order: the native id's prefix and the progress.gpu key that names the work. */
private val HOLDER_ID_KEYS = listOf(
    "VideoBatch" to "videoRendering", "ImageBatch" to "picturesRendering", "InfographicBatch" to "infographicRendering",
    "blueprint_" to "picturesRendering", "upload_" to "picturesRendering", "stills_" to "pictureRendering",
    "gen_" to "pictureRendering", "chat_edit_" to "pictureEditing", "chat_anim_" to "animationRendering",
    "infographic_" to "infographicRendering", "char_" to "characterPicturesRendering", "storyboard_" to "storyboardRendering",
    "prod_" to "filmCrewRendering", "mv_" to "musicVideoRendering", "video:music3:" to "songRendering",
    "editor_" to "videoRendering", "router:" to "videoRendering",
)

/**
 * useJobsGate.js's blockReason as a translation key and its arguments: the cooldown, else what holds
 * the card in plain words (describeGpuHolder), never its id. Null when the card is free.
 */
fun GateDto.reasonKey(): Pair<String, Map<String, Any?>>? {
    val cool = cooldown ?: 0.0
    if (cool > 0) return "progress.gpu.coolingDown" to mapOf("seconds" to kotlin.math.ceil(cool).toInt())
    if (!gpuBusy) return null
    val h = gpuHolder ?: return "progress.gpu.generic" to emptyMap()
    val id = (h.nativeId as? kotlinx.serialization.json.JsonPrimitive)?.content.orEmpty()
    HOLDER_ID_KEYS.firstOrNull { id.startsWith(it.first) }?.let { return "progress.gpu.${it.second}" to emptyMap() }
    return when (h.kind) {
        "training" -> "progress.gpu.modelTraining"
        "lora_train" -> "progress.gpu.characterTraining"
        else -> "progress.gpu.generic"
    } to emptyMap()
}
