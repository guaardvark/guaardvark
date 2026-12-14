package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonObject
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.Request
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import java.io.InputStream

/**
 * The Cast Library (backend/api/cast_library_api.py, frontend/src/api/productionService.js): subjects,
 * their reference photos, the Casting Director's sample sheet, LoRA training and imported LoRAs.
 * auth_guard protects deletes (subjects, refs, samples) and import-lora; a refusal comes back as
 * [GxError.Refused] and the screen offers the key. Every call that starts work is a person's tap.
 */
interface CastApi {
    /** list_subjects */
    @GET("api/cast-library")
    suspend fun library(): Response<CastLibraryDto>

    /** get_subject with ?include=samples, as CastMemberPage loads and polls. */
    @GET("api/cast-library/subjects/{id}")
    suspend fun subject(@Path("id") id: Int, @Query("include") include: String? = "samples"): Response<CastSubjectDetailDto>

    /** create_subject: {name, kind, description, trigger_word}. */
    @POST("api/cast-library/subjects")
    suspend fun create(@Body body: JsonObject): Response<CastSubjectDto>

    /** update_subject: only the fields the person changed. */
    @PATCH("api/cast-library/subjects/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** delete_subject */
    @DELETE("api/cast-library/subjects/{id}")
    suspend fun delete(@Path("id") id: Int): Response<Unit>

    /** delete_subject_ref: the photo and its file on disk; answers the subject. */
    @DELETE("api/cast-library/subjects/{id}/refs/{index}")
    suspend fun deleteRef(@Path("id") id: Int, @Path("index") index: Int): Response<CastSubjectDto>

    /** rebuild_bible_from_refs */
    @POST("api/cast-library/subjects/{id}/bible/from-refs")
    suspend fun syncBible(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** plan_character: synchronous, waits for the Casting Director. */
    @POST("api/cast-library/subjects/{id}/plan")
    suspend fun plan(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** dispatch_generate_samples */
    @POST("api/cast-library/subjects/{id}/generate")
    suspend fun generate(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** cancel_generate_samples: 4xx {reason: not_generating} when nothing runs. */
    @POST("api/cast-library/subjects/{id}/generate/cancel")
    suspend fun cancelGenerate(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** list_samples */
    @GET("api/cast-library/subjects/{id}/samples")
    suspend fun samples(@Path("id") id: Int): Response<CastSamplesDto>

    /** dispatch_regen_sample: {prompt_override?} */
    @POST("api/cast-library/subjects/{id}/samples/{sid}/regenerate")
    suspend fun regenerate(@Path("id") id: Int, @Path("sid") sampleId: Int, @Body body: JsonObject): Response<JsonObject>

    /** delete_sample */
    @DELETE("api/cast-library/subjects/{id}/samples/{sid}")
    suspend fun deleteSample(@Path("id") id: Int, @Path("sid") sampleId: Int): Response<Unit>

    /** approve_samples: {sample_ids, approved} */
    @POST("api/cast-library/subjects/{id}/samples/approve")
    suspend fun approve(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** dispatch_train: {training_settings}; 409 already_training, 4xx train_base_not_ready. */
    @POST("api/cast-library/subjects/{id}/train")
    suspend fun train(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** cancel_train */
    @POST("api/cast-library/subjects/{id}/train/cancel")
    suspend fun cancelTrain(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    /** train_adapter_status: {needed, installed, name, size_mb, license, source, install}. */
    @GET("api/cast-library/train-adapter")
    suspend fun trainAdapter(@Query("base_model_id") baseModelId: String?): Response<TrainAdapterDto>

    /** train_adapter_install: the one download, behind the page's Install. */
    @POST("api/cast-library/train-adapter/install")
    suspend fun installTrainAdapter(@Body body: JsonObject): Response<TrainAdapterDto>

    /** make_default_lora */
    @POST("api/cast-library/subjects/{id}/loras/{base}/make-default")
    suspend fun makeDefault(@Path("id") id: Int, @Path("base") baseModelId: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<CastSubjectEnvelope>

    /** audio_foundry_api.py:voices, for the voice picker (getVoiceCatalog). */
    @GET("api/audio-foundry/voices")
    suspend fun voices(): Response<JsonObject>
}

@Serializable
data class CastLibraryDto(val subjects: List<CastSubjectDto> = emptyList())

@Serializable
data class CastSubjectDetailDto(val subject: CastSubjectDto? = null, val samples: List<CastSampleDto>? = null)

@Serializable
data class CastSubjectEnvelope(val subject: CastSubjectDto? = null)

@Serializable
data class CastSamplesDto(val samples: List<CastSampleDto> = emptyList())

@Serializable
data class CastDisplayDto(@SerialName("lora_path") val loraPath: String? = null, @SerialName("training_error") val trainingError: String? = null)

@Serializable
data class CastLoraDto(
    @SerialName("base_model_id") val baseModelId: String = "unknown",
    val version: Int = 1,
    val source: String? = null,
    @SerialName("trigger_word") val triggerWord: String? = null,
    @SerialName("lora_path") val loraPath: String? = null,
    val display: CastDisplayDto? = null,
)

@Serializable
data class CaptionCoverageDto(val images: Int = 0, @SerialName("rich_captions") val richCaptions: Int = 0, @SerialName("bare_captions") val bareCaptions: Int = 0)

@Serializable
data class SmokeIdentityDto(
    val ok: Boolean = false,
    val current: Boolean? = null,
    val status: String? = null,
    val score: Double? = null,
    val threshold: Double? = null,
    val method: String? = null,
    val family: String? = null,
    val reason: String? = null,
)

/** cast_library_api.py:_serialize */
@Serializable
data class CastSubjectDto(
    val id: Int,
    val kind: String? = null,
    val name: String = "",
    val description: String? = null,
    @SerialName("ref_image_paths") val refImagePaths: List<String> = emptyList(),
    @SerialName("trigger_word") val triggerWord: String? = null,
    @SerialName("voice_id") val voiceId: String? = null,
    @SerialName("lora_path") val loraPath: String? = null,
    @SerialName("lora_version") val loraVersion: Int? = null,
    @SerialName("lora_versions") val loraVersions: List<CastLoraDto> = emptyList(),
    @SerialName("training_status") val trainingStatus: String? = null,
    @SerialName("training_error") val trainingError: String? = null,
    val display: CastDisplayDto? = null,
    @SerialName("current_training_job_id") val currentTrainingJobId: JsonElement? = null,
    @SerialName("last_trained_image_paths") val lastTrainedImagePaths: List<String> = emptyList(),
    val bible: String? = null,
    @SerialName("training_settings_json") val trainingSettingsJson: JsonObject? = null,
    @SerialName("training_settings") val trainingSettings: JsonObject? = null,
    @SerialName("base_model_id") val baseModelId: String? = null,
    @SerialName("base_model_name") val baseModelName: String? = null,
    @SerialName("train_ready") val trainReady: Boolean? = null,
    @SerialName("train_status_note") val trainStatusNote: String? = null,
    @SerialName("caption_coverage") val captionCoverage: CaptionCoverageDto? = null,
    @SerialName("smoke_identity") val smokeIdentity: SmokeIdentityDto? = null,
    @SerialName("training_note") val trainingNote: String? = null,
    @SerialName("bible_vision_grounded") val bibleVisionGrounded: Boolean = false,
    @SerialName("bible_manual_override") val bibleManualOverride: Boolean = false,
    /** Uploaded photos captioned in the background (backend/services/cast_ref_processing.py); null when never uploaded. */
    @SerialName("ref_processing") val refProcessing: RefProcessingDto? = null,
) {
    val training: Boolean get() = trainingStatus == "training"

    /** The current LoRA came from an import (CastMemberPage asks before training over it). */
    val importedLora: Boolean get() = (trainingSettingsJson?.get("imported") as? JsonPrimitive)?.contentOrNull == "true"
}

/** models.py:SubjectSample.to_dict */
@Serializable
data class CastSampleDto(
    val id: Int,
    val index: Int = 0,
    val angle: String? = null,
    @SerialName("angle_state") val angleState: String? = null,
    @SerialName("image_prompt") val imagePrompt: String? = null,
    @SerialName("image_url") val imageUrl: String? = null,
    val status: String? = null,
    val approved: Boolean = false,
    @SerialName("promoted_to_training") val promotedToTraining: Boolean = false,
) {
    /** CastMemberPage.isPending: the image is still being made. */
    val pending: Boolean get() = status == "pending" || status == "generating"
}

/** cast_ref_processing's record: reading uploaded photos, then learning the look from them. */
@Serializable
data class RefProcessingDto(
    val status: String? = null,
    val phase: String? = null,
    val total: Int = 0,
    val done: Int = 0,
    val failed: Int = 0,
    @SerialName("failed_reason") val failedReason: String? = null,
    @SerialName("identity_error") val identityError: String? = null,
    val error: String? = null,
    @SerialName("updated_at") val updatedAt: Double? = null,
) {
    /** RefProcessingStatus.refProcessingActive */
    val active: Boolean get() = status == "queued" || status == "running"
}

@Serializable
data class TrainAdapterInstallDto(val state: String? = null, val progress: Double? = null, val error: String? = null, val step: String? = null)

@Serializable
data class TrainerProgramDto(
    val installed: Boolean = false,
    val name: String? = null,
    @SerialName("size_mb") val sizeMb: Double? = null,
    @SerialName("license") val licenseRaw: JsonElement? = null,
    val source: String? = null,
) {
    val license: String? get() = licenseName(licenseRaw)
}

/** A license as a name: the plain string, or the name of a license record. */
fun licenseName(e: JsonElement?): String? = when (e) {
    is JsonPrimitive -> e.contentOrNull
    is JsonObject -> (e["name"] as? JsonPrimitive)?.contentOrNull
    else -> null
}

@Serializable
data class LicenseInfoDto(val name: String? = null)

/**
 * cast_train_adapter.status: what training on a base reads besides the files it renders from.
 * [kind] "weights" is a base trained by ai-toolkit (full training weights, and [trainer], the
 * program that trains on it); otherwise a small adapter.
 */
@Serializable
data class TrainAdapterDto(
    val needed: Boolean = false,
    val installed: Boolean = false,
    val kind: String? = null,
    val name: String? = null,
    @SerialName("size_mb") val sizeMb: Double? = null,
    /** A string for an adapter, a license record for training weights. */
    @SerialName("license") val licenseRaw: JsonElement? = null,
    @SerialName("license_info") val licenseInfo: LicenseInfoDto? = null,
    val source: String? = null,
    val trainer: TrainerProgramDto? = null,
    @SerialName("files_installed") val filesInstalled: Boolean? = null,
    val install: TrainAdapterInstallDto? = null,
    val error: String? = null,
    @SerialName("commercial_blocked") val commercialBlocked: Boolean = false,
    @SerialName("commercial_block_reason") val commercialBlockReason: String? = null,
) {
    val license: String? get() = licenseName(licenseRaw)
}

/** One LoRA base the member holds, as the Versions tab groups subject.lora_versions. */
data class LoraBaseGroup(val base: String, val current: CastLoraDto, val isDefault: Boolean)

/**
 * CastMemberPage.loraBaseGroups: one card per base, default first. A default LoRA that predates
 * the versions table has no row of its own and is shown from the subject's fields.
 */
fun loraBaseGroups(s: CastSubjectDto): List<LoraBaseGroup> {
    val groups = s.loraVersions.groupBy { it.baseModelId }.map { (base, rows) ->
        LoraBaseGroup(base, rows.first(), rows.first().loraPath == s.loraPath)
    }.toMutableList()
    if (s.loraPath != null && groups.none { it.isDefault }) {
        groups.add(0, LoraBaseGroup(
            s.baseModelId ?: "unknown",
            CastLoraDto(s.baseModelId ?: "unknown", s.loraVersion ?: 1, if (s.importedLora) "imported" else "trained", s.triggerWord, s.loraPath, CastDisplayDto(s.display?.loraPath)),
            true,
        ))
    }
    return groups.sortedWith(compareByDescending<LoraBaseGroup> { it.isDefault }.thenBy { it.base })
}

/** CastMemberPage.trainingSettingsFromSubject: what the form starts from; blanks stay blank. */
fun trainingFormFrom(s: CastSubjectDto): Map<String, String> {
    val raw = s.trainingSettings ?: s.trainingSettingsJson ?: JsonObject(emptyMap())
    fun v(k: String) = (raw[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
    return mapOf(
        "resolution" to v("resolution"),
        "rank" to v("rank"),
        "alpha" to v("alpha"),
        "learning_rate" to v("learning_rate").ifEmpty { "0.0001" },
        "steps" to v("steps"),
        "base_model_id" to v("base_model_id").ifEmpty { s.baseModelId ?: "zimage-turbo" },
    )
}

/** CastMemberPage.buildTrainingSettingsPayload: a blank or unreadable number goes as null, and the server fills it from the base's recipe. */
fun trainingSettingsPayload(form: Map<String, String>, fallbackBase: String?): JsonObject {
    fun num(k: String): JsonPrimitive {
        val d = form[k]?.trim()?.toDoubleOrNull()?.takeIf { it != 0.0 } ?: return JsonPrimitive(null as Number?)
        return if (d == Math.floor(d) && k != "learning_rate") JsonPrimitive(d.toLong()) else JsonPrimitive(d)
    }
    val steps = form["steps"]?.trim()?.toDoubleOrNull()?.takeIf { it > 0 }
    return JsonObject(mapOf(
        "resolution" to num("resolution"),
        "rank" to num("rank"),
        "alpha" to num("alpha"),
        "learning_rate" to (form["learning_rate"]?.trim()?.toDoubleOrNull()?.takeIf { it != 0.0 }?.let { JsonPrimitive(it) } ?: JsonPrimitive(1e-4)),
        "steps" to (steps?.let { JsonPrimitive(it.toLong()) } ?: JsonPrimitive(null as Number?)),
        "base_model_id" to JsonPrimitive(form["base_model_id"]?.ifBlank { null } ?: fallbackBase ?: "zimage-turbo"),
    ))
}

// ---------------------------------------------------------------------------
// The voice picker (frontend/src/utils/voiceCatalog.js)

data class CatalogVoice(
    val id: String,
    val label: String,
    val group: String? = null,
    val installed: Boolean? = null,
    val language: String? = null,
    val languageInstalled: Boolean? = null,
    val installId: String? = null,
    val installName: String? = null,
    val saved: Boolean = false,
    val clip: String? = null,
)

data class VoiceGroup(val label: String, val language: String?, val languageInstalled: Boolean?, val voices: List<CatalogVoice>)

/** GET /api/audio-foundry/voices as the picker reads it; [groups] is null when the catalog has none. */
data class VoiceCatalog(val groups: List<VoiceGroup>?, val saved: List<CatalogVoice>, val defaultId: String?) {
    val index: Map<String, CatalogVoice>? = groups?.let { g -> saved.associateBy { it.id } + g.flatMap { it.voices }.associateBy { it.id } }
}

private fun JsonObject.s(k: String): String? = (this[k] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
private fun JsonObject.b(k: String): Boolean? = (this[k] as? JsonPrimitive)?.contentOrNull?.toBooleanStrictOrNull()

fun parseVoiceCatalog(o: JsonObject?): VoiceCatalog {
    val kokoro = runCatching { o?.get("kokoro")?.jsonObject }.getOrNull()
    val groups = (kokoro?.get("groups") as? JsonArray)?.mapNotNull { g ->
        val go = g as? JsonObject ?: return@mapNotNull null
        val label = go.s("label") ?: ""
        val install = go["install"] as? JsonObject
        val voices = (go["voices"] as? JsonArray).orEmpty().mapNotNull { x ->
            val v = x as? JsonObject ?: return@mapNotNull null
            val id = v.s("id") ?: return@mapNotNull null
            CatalogVoice(
                id, v.s("label") ?: id, label, v.b("installed"), go.s("language"),
                v.b("language_installed") ?: go.b("language_installed"), install?.s("id"), install?.s("name"),
            )
        }
        VoiceGroup(label, go.s("language"), go.b("language_installed"), voices)
    }?.takeIf { it.isNotEmpty() }
    val saved = (o?.get("saved") as? JsonArray).orEmpty().mapNotNull { x ->
        val v = x as? JsonObject ?: return@mapNotNull null
        val id = v.s("id")?.takeIf { it.startsWith(SAVED_VOICE_PREFIX) && it.length > SAVED_VOICE_PREFIX.length } ?: return@mapNotNull null
        CatalogVoice(id, v.s("label") ?: id, saved = true, clip = v.s("clip"))
    }
    return VoiceCatalog(groups, saved, kokoro?.s("default"))
}

const val SAVED_VOICE_PREFIX = "clone:"

enum class VoiceState { DEFAULT, INSTALLED, NOT_INSTALLED, LANGUAGE_NOT_INSTALLED, SAVED, SAVED_GONE, INVALID, UNKNOWN }

/** voiceCatalog.js:voiceStatus: what a stored voice id means for a render. */
fun voiceStatus(voiceId: String?, catalog: VoiceCatalog?): Pair<VoiceState, CatalogVoice?> {
    val id = voiceId?.trim().orEmpty()
    if (id.isEmpty() || id == "default") return VoiceState.DEFAULT to null
    val index = catalog?.index ?: return VoiceState.UNKNOWN to null
    val v = index[id] ?: return (if (id.startsWith(SAVED_VOICE_PREFIX) && id.length > SAVED_VOICE_PREFIX.length) VoiceState.SAVED_GONE else VoiceState.INVALID) to null
    return when {
        v.saved -> VoiceState.SAVED
        v.languageInstalled == false -> VoiceState.LANGUAGE_NOT_INSTALLED
        v.installed == false -> VoiceState.NOT_INSTALLED
        else -> VoiceState.INSTALLED
    } to v
}

// ---------------------------------------------------------------------------
// Multipart uploads

/** One file from the phone for a multipart field. */
class UploadPart(val name: String, val mime: String?, val length: Long?, val open: () -> InputStream)

private suspend fun GxClient.multipart(path: String, body: MultipartBody): String = withContext(Dispatchers.IO) {
    val url = address.apiBase.resolve(path.trimStart('/')) ?: error("bad base")
    try {
        httpOnce.newCall(Request.Builder().url(url).post(body).build()).execute().use { r ->
            val answer = r.body.string()
            if (!r.isSuccessful) throw RefusalParser.parse(r.code, answer, path)
            answer
        }
    } catch (e: GxError) {
        throw e
    } catch (t: Throwable) {
        throw GxError.from(t)
    }
}

private fun checkSize(p: UploadPart) {
    val len = p.length ?: return
    if (len > MACHINE_UPLOAD_LIMIT_BYTES) {
        throw GxError.Server(413, "${p.name} is ${len / 1048576} MB; the machine accepts files up to ${MACHINE_UPLOAD_LIMIT_BYTES / 1048576} MB.", "TOO_LARGE")
    }
}

/** What upload-refs answers: the subject, and the files it skipped with why. */
data class RefsUploadResult(val subject: CastSubjectDto?, val skipped: List<String>)

/** POST upload-refs with multipart "files" (DragDropImageUpload.sendToServer). */
suspend fun GxClient.uploadCastRefs(subjectId: Int, files: List<UploadPart>, progress: TransferProgress? = null): RefsUploadResult {
    files.forEach(::checkSize)
    val total = files.mapNotNull { it.length }.takeIf { it.size == files.size }?.sum()
    var before = 0L
    val b = MultipartBody.Builder().setType(MultipartBody.FORM)
    files.forEach { f ->
        val offset = before
        b.addFormDataPart("files", f.name, StreamingBody((f.mime ?: "image/jpeg").toMediaTypeOrNull(), f.length, progress?.let { p -> TransferProgress { d, _ -> p.update(offset + d, total) } }, f.open))
        before += f.length ?: 0L
    }
    val path = "/api/cast-library/subjects/$subjectId/upload-refs"
    val o = GxJson.parseToJsonElement(multipart(path, b.build())) as? JsonObject
    val subject = (o?.get("subject") as? JsonObject)?.let { runCatching { GxJson.decodeFromJsonElement(CastSubjectDto.serializer(), it) }.getOrNull() }
    val skipped = (o?.get("skipped") as? JsonArray).orEmpty().mapNotNull { e ->
        when (e) {
            is JsonPrimitive -> e.contentOrNull
            is JsonObject -> listOfNotNull(e.s("name") ?: e.s("filename") ?: e.s("file"), e.s("reason")).joinToString(": ").ifBlank { null }
            else -> null
        }
    }
    return RefsUploadResult(subject, skipped)
}

/** POST import-lora with lora_file, base_model_id and trigger_word (importSubjectLora). */
suspend fun GxClient.importCastLora(subjectId: Int, file: UploadPart, baseModelId: String, triggerWord: String, progress: TransferProgress? = null): CastSubjectDto? {
    checkSize(file)
    val body = MultipartBody.Builder().setType(MultipartBody.FORM)
        .addFormDataPart("lora_file", file.name, StreamingBody("application/octet-stream".toMediaTypeOrNull(), file.length, progress, file.open))
        .addFormDataPart("base_model_id", baseModelId)
        .addFormDataPart("trigger_word", triggerWord)
        .build()
    val o = GxJson.parseToJsonElement(multipart("/api/cast-library/subjects/$subjectId/import-lora", body)) as? JsonObject
    return (o?.get("subject") as? JsonObject)?.let { runCatching { GxJson.decodeFromJsonElement(CastSubjectDto.serializer(), it) }.getOrNull() }
}

/** The text a failed cast call shows: the body's error, message or reason, as the page reads them. */
fun castErrorText(e: GxError): String? {
    val s = e as? GxError.Server ?: return null
    val body = s.body
    return body?.s("message") ?: body?.s("reason")?.takeIf { it != "not_generating" } ?: s.serverMessage
}

/** A job_progress payload that names this subject (CastMemberPage's activeProcesses match). */
data class CastJobProgress(
    val jobId: String,
    val progress: Double?,
    val message: String?,
    val status: String,
    val training: Boolean,
    /** Reading uploaded photos (operation process_refs): its own status line, never the end of a sample run. */
    val readingPhotos: Boolean = false,
    val refProcessing: RefProcessingDto? = null,
)

fun castJobProgress(json: JsonObject, subjectId: Int): CastJobProgress? {
    val ad = (json["additional_data"] as? JsonObject) ?: (json["metadata"] as? JsonObject)
    fun field(k: String) = ad?.s(k) ?: (ad?.get(k) as? JsonPrimitive)?.contentOrNull ?: (json[k] as? JsonPrimitive)?.contentOrNull
    val sid = field("subject_id") ?: field("sample_subject_id") ?: return null
    if (sid != subjectId.toString()) return null
    val jobId = json.s("job_id") ?: json.s("id") ?: return null
    val operation = field("operation")
    val training = operation == "train_lora" || json.s("kind") == "training" || field("kind") == "cast_training" || json.s("process_type") == "training"
    val record = ((ad?.get("ref_processing") ?: json["ref_processing"]) as? JsonObject)
        ?.let { runCatching { GxJson.decodeFromJsonElement(RefProcessingDto.serializer(), it) }.getOrNull() }
    return CastJobProgress(
        jobId, (json["progress"] as? JsonPrimitive)?.doubleOrNull, json.s("message"), (json.s("status") ?: "").lowercase(),
        training && operation != "process_refs", operation == "process_refs", record,
    )
}

/** CastMemberPage TERMINAL_JOB_STATUSES */
val CAST_TERMINAL_JOB_STATUSES = setOf("complete", "end", "error", "cancelled", "failed")
