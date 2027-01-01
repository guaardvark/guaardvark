package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.Request
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import java.io.InputStream

/**
 * Studio's 3D page (ImageTo3DPage.jsx, api/imageTo3dService.js): one picture in, a textured 3D
 * model (.glb) out. A run is a tool job, read through [VarkVidApi.toolJob]; its result names the
 * new model by `stem` in the metadata.
 */
interface ImageTo3dApi {
    /** backend/api/image_to_3d_api.py:capabilities */
    @GET("api/image-to-3d/capabilities")
    suspend fun capabilities(): Response<Envelope<ImageTo3dCapsDto>>

    /** backend/api/image_to_3d_api.py:run; 202 with the tool job. Body from [imageTo3dRequest]. */
    @POST("api/image-to-3d/run")
    suspend fun run(@Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/image_to_3d_api.py:models, newest first. */
    @GET("api/image-to-3d/models")
    suspend fun models(): Response<Envelope<Model3dListDto>>

    /**
     * backend/api/image_to_3d_api.py:add_moves; 202 with the tool job, whose result names the same
     * model. With `install` true the job downloads [ImageTo3dCapsDto.moves] first when it is
     * missing; without it that is a 409 MODEL_NOT_INSTALLED.
     */
    @POST("api/image-to-3d/models/{stem}/moves")
    suspend fun addMoves(@Path("stem") stem: String, @Body body: JsonObject): Response<Envelope<ToolJobDto>>

    /** backend/api/image_to_3d_api.py:delete_model; removes the model with its previews and sidecar. */
    @DELETE("api/image-to-3d/models/{stem}")
    suspend fun delete(@Path("stem") stem: String): Response<Envelope<JsonObject>>
}

/** What this machine needs before a model can be made; [reason] is in its own words. */
@Serializable
data class ImageTo3dCapsDto(
    val available: Boolean = false,
    val installed: Boolean = false,
    @SerialName("comfyui_up") val comfyuiUp: Boolean = false,
    /** Set when ComfyUI is not installed on the machine (not merely stopped); absent on an older machine. */
    @SerialName("comfyui_missing") val comfyuiMissing: ComfyuiMissingDto? = null,
    val reason: String? = null,
    /** The model pack's row (services/image_editing_packs.py:pack_rows). */
    val install: ModelPackDto? = null,
    val notices: List<ModelNoticeDto> = emptyList(),
    val measured: MeasuredDto? = null,
    /** What moves for a figure need; null on a machine that cannot give any. */
    val moves: MovesDto? = null,
) {
    @Serializable
    data class MovesDto(val installed: Boolean = false, val install: ModelPackDto? = null)

    /** comfyui_update_service.not_installed's code and whether an Install would be taken now. */
    @Serializable
    data class ComfyuiMissingDto(val code: String? = null, val installable: Boolean = false)

    @Serializable
    data class MeasuredDto(val seconds: List<Double> = emptyList(), val card: String? = null)
}

@Serializable
data class ModelPackDto(
    val id: String = "",
    val name: String? = null,
    val description: String? = null,
    @SerialName("download_gb") val downloadGb: Double? = null,
    @SerialName("size_gb") val sizeGb: Double? = null,
    @SerialName("commercial_blocked") val commercialBlocked: Boolean = false,
)

/** A license the pack carries, shown before its Install. */
@Serializable
data class ModelNoticeDto(
    val name: String? = null,
    val model: String? = null,
    val attribution: String? = null,
    val condition: String? = null,
    val url: String? = null,
)

@Serializable
data class Model3dListDto(val models: List<Model3dDto> = emptyList())

/** backend/services/image_to_3d.py:public_record. [urls] and [sizes] share keys: glb, glb_vertexcolor, preview_png, clay_png, cutout_png, and glb_moves and glb_vertexcolor_moves for a figure that was given [moves]. */
@Serializable
data class Model3dDto(
    val stem: String = "",
    @SerialName("created_at") val createdAt: String? = null,
    val triangles: Long? = null,
    val seed: Long? = null,
    val seconds: Double? = null,
    val cast: CastOfModelDto? = null,
    val urls: Map<String, String> = emptyMap(),
    val files: Map<String, String> = emptyMap(),
    val sizes: Map<String, Long> = emptyMap(),
    /** What the glb_moves file can do, in the order to offer it. */
    val moves: List<MoveDto> = emptyList(),
) {
    @Serializable
    data class CastOfModelDto(val name: String? = null)

    @Serializable
    data class MoveDto(val name: String = "", val seconds: Double? = null)

    val still: String? get() = urls["preview_png"] ?: urls["clay_png"]

    /**
     * The file to draw. The textured one carries two 4096 x 4096 textures, some 170 MB once
     * unpacked, so a phone short of memory draws the vertex-color one where the machine made it.
     * Either comes with the moves where the figure has them. Answers a key of [urls].
     */
    fun toShow(smallPhone: Boolean): String? = (if (smallPhone) LIGHTER + FULL else FULL + LIGHTER).firstOrNull { it in urls }

    /** The file to save or share: the fullest one there is. */
    val toSave: String? get() = (FULL + LIGHTER).firstOrNull { it in urls }
    val savedName: String get() = files[toSave] ?: "$stem.glb"

    companion object {
        private val FULL = listOf("glb_moves", "glb")
        private val LIGHTER = listOf("glb_vertexcolor_moves", "glb_vertexcolor")
        fun lighter(key: String) = key in LIGHTER
        fun moving(key: String) = key.endsWith("_moves")
    }
}

/** An approved Cast sample as the picture to work from. */
data class CastSampleRef(val subjectId: Int, val sampleId: Int) {
    companion object {
        /** "<subject id>:<sample id>", as the web page's ?cast= writes it. */
        fun parse(text: String?): CastSampleRef? {
            val p = text?.split(':')?.map { it.toIntOrNull() } ?: return null
            return if (p.size == 2 && p[0] != null && p[1] != null) CastSampleRef(p[0]!!, p[1]!!) else null
        }
    }
}

/** ImageTo3DPage.jsx run(): exactly one of the three sources. Without [seed] the machine draws one. */
fun imageTo3dRequest(uploadUrl: String? = null, documentId: Int? = null, cast: CastSampleRef? = null, seed: Int? = null): JsonObject = buildJsonObject {
    when {
        cast != null -> put("cast", buildJsonObject {
            put("subject_id", JsonPrimitive(cast.subjectId))
            put("sample_id", JsonPrimitive(cast.sampleId))
        })
        documentId != null -> put("document_id", JsonPrimitive(documentId))
        uploadUrl != null -> put("image", JsonPrimitive(uploadUrl))
    }
    seed?.let { put("seed", JsonPrimitive(it)) }
}

/** backend/api/image_edit_api.py:upload, where the page's pictures go; [url] is what [imageTo3dRequest] sends. */
@Serializable
data class StoredPictureDto(val url: String = "", val name: String? = null)

suspend fun GxClient.uploadFor3d(
    name: String,
    mime: String?,
    length: Long?,
    progress: TransferProgress? = null,
    open: () -> InputStream,
): StoredPictureDto = withContext(Dispatchers.IO) {
    val path = "/api/image-to-3d/uploads"
    val body = MultipartBody.Builder().setType(MultipartBody.FORM)
        .addFormDataPart("file", name, StreamingBody((mime ?: "image/jpeg").toMediaTypeOrNull(), length, progress, open))
        .build()
    val url = address.apiBase.resolve(path.trimStart('/')) ?: error("bad base")
    try {
        http.newCall(Request.Builder().url(url).post(body).build()).execute().use { r ->
            val answer = r.body.string()
            if (!r.isSuccessful) throw RefusalParser.parse(r.code, answer, path)
            GxJson.decodeFromString(Envelope.serializer(StoredPictureDto.serializer()), answer).data?.takeIf { it.url.isNotEmpty() }
                ?: throw GxError.Malformed(IllegalStateException("upload answered without a picture"))
        }
    } catch (e: GxError) {
        throw e
    } catch (t: Throwable) {
        throw GxError.from(t)
    }
}
