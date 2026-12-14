package com.guaardvark.mobile.ui.cast

import android.content.Context
import android.net.Uri
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.CAST_TERMINAL_JOB_STATUSES
import com.guaardvark.mobile.net.CastJobProgress
import com.guaardvark.mobile.net.CastSampleDto
import com.guaardvark.mobile.net.CastSubjectDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.TrainAdapterDto
import com.guaardvark.mobile.net.UploadPart
import com.guaardvark.mobile.net.VoiceCatalog
import com.guaardvark.mobile.net.castErrorText
import com.guaardvark.mobile.net.castJobProgress
import com.guaardvark.mobile.net.importCastLora
import com.guaardvark.mobile.net.parseVoiceCatalog
import com.guaardvark.mobile.net.trainingFormFrom
import com.guaardvark.mobile.net.trainingSettingsPayload
import com.guaardvark.mobile.net.uploadCastRefs
import com.guaardvark.mobile.ui.directors.DirectorMessage
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.json.JSONObject
import javax.inject.Inject

/**
 * A form whose server copy merges in field by field without overwriting an edit in progress
 * (frontend/src/hooks/useServerSyncedForm.js). [base] is the server value each edited field
 * had when the person started editing it; a server value that moved away from it since is a
 * conflict the person settles (ChangedElsewhereNotice: Reload or Keep mine).
 */
data class SyncedForm(
    val server: Map<String, String> = emptyMap(),
    val edits: Map<String, String> = emptyMap(),
    val base: Map<String, String> = emptyMap(),
) {
    fun value(k: String): String = edits[k] ?: server[k].orEmpty()

    /** The fields the person changed: what a save sends. */
    val changes: Map<String, String> get() = edits.filter { (k, v) -> v != base[k] }

    val isDirty: Boolean get() = changes.isNotEmpty()

    val conflicts: List<String> get() = edits.keys.filter { k -> server[k] != base[k] && server[k] != edits[k] }

    fun edit(k: String, v: String): SyncedForm =
        copy(edits = edits + (k to v), base = if (k in base) base else base + (k to server[k].orEmpty()))

    fun sync(next: Map<String, String>, overwrite: Set<String> = emptySet()): SyncedForm {
        // An edit the server now holds too has nothing left to save.
        val kept = edits.filter { (k, v) -> k !in overwrite && next[k] != v }
        return SyncedForm(next, kept, base.filterKeys { it in kept })
    }

    fun reloadConflicts(): SyncedForm = conflicts.toSet().let { c -> copy(edits = edits - c, base = base - c) }

    fun keepMine(): SyncedForm = copy(base = base + conflicts.associateWith { server[it].orEmpty() })

    fun markSaved(keys: Set<String>): SyncedForm = copy(edits = edits - keys, base = base - keys)

    companion object {
        fun of(values: Map<String, String>) = SyncedForm(values)
    }
}

fun overviewFrom(s: CastSubjectDto): Map<String, String> = mapOf(
    "name" to s.name,
    "description" to s.description.orEmpty(),
    "trigger_word" to s.triggerWord.orEmpty(),
    "voice_id" to s.voiceId.orEmpty(),
    "bible" to s.bible.orEmpty(),
)

data class CastLibraryState(
    /** Null while the first read is out. */
    val subjects: List<CastSubjectDto>? = null,
    val loadError: GxError? = null,
    val creating: Boolean = false,
    val message: DirectorMessage? = null,
    val refusal: GxError.Refused? = null,
)

/** A pick of photos on the phone, staged for a new subject until it has an id. */
data class StagedPhoto(val uri: Uri, val name: String)

data class CastMemberState(
    val id: Int,
    val subject: CastSubjectDto? = null,
    val samples: List<CastSampleDto> = emptyList(),
    val loading: Boolean = true,
    val notFound: Boolean = false,
    val overview: SyncedForm = SyncedForm(),
    val training: SyncedForm = SyncedForm(),
    val saving: Boolean = false,
    val savedNote: Boolean = false,
    val syncing: Boolean = false,
    val planning: Boolean = false,
    /** A generate, train or cancel is being sent. */
    val busy: Boolean = false,
    /** From Generate until the sheet settles, so Cancel shows while the worker still plans. */
    val generateActive: Boolean = false,
    val savingTraining: Boolean = false,
    val trainingSaved: Boolean = false,
    val trainingJob: CastJobProgress? = null,
    /** The live record from the upload's job, when newer than the subject's saved one. */
    val liveRefProcessing: com.guaardvark.mobile.net.RefProcessingDto? = null,
    val adapter: TrainAdapterDto? = null,
    val voices: VoiceCatalog? = null,
    val voicesFailed: Boolean = false,
    val uploading: Float? = null,
    val skipped: List<String> = emptyList(),
    val importBusy: Boolean = false,
    val importProgress: Float? = null,
    val importError: String? = null,
    val makingDefault: String? = null,
    val makeDefaultError: String? = null,
    val message: DirectorMessage? = null,
    val refusal: GxError.Refused? = null,
) {
    /** Generate sheet: samples not yet promoted into Training Data. */
    val sheet: List<CastSampleDto> get() = samples.filterNot { it.promotedToTraining }
    val approvedPending: List<CastSampleDto> get() = sheet.filter { it.approved && it.status == "done" }

    /** Training or samples still coming: the page keeps reading. */
    val settling: Boolean get() = subject?.training == true || samples.any { it.pending } || trainingJob != null || generateActive

    /** RefProcessingStatus.useRefProcessing: the newest of the live and the saved record. */
    val refProcessing: com.guaardvark.mobile.net.RefProcessingDto?
        get() {
            val saved = subject?.refProcessing
            val live = liveRefProcessing ?: return saved
            return if (saved == null || (live.updatedAt ?: 0.0) >= (saved.updatedAt ?: 0.0)) live else saved
        }
}

private const val POLL_MS = 5_000L
private const val POLL_CAP = 180
private const val SETTLE_POLL_MS = 30_000L
private const val ADAPTER_POLL_MS = 1_500L
/** Re-read while uploaded photos are being read, for when live progress does not arrive. */
private const val REF_PROCESSING_POLL_MS = 8_000L

/**
 * CastStudioPage, CastLibraryView and CastMemberPage on the phone: the library by kind, a new
 * subject with photos from the phone, and one member's overview, training data, sample sheet,
 * training and LoRA versions, with every confirmation the web page asks for.
 */
@HiltViewModel
class CastViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _library = MutableStateFlow(CastLibraryState())
    val library: StateFlow<CastLibraryState> = _library.asStateFlow()

    private val _member = MutableStateFlow<CastMemberState?>(null)
    val member: StateFlow<CastMemberState?> = _member.asStateFlow()

    private var machine: SavedMachine? = null
    private var poll: Job? = null
    private var live: Job? = null
    private var adapterPoll: Job? = null
    private var fastPolls = 0

    // Responses can land out of order (a slow poll after a save): each read takes a number, and
    // one older than the newest applied, or sent before the last write, is dropped.
    private var fetchSeq = 0
    private var acceptFrom = 0
    private val settledJobs = mutableSetOf<String>()

    private suspend fun client(): GxClient? {
        val m = machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { machine = it } ?: return null
        return connections.client(m)
    }

    fun machineId(): String? = machine?.id

    fun clientNow(): GxClient? = machine?.let { connections.client(it) }

    // ---------------------------------------------------------------------------------------------
    // Shown and hidden

    fun setActive(active: Boolean) {
        poll?.cancel()
        live?.cancel()
        if (!active) return
        // One job for the whole time on screen, so leaving the screen stops the reads however far they got.
        poll = viewModelScope.launch {
            val c = client() ?: return@launch
            if (_member.value == null) loadLibrary() else refreshMember(c)
            startLive()
            pollLoop(c)
        }
    }

    private suspend fun pollLoop(c: GxClient) {
        while (true) {
            val m = _member.value
            val reading = m?.refProcessing?.active == true
            val fast = m != null && m.settling && fastPolls < POLL_CAP
            delay(when {
                fast -> POLL_MS
                reading -> REF_PROCESSING_POLL_MS
                m?.settling == true -> SETTLE_POLL_MS
                else -> POLL_MS
            })
            val now = _member.value ?: continue
            if (!now.settling && now.refProcessing?.active != true) { fastPolls = 0; continue }
            if (fast) fastPolls++
            refreshMember(c)
        }
    }

    /** CastMemberPage reacts to the unified progress feed for this subject: live training progress and a reload when a job ends. */
    private fun startLive() {
        val m = machine ?: return
        val socket = connections.socket(m)
        live = viewModelScope.launch {
            runCatching { socket.connect() }
            socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
            socket.emitSticky("global_progress", "subscribe", JSONObject().put("job_id", "global_progress"))
            launch { socket.on("job_progress").collect { onJobPayload(it) } }
            launch { socket.on("job:event").collect { onJobPayload(it) } }
        }
    }

    private fun onJobPayload(arg: Any?) {
        val m = _member.value ?: return
        val json = (arg as? JSONObject)?.toString()?.let { runCatching { GxJson.parseToJsonElement(it) as? JsonObject }.getOrNull() } ?: return
        val p = castJobProgress(json, m.id) ?: return
        val terminal = p.status in CAST_TERMINAL_JOB_STATUSES
        if (p.readingPhotos) {
            p.refProcessing?.let { r -> _member.update { it?.copy(liveRefProcessing = r) } }
            if (terminal && settledJobs.add(p.jobId)) viewModelScope.launch { refreshMember() }
            return
        }
        if (p.training) {
            _member.update { it?.copy(trainingJob = if (terminal) null else p) }
        }
        if (terminal) {
            if (!p.training) _member.update { it?.copy(generateActive = false) }
            if (settledJobs.add(p.jobId)) viewModelScope.launch { refreshMember() }
        }
    }

    // ---------------------------------------------------------------------------------------------
    // Library

    fun loadLibrary() = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val l = c.on(c.cast, "/api/cast-library") { library() }.subjects
            _library.update { it.copy(subjects = l, loadError = null) }
        } catch (e: GxError) {
            _library.update { it.copy(loadError = e, subjects = it.subjects ?: emptyList()) }
        }
    }

    fun clearLibraryMessage() = _library.update { it.copy(message = null, refusal = null) }

    /** Two steps, as CastLibraryView.handleCreate: the row first, then the staged photos against its id. */
    fun create(name: String, kind: String, description: String, trigger: String, photos: List<StagedPhoto>, onDone: () -> Unit) = viewModelScope.launch {
        val c = client() ?: return@launch
        _library.update { it.copy(creating = true, message = null, refusal = null) }
        try {
            val body = JsonObject(mapOf(
                "name" to JsonPrimitive(name), "kind" to JsonPrimitive(kind),
                "description" to JsonPrimitive(description), "trigger_word" to JsonPrimitive(trigger),
            ))
            val s = c.on(c.cast, "/api/cast-library/subjects") { create(body) }
            if (photos.isNotEmpty()) c.uploadCastRefs(s.id, photos.map(::part))
            onDone()
            loadLibrary()
        } catch (e: GxError.Refused) {
            _library.update { it.copy(refusal = e) }
        } catch (e: GxError) {
            _library.update { it.copy(message = DirectorMessage(key = "filmCrew.castLibrary.createFailed", args = mapOf("reason" to (castErrorText(e) ?: e.message)), warning = true)) }
        } finally {
            _library.update { it.copy(creating = false) }
        }
    }

    fun deleteSubject(id: Int) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            c.on(c.cast, "/api/cast-library/subjects/$id") { delete(id) }
            if (_member.value?.id == id) select(null)
            loadLibrary()
        } catch (e: GxError.Refused) {
            _library.update { it.copy(refusal = e) }
        } catch (e: GxError) {
            // A 204 with no body reads as Malformed: the delete went through.
            if (e is GxError.Malformed) { if (_member.value?.id == id) select(null); loadLibrary(); return@launch }
            _library.update { it.copy(message = DirectorMessage(key = "filmCrew.castLibrary.deleteFailed", args = mapOf("reason" to (castErrorText(e) ?: e.message)), warning = true)) }
        }
    }

    private fun part(p: StagedPhoto): UploadPart {
        val f = describe(context, p.uri)
        return UploadPart(f.name, f.mime, f.size) { context.contentResolver.openInputStream(p.uri) ?: throw java.io.FileNotFoundException(f.name) }
    }

    fun staged(uris: List<Uri>): List<StagedPhoto> = uris.map { StagedPhoto(it, describe(context, it).name) }

    // ---------------------------------------------------------------------------------------------
    // One member

    fun select(id: Int?) {
        adapterPoll?.cancel()
        settledJobs.clear()
        fastPolls = 0
        acceptFrom = fetchSeq + 1
        if (id == null) {
            _member.value = null
            loadLibrary()
            return
        }
        _member.value = CastMemberState(id)
        viewModelScope.launch {
            val c = client() ?: return@launch
            refreshMember(c, reset = true)
            loadVoices(c)
            _member.value?.subject?.let { loadAdapter(c, it.baseModelId) }
        }
    }

    private suspend fun refreshMember(c: GxClient? = null, reset: Boolean = false, overwrite: Set<String> = emptySet()) {
        val client = c ?: client() ?: return
        val id = _member.value?.id ?: return
        val seq = ++fetchSeq
        try {
            val d = client.on(client.cast, "/api/cast-library/subjects/$id") { subject(id) }
            if (seq < acceptFrom || _member.value?.id != id) return
            acceptFrom = seq
            val s = d.subject
            val rows = d.samples ?: runCatching { client.on(client.cast, "/api/cast-library/subjects/$id/samples") { samples(id) }.samples }.getOrNull()
            _member.update { m ->
                if (m == null || m.id != id) return@update m
                if (s == null) return@update m.copy(loading = false, notFound = true)
                val ov = overviewFrom(s)
                val tr = trainingFormFrom(s)
                val samples = rows ?: m.samples
                m.copy(
                    subject = s, samples = samples, loading = false, notFound = false,
                    overview = if (reset) SyncedForm.of(ov) else m.overview.sync(ov, overwrite),
                    training = if (reset) SyncedForm.of(tr) else m.training.sync(tr),
                    // Landing on a member mid-generation picks the run up again.
                    generateActive = if (reset) samples.any { it.pending } else m.generateActive && samples.any { it.pending },
                )
            }
        } catch (e: GxError) {
            if (_member.value?.id != id) return
            if (e is GxError.NotFound || (e as? GxError.Server)?.status == 404) _member.update { it?.copy(loading = false, notFound = true) }
            else if (_member.value?.subject == null) _member.update { it?.copy(loading = false, message = DirectorMessage(key = "cast.errors.loadFailed", warning = true), refusal = e as? GxError.Refused) }
        }
    }

    fun refresh() = viewModelScope.launch { refreshMember() }

    private suspend fun loadVoices(c: GxClient) {
        try {
            val cat = parseVoiceCatalog(c.on(c.cast, "/api/audio-foundry/voices") { voices() })
            _member.update { it?.copy(voices = cat.takeIf { v -> v.groups != null }, voicesFailed = cat.groups == null) }
        } catch (e: GxError) {
            _member.update { it?.copy(voicesFailed = true) }
        }
    }

    private suspend fun loadAdapter(c: GxClient, base: String?) {
        val a = runCatching { c.on(c.cast, "/api/cast-library/train-adapter") { trainAdapter(base) } }.getOrNull()
        _member.update { it?.copy(adapter = a) }
        adapterPoll?.cancel()
        if (a?.install?.state == "running") adapterPoll = viewModelScope.launch { delay(ADAPTER_POLL_MS); loadAdapter(c, base) }
    }

    /** TrainAdapterInstall: the one download, started by the person's Install. */
    fun installAdapter() = viewModelScope.launch {
        val c = client() ?: return@launch
        val base = trainBase()
        try {
            val a = c.on(c.cast, "/api/cast-library/train-adapter/install") { installTrainAdapter(JsonObject(mapOf("base_model_id" to JsonPrimitive(base)))) }
            _member.update { it?.copy(adapter = a) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _member.update { it?.copy(refusal = e) }
            // A refused Install (409) says why in its error; the status read below shows the rest.
            ((e as? GxError.Server)?.body?.get("error") as? JsonPrimitive)?.contentOrNull?.let { why ->
                _member.update { it?.copy(message = DirectorMessage(text = why, warning = true)) }
            }
        }
        loadAdapter(c, base)
    }

    private fun trainBase(): String = _member.value?.let { it.training.value("base_model_id").ifBlank { it.subject?.baseModelId ?: "zimage-turbo" } } ?: "zimage-turbo"

    fun clearMessage() = _member.update { it?.copy(message = null, refusal = null) }

    private fun fail(e: GxError, key: String) {
        if (e is GxError.Refused) { _member.update { it?.copy(refusal = e) }; return }
        val text = castErrorText(e)
        _member.update { it?.copy(message = DirectorMessage(text = text, key = key.takeIf { text == null }, warning = true)) }
    }

    private fun member(block: suspend (GxClient, CastMemberState) -> Unit) = viewModelScope.launch {
        val c = client() ?: return@launch
        val m = _member.value ?: return@launch
        block(c, m)
    }

    // Overview

    fun editOverview(k: String, v: String) = _member.update { it?.copy(overview = it.overview.edit(k, v), savedNote = false) }

    fun overviewReload() = _member.update { it?.copy(overview = it.overview.reloadConflicts()) }

    fun overviewKeep() = _member.update { it?.copy(overview = it.overview.keepMine()) }

    /** Sends only the fields the person changed, so an untouched field saved elsewhere is not written back. */
    fun saveOverview() = member { c, m ->
        val changes = m.overview.changes
        if (changes.isEmpty()) return@member
        _member.update { it?.copy(saving = true, message = null, refusal = null) }
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}") { update(m.id, JsonObject(changes.mapValues { JsonPrimitive(it.value) })) }
            acceptFrom = fetchSeq + 1
            _member.update { it?.copy(overview = it.overview.markSaved(changes.keys)) }
            refreshMember(c)
            _member.update { it?.copy(savedNote = true) }
        } catch (e: GxError) {
            fail(e, "cast.errors.saveFailed")
        } finally {
            _member.update { it?.copy(saving = false) }
        }
    }

    /** Sync identity from photos: rewrites the bible (the screen asks first when the bible has unsaved edits). */
    fun syncBible() = member { c, m ->
        if (m.subject?.refImagePaths.isNullOrEmpty()) {
            _member.update { it?.copy(message = DirectorMessage(key = "cast.errors.noRefsForSync", warning = true)) }
            return@member
        }
        _member.update { it?.copy(syncing = true, message = null, refusal = null) }
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/bible/from-refs") {
                syncBible(m.id, JsonObject(mapOf("refresh_captions" to JsonPrimitive(true), "refresh_sample_prompts" to JsonPrimitive(true))))
            }
            acceptFrom = fetchSeq + 1
            refreshMember(c, overwrite = setOf("bible"))
            _member.update { it?.copy(savedNote = true) }
        } catch (e: GxError) {
            fail(e, "cast.errors.syncFailed")
        } finally {
            _member.update { it?.copy(syncing = false) }
        }
    }

    // Training data

    fun uploadRefs(uris: List<Uri>) = member { c, m ->
        if (uris.isEmpty() || m.uploading != null) return@member
        _member.update { it?.copy(uploading = 0f, skipped = emptyList(), message = null, refusal = null) }
        try {
            val r = c.uploadCastRefs(m.id, staged(uris).map(::part)) { done, total ->
                if (total != null && total > 0) _member.update { it?.copy(uploading = (done.toFloat() / total).coerceIn(0f, 1f)) }
            }
            _member.update { it?.copy(skipped = r.skipped) }
            refreshMember(c)
        } catch (e: GxError) {
            fail(e, "filmCrew.upload.uploadFailed")
        } finally {
            _member.update { it?.copy(uploading = null) }
        }
    }

    /** After the screen's "Delete reference image?" confirmation. */
    fun deleteRef(index: Int) = member { c, m ->
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/refs/$index") { deleteRef(m.id, index) }
            refreshMember(c)
        } catch (e: GxError) {
            fail(e, "filmCrew.upload.deleteFailed")
        }
    }

    fun editTraining(k: String, v: String) {
        _member.update { it?.copy(training = it.training.edit(k, v), trainingSaved = false) }
        if (k == "base_model_id") viewModelScope.launch { client()?.let { loadAdapter(it, v) } }
    }

    fun trainingReload() = _member.update { it?.copy(training = it.training.reloadConflicts()) }

    fun trainingKeep() = _member.update { it?.copy(training = it.training.keepMine()) }

    private fun trainingFormValues(m: CastMemberState): Map<String, String> =
        listOf("resolution", "rank", "alpha", "learning_rate", "steps", "base_model_id").associateWith { m.training.value(it) }

    /** The backend stores the settings as one object, so the whole set goes. */
    fun saveTraining() = member { c, m ->
        val sent = m.training.edits.keys
        _member.update { it?.copy(savingTraining = true, message = null, refusal = null) }
        try {
            val body = JsonObject(mapOf("training_settings" to trainingSettingsPayload(trainingFormValues(m), m.subject?.baseModelId)))
            c.on(c.cast, "/api/cast-library/subjects/${m.id}") { update(m.id, body) }
            acceptFrom = fetchSeq + 1
            _member.update { it?.copy(training = it.training.markSaved(sent)) }
            refreshMember(c)
            _member.update { it?.copy(trainingSaved = true) }
        } catch (e: GxError) {
            fail(e, "cast.errors.saveTrainingFailed")
        } finally {
            _member.update { it?.copy(savingTraining = false) }
        }
    }

    /** Train LoRA, after the screen's confirmation when an imported LoRA would be replaced. Starting a run stores its settings. */
    fun train() = member { c, m ->
        val sent = m.training.edits.keys
        _member.update { it?.copy(busy = true, message = null, refusal = null) }
        try {
            val body = JsonObject(mapOf("training_settings" to trainingSettingsPayload(trainingFormValues(m), m.subject?.baseModelId)))
            val r = c.on(c.cast, "/api/cast-library/subjects/${m.id}/train") { train(m.id, body) }
            acceptFrom = fetchSeq + 1
            _member.update { it?.copy(training = it.training.markSaved(sent)) }
            val jobId = (r["job_id"] as? JsonPrimitive)?.contentOrNull
            if (jobId != null) _member.update { it?.copy(trainingJob = CastJobProgress(jobId, null, null, "running", true)) }
            fastPolls = 0
            refreshMember(c)
        } catch (e: GxError.Refused) {
            _member.update { it?.copy(refusal = e) }
        } catch (e: GxError) {
            val s = e as? GxError.Server
            val body = s?.body
            fun str(k: String) = (body?.get(k) as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
            // The message is the sentence for a person; error is often a code.
            val msg = if (str("error") == "train_base_not_ready") {
                str("message") ?: str("train_status_note")
            } else str("message") ?: str("error").takeIf { s?.status != 409 }
            val key = when {
                str("error") == "train_base_not_ready" -> "cast.errors.trainBaseNotReady"
                s?.status == 409 -> "cast.errors.alreadyTraining"
                else -> "cast.errors.trainFailed"
            }
            _member.update { it?.copy(message = DirectorMessage(text = msg, key = key.takeIf { msg == null }, warning = true)) }
        } finally {
            _member.update { it?.copy(busy = false) }
        }
    }

    fun cancelTrain() = member { c, m ->
        _member.update { it?.copy(busy = true, message = null, refusal = null) }
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/train/cancel") { cancelTrain(m.id) }
            _member.update { it?.copy(trainingJob = null) }
            refreshMember(c)
        } catch (e: GxError) {
            fail(e, "cast.errors.cancelTrainFailed")
        } finally {
            _member.update { it?.copy(busy = false) }
        }
    }

    // Generate

    /** Plan or re-plan the sheet (the screen confirms first when approved keepers would be dropped). */
    fun plan() = member { c, m ->
        _member.update { it?.copy(planning = true, message = null, refusal = null) }
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/plan") { plan(m.id) }
            acceptFrom = fetchSeq + 1
            refreshMember(c)
        } catch (e: GxError) {
            fail(e, "cast.errors.planFailed")
        } finally {
            _member.update { it?.copy(planning = false) }
        }
    }

    /** Appends a batch to the curated set; with a trained LoRA the new shots use it. */
    fun generate() = member { c, m ->
        _member.update { it?.copy(busy = true, message = null, refusal = null) }
        try {
            val body = buildMap {
                put("append", JsonPrimitive(true))
                if (m.subject?.loraPath != null) put("use_trained_lora", JsonPrimitive(true))
            }
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/generate") { generate(m.id, JsonObject(body)) }
            _member.update { it?.copy(generateActive = true) }
            fastPolls = 0
            reloadSamples(c, m.id)
        } catch (e: GxError) {
            _member.update { it?.copy(generateActive = false) }
            fail(e, "cast.errors.generateFailed")
        } finally {
            _member.update { it?.copy(busy = false) }
        }
    }

    fun cancelGenerate() = member { c, m ->
        _member.update { it?.copy(busy = true, message = null, refusal = null) }
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/generate/cancel") { cancelGenerate(m.id) }
            _member.update { it?.copy(generateActive = false) }
            reloadSamples(c, m.id)
        } catch (e: GxError) {
            val reason = ((e as? GxError.Server)?.body?.get("reason") as? JsonPrimitive)?.contentOrNull
            if (reason == "not_generating") {
                _member.update { it?.copy(generateActive = false) }
                reloadSamples(c, m.id)
            } else fail(e, "cast.errors.cancelGenerateFailed")
        } finally {
            _member.update { it?.copy(busy = false) }
        }
    }

    private suspend fun reloadSamples(c: GxClient, id: Int) {
        runCatching { c.on(c.cast, "/api/cast-library/subjects/$id/samples") { samples(id) }.samples }.getOrNull()?.let { rows ->
            _member.update { m -> if (m?.id == id) m.copy(samples = rows) else m }
        }
    }

    fun regenerate(sampleId: Int, prompt: String) = member { c, m ->
        _member.update { it?.copy(message = null, refusal = null) }
        try {
            val body = prompt.trim().takeIf { it.isNotEmpty() }?.let { JsonObject(mapOf("prompt_override" to JsonPrimitive(it))) } ?: JsonObject(emptyMap())
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/samples/$sampleId/regenerate") { regenerate(m.id, sampleId, body) }
            _member.update { it?.copy(generateActive = true) }
            fastPolls = 0
            reloadSamples(c, m.id)
        } catch (e: GxError) {
            _member.update { it?.copy(generateActive = false) }
            fail(e, "cast.errors.regenerateFailed")
        }
    }

    fun toggleApprove(sample: CastSampleDto) = approveIds(listOf(sample.id), !sample.approved, "cast.errors.approvalFailed")

    /** Approve all generated: only the sheet, never the keepers already promoted to Training Data. */
    fun approveAll() {
        val ids = _member.value?.sheet?.filter { it.status == "done" }?.map { it.id }.orEmpty()
        if (ids.isNotEmpty()) approveIds(ids, true, "cast.errors.approveAllFailed")
    }

    private fun approveIds(ids: List<Int>, approved: Boolean, failKey: String) = member { c, m ->
        // Shown at once; the machine's answer follows.
        _member.update { s -> s?.copy(samples = s.samples.map { if (it.id in ids) it.copy(approved = approved) else it }) }
        try {
            val body = JsonObject(mapOf("sample_ids" to JsonArray(ids.map { JsonPrimitive(it) }), "approved" to JsonPrimitive(approved)))
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/samples/approve") { approve(m.id, body) }
        } catch (e: GxError) {
            fail(e, failKey)
        }
        reloadSamples(c, m.id)
    }

    fun deleteSample(sample: CastSampleDto) = member { c, m ->
        try {
            c.on(c.cast, "/api/cast-library/subjects/${m.id}/samples/${sample.id}") { deleteSample(m.id, sample.id) }
        } catch (e: GxError) {
            if (e !is GxError.Malformed) fail(e, "cast.errors.deleteSampleFailed")
        }
        reloadSamples(c, m.id)
    }

    // Versions

    fun makeDefault(base: String) = member { c, m ->
        _member.update { it?.copy(makingDefault = base, makeDefaultError = null) }
        try {
            val r = c.on(c.cast, "/api/cast-library/subjects/${m.id}/loras/$base/make-default") { makeDefault(m.id, base) }
            r.subject?.let { s -> _member.update { it?.copy(subject = s) } }
        } catch (e: GxError.Refused) {
            _member.update { it?.copy(refusal = e) }
        } catch (e: GxError) {
            _member.update { it?.copy(makeDefaultError = castErrorText(e) ?: "") }
        } finally {
            _member.update { it?.copy(makingDefault = null) }
        }
    }

    fun clearImportError() = _member.update { it?.copy(importError = null) }

    fun importLora(uri: Uri, base: String, trigger: String, onDone: () -> Unit) = member { c, m ->
        _member.update { it?.copy(importBusy = true, importError = null, importProgress = 0f) }
        try {
            val f = describe(context, uri)
            val part = UploadPart(f.name, f.mime, f.size) { context.contentResolver.openInputStream(uri) ?: throw java.io.FileNotFoundException(f.name) }
            val s = c.importCastLora(m.id, part, base, trigger.trim()) { done, total ->
                if (total != null && total > 0) _member.update { it?.copy(importProgress = (done.toFloat() / total).coerceIn(0f, 1f)) }
            }
            if (s != null) _member.update { it?.copy(subject = s) }
            onDone()
            refreshMember(c)
        } catch (e: GxError.Refused) {
            _member.update { it?.copy(refusal = e) }
            onDone()
        } catch (e: GxError) {
            _member.update { it?.copy(importError = castErrorText(e) ?: "") }
        } finally {
            _member.update { it?.copy(importBusy = false, importProgress = null) }
        }
    }

    override fun onCleared() {
        poll?.cancel()
        live?.cancel()
        adapterPoll?.cancel()
    }
}
