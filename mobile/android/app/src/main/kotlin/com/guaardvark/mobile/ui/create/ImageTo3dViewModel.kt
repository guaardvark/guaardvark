package com.guaardvark.mobile.ui.create

import android.app.ActivityManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import android.widget.Toast
import com.guaardvark.mobile.R
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.PhoneStorageException
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.data.guarded
import com.guaardvark.mobile.data.isDemo
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.CastSampleRef
import com.guaardvark.mobile.net.CreateFailure
import com.guaardvark.mobile.net.CreateSurface
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ImageTo3dCapsDto
import com.guaardvark.mobile.net.Model3dDto
import com.guaardvark.mobile.net.ModelDownloadDto
import com.guaardvark.mobile.net.ToolJobDto
import com.guaardvark.mobile.net.ToolJobState
import com.guaardvark.mobile.net.TransferProgress
import com.guaardvark.mobile.net.UnreachableReason
import com.guaardvark.mobile.net.download
import com.guaardvark.mobile.net.imageTo3dRequest
import com.guaardvark.mobile.net.uploadFor3d
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import java.io.File
import java.io.OutputStream
import javax.inject.Inject

/** The picture a model is made from: a photo on this phone, a Media picture or an approved Cast sample. */
data class Picture3d(
    val name: String,
    val uri: Uri? = null,
    val documentId: Int? = null,
    val cast: CastSampleRef? = null,
    /** Where the machine stored a phone photo, once sent, so another take does not send it again. */
    val storedAt: String? = null,
)

data class Library3d(val loading: Boolean = true, val items: List<FileDto> = emptyList(), val error: GxError? = null)

/** A run being followed. [startedAt] is this phone's clock, so the seconds count up between reads. */
data class Run3d(
    val id: String,
    val job: ToolJobDto? = null,
    val startedAt: Long = SystemClock.elapsedRealtime(),
    /** Why the machine has not answered for a while; the run is still followed. */
    val away: GxError? = null,
) {
    val waiting: Boolean get() = job == null || job.state == ToolJobState.QUEUED
}

/** The model open in the viewer: its file on this phone once it is down, and how far that is. */
data class Open3d(
    val model: Model3dDto,
    val file: File? = null,
    /** Which of the model's files is shown, a key of [Model3dDto.urls]. */
    val key: String = "glb",
    val done: Long = 0,
    val total: Long? = null,
    val error: GxError? = null,
    /** The phone, not the machine, could not take the file. */
    val phoneFull: Boolean = false,
    val saved: Boolean = false,
    /** A save or share is copying the file. */
    val busy: Boolean = false,
    /** The move to begin with. */
    val play: String? = null,
    /** Moves the machine can give this figure, or is giving it. */
    val offer: MovesOffer? = null,
) {
    val textured: Boolean get() = !Model3dDto.lighter(key)
    val playable: List<String> get() = if (Model3dDto.moving(key)) model.moves.map { it.name } else emptyList()
}

/** Giving the figure [stem] moves. [startedAt] is this phone's clock once the machine is at work on it. */
data class MovesRun(
    val stem: String,
    val startedAt: Long? = null,
    /** The machine still downloads the skeleton model for it: how much is there, 0 to 1. */
    val installed: Float? = null,
    val away: GxError? = null,
    /** Why it ended without moves, in the machine's words; blank when it gave none. */
    val error: String? = null,
    val refused: GxError? = null,
) {
    val ended: Boolean get() = error != null || refused != null
}

/** [installGb]: what the machine downloads first, null when it has all it needs. */
data class MovesOffer(val installGb: Double?, val run: MovesRun?)

data class ImageTo3dState(
    val demo: Boolean = false,
    val caps: ImageTo3dCapsDto? = null,
    val source: Picture3d? = null,
    /** Sending the phone's photo, 0 to 1. */
    val sending: Float? = null,
    val run: Run3d? = null,
    /** The run ended without a model, in the machine's words; blank when it gave none. */
    val failed: String? = null,
    /** The run can no longer be read (the machine restarted) and no model came of it. */
    val lost: Boolean = false,
    /** The run was sent and nothing came back, so it may be under way. */
    val unknown: Boolean = false,
    val models: List<Model3dDto> = emptyList(),
    val modelsRead: Boolean = false,
    val library: Library3d? = null,
    val open: Open3d? = null,
    val install: ModelDownloadDto? = null,
    val installRefused: String? = null,
    /** By figure: a second one can be asked for while the first is made. */
    val moves: Map<String, MovesRun> = emptyMap(),
) {
    /** Moves are made from the textured file, once. */
    fun offer(o: Open3d): MovesOffer? = caps?.moves?.takeIf { !Model3dDto.moving(o.key) && "glb" in o.model.urls && "glb_moves" !in o.model.urls && it.install?.commercialBlocked != true }?.let { m ->
        MovesOffer(if (m.installed) null else m.install?.let { p -> p.downloadGb?.takeIf { it > 0 } ?: p.sizeGb } ?: 0.0, moves[o.model.stem])
    }

    val canMake: Boolean get() = source != null && run == null && sending == null && caps?.available == true
}

/** ImageTo3DPage.jsx on the phone: a picture, a run followed until it ends, and the models made so far. */
@HiltViewModel
class ImageTo3dViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    store: MachineStore,
    connections: Connections,
    saved: SavedStateHandle,
    queue: com.guaardvark.mobile.data.GenerationQueue,
    private val runs: Model3dRuns,
) : CreateViewModelBase(store, connections, CreateSurface.MODEL_3D, queue) {
    private val _state = MutableStateFlow(
        ImageTo3dState(source = CastSampleRef.parse(saved.get<String>("cast"))?.let { Picture3d("", cast = it) }),
    )
    val state: StateFlow<ImageTo3dState> = _state.asStateFlow()
    private val _launch = MutableStateFlow<Intent?>(null)
    val launch: StateFlow<Intent?> = _launch.asStateFlow()

    private var follow: Job? = null
    private var sharing: Job? = null
    private var fetch: Job? = null
    private var watch: Job? = null
    private val moving = mutableMapOf<String, Job>()
    private val machineId get() = common.value.machine?.id.orEmpty()

    /** The textured file needs some 170 MB for its textures alone; a small phone draws the lighter one. */
    private val smallPhone: Boolean = (context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager).let { am ->
        am.isLowRamDevice || ActivityManager.MemoryInfo().also(am::getMemoryInfo).totalMem < SMALL_PHONE_BYTES
    }

    override suspend fun loadOptions() {
        val demo = common.value.machine?.isDemo == true
        _state.update { it.copy(demo = demo) }
        if (demo) return
        guarded { c ->
            val caps = c.on(c.imageTo3d, "/api/image-to-3d/capabilities") { capabilities() }.data
            _state.update { it.copy(caps = caps) }
            readModels(c)
            if (caps?.installed == false) watchInstall()
        }
        runs.keptMoves(machineId).forEach { (stem, job) -> if (moving[stem]?.isActive != true) giveMoves(stem, job) }
        if (_state.value.run != null || common.value.submitting) return
        runs.inFlight(machineId)?.let { common.update { c -> c.copy(submitting = true) }; begin(it); return }
        runs.kept(machineId)?.let { k ->
            _state.update { it.copy(source = it.source ?: k.picture) }
            followRun(k.jobId)
        }
    }

    private suspend fun readModels(c: GxClient): List<Model3dDto> {
        val rows = c.on(c.imageTo3d, "/api/image-to-3d/models") { models() }.data?.models.orEmpty()
        _state.update { it.copy(models = rows, modelsRead = true) }
        return rows
    }

    // The picture

    fun pick(uri: Uri) {
        val f = runCatching { describe(context, uri) }.getOrNull() ?: return
        choose(Picture3d(f.name, uri = uri))
    }

    fun pick(f: FileDto) {
        val id = f.intId ?: return
        choose(Picture3d(f.title ?: f.filename, documentId = id))
    }

    private fun choose(p: Picture3d) {
        common.update { it.copy(failure = null, error = null, notice = null) }
        _state.update { it.copy(source = p, library = null, failed = null, lost = false, unknown = false) }
    }

    fun openLibrary() = viewModelScope.launch {
        _state.update { it.copy(library = Library3d()) }
        val c = client() ?: return@launch
        val l = try {
            val rows = c.on(c.library, "/api/files/browse") {
                browse(path = "/", fields = "media", recursive = "1", kinds = "image", sortBy = "date", sortDir = "desc", limit = LIBRARY_PAGE)
            }.data?.documents.orEmpty()
            Library3d(loading = false, items = rows)
        } catch (e: GxError) {
            Library3d(loading = false, error = e)
        }
        _state.update { if (it.library != null) it.copy(library = l) else it }
    }

    fun closeLibrary() = _state.update { it.copy(library = null) }

    // The run

    /** Each run draws a new seed on the machine, so making the same picture again gives another take. */
    fun make() = viewModelScope.launch {
        val src = _state.value.source ?: return@launch
        if (_state.value.run != null || common.value.submitting) return@launch
        common.update { it.copy(submitting = true, failure = null, error = null, notice = null) }
        _state.update { it.copy(failed = null, lost = false, unknown = false) }
        val c = client() ?: return@launch common.update { it.copy(submitting = false) }
        begin(runs.send(machineId, _state.value.models.firstOrNull()?.stem, { _state.value.source ?: src }) { post(c, src) })
    }

    private suspend fun post(c: GxClient, src: Picture3d): ToolJobDto {
        val body = asGxError {
            // Reading a job needs the key or network access; find that out before the card is taken.
            try {
                c.on(c.varkvid, "/api/tools/jobs/$NO_JOB") { toolJob(NO_JOB) }
            } catch (e: GxError.Server) {
                if (e.status != 404) throw e
            }
            val stored = src.storedAt ?: src.uri?.let { send(c, src, it) }
            imageTo3dRequest(uploadUrl = stored, documentId = src.documentId, cast = src.cast)
        }
        return try {
            c.on(c.imageTo3d, "/api/image-to-3d/run") { run(body) }.data ?: throw GxError.Malformed(IllegalStateException("a run answered without its job"))
        } catch (e: GxError.Unreachable) {
            // Not found and refused mean it never arrived; anything else may have been cut off after it did.
            if (e.reason == UnreachableReason.NAME_NOT_FOUND || e.reason == UnreachableReason.REFUSED) throw e
            throw OutcomeUnknown(e)
        }
    }

    /** Waits for a run being sent, then follows it. */
    private fun begin(sent: Deferred<ToolJobDto>) = viewModelScope.launch {
        var unknown = false
        val job = guarded {
            try {
                sent.await()
            } catch (_: OutcomeUnknown) {
                unknown = true
                null
            }
        }
        common.update { it.copy(submitting = false) }
        _state.update { it.copy(sending = null, unknown = unknown) }
        if (job != null) followRun(job.jobId, first = job)
    }

    private suspend fun send(c: GxClient, src: Picture3d, uri: Uri): String {
        val f = describe(context, uri)
        _state.update { it.copy(sending = 0f) }
        val progress = TransferProgress { d, t -> if (t != null && t > 0) _state.update { it.copy(sending = d.toFloat() / t) } }
        val at = c.uploadFor3d(f.name, f.mime, f.size, progress) { context.contentResolver.openInputStream(uri) ?: error("cannot read ${f.name}") }.url
        _state.update { s -> if (s.source == src) s.copy(source = src.copy(storedAt = at)) else s }
        return at
    }

    /** Reads the run until the machine says it ended or no longer knows it. A machine out of reach is asked again until it answers. */
    private fun followRun(id: String, first: ToolJobDto? = null) {
        follow?.cancel()
        _state.update { it.copy(run = Run3d(id, first)) }
        follow = viewModelScope.launch {
            val job = try {
                watchJob(id, away = { e -> _state.update { s -> s.copy(run = s.run?.copy(away = e)) } }) { job ->
                    _state.update { s -> s.copy(run = s.run?.copy(job = job, startedAt = job.begun() ?: s.run.startedAt, away = null)) }
                }
            } catch (e: GxError) {
                // The key went away, not the run: it stays kept and is followed again once this phone is let in.
                _state.update { it.copy(run = null) }
                fail(e)
                return@launch
            }
            val c = client() ?: return@launch
            if (job == null) {
                val before = runs.kept(machineId)?.newest
                val newest = modelsOrNull(c)?.firstOrNull()?.stem
                end()
                // A newer model than the run began with: it finished while nobody looked.
                if (newest == null || newest == before) _state.update { it.copy(lost = true) }
                return@launch
            }
            val rows = modelsOrNull(c).orEmpty()
            end()
            if (job.state == ToolJobState.DONE && job.result?.success == true) {
                val stem = (job.result?.metadata?.get("stem") as? JsonPrimitive)?.contentOrNull
                rows.firstOrNull { it.stem == stem }?.let { open(it) }
            } else {
                _state.update { it.copy(failed = job.result?.error.orEmpty()) }
            }
        }
    }

    /**
     * Reads a tool job until it ends and returns it, or null when the machine no longer knows it.
     * [away] hears why the machine has not answered for a while; a refused key is thrown.
     */
    private suspend fun watchJob(id: String, away: (GxError) -> Unit, news: (ToolJobDto) -> Unit): ToolJobDto? {
        var misses = 0
        // The first read answers at once, so a run picked up again shows how far it is.
        var wait: Int? = null
        while (true) {
            val c = client() ?: throw CancellationException("no machine")
            val job = try {
                c.on(c.varkvid, "/api/tools/jobs/$id") { toolJob(id, waitS = wait) }.data.also { misses = 0; wait = POLL_WAIT_S }
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                if (e is GxError.Refused) throw e
                if (e is GxError.Server && e.status == 404) return null
                if (++misses >= MISSES) away(e)
                delay(RETRY_MS)
                continue
            }
            if (job == null) { delay(RETRY_MS); continue }
            if (job.state.finished) return job
            news(job)
            delay(POLL_GAP_MS)
        }
    }

    /** When the machine began, on this phone's clock. */
    private fun ToolJobDto.begun(): Long? = elapsedS?.let { SystemClock.elapsedRealtime() - (it * 1000).toLong() }

    // Moves for a figure

    /** Gives the figure in the viewer moves; what the machine lacks for that, the same job downloads first. */
    fun addMoves() {
        val stem = _state.value.open?.model?.stem ?: return
        if (moving[stem]?.isActive != true) giveMoves(stem)
    }

    private fun giveMoves(stem: String, known: String? = null) {
        _state.update { it.copy(moves = it.moves + (stem to MovesRun(stem))) }
        fun change(edit: (MovesRun) -> MovesRun) = _state.update { s -> s.moves[stem]?.let { s.copy(moves = s.moves + (stem to edit(it))) } ?: s }
        fun drop() = _state.update { it.copy(moves = it.moves - stem) }
        moving[stem] = viewModelScope.launch {
            val c = client() ?: return@launch drop()
            try {
                val id = known ?: askForMoves(c, stem).also { runs.keepMoves(machineId, stem, it) }
                val job = watchJob(id, away = { e -> change { it.copy(away = e) } }) { job -> change { it.at(job) } }
                runs.forgetMoves(machineId, stem)
                val made = readModels(c).firstOrNull { it.stem == stem }
                if (made != null && "glb_moves" in made.urls) {
                    drop()
                    if (_state.value.open?.model?.stem == stem) open(made, play = FIRST_MOVE)
                } else {
                    change { it.copy(error = job?.result?.error.orEmpty()) }
                }
                // Whether the skeleton model is there now decides what the next button says.
                runCatching { c.on(c.imageTo3d, "/api/image-to-3d/capabilities") { capabilities() }.data }.getOrNull()?.let { caps -> _state.update { it.copy(caps = caps) } }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                change { it.copy(refused = GxError.from(e), installed = null) }
            }
        }
    }

    private suspend fun askForMoves(c: GxClient, stem: String): String =
        c.on(c.imageTo3d, "/api/image-to-3d/models/$stem/moves") { addMoves(stem, buildJsonObject { put("install", JsonPrimitive(true)) }) }.data?.jobId
            ?: throw GxError.Malformed(IllegalStateException("moves answered without a job"))

    private fun MovesRun.at(job: ToolJobDto): MovesRun = when {
        job.stage == INSTALLING -> copy(installed = ((job.progress ?: 0.0) / 100).toFloat().coerceIn(0f, 1f), startedAt = null, away = null)
        job.state == ToolJobState.QUEUED -> copy(installed = null, startedAt = null, away = null)
        // After an install the seconds count the work alone.
        else -> copy(installed = null, startedAt = startedAt ?: (if (installed != null) null else job.begun()) ?: SystemClock.elapsedRealtime(), away = null)
    }

    /** The list again, asked a few times: a finished run should not go unseen over one lost answer. */
    private suspend fun modelsOrNull(c: GxClient): List<Model3dDto>? {
        repeat(LIST_TRIES) { n ->
            try { return readModels(c) } catch (e: GxError) { if (n == LIST_TRIES - 1) fail(e) else delay(RETRY_MS) }
        }
        return null
    }

    private fun end() {
        runs.forget(machineId)
        _state.update { it.copy(run = null) }
    }

    /** The run as Activity lists it, for "Tell me when it's done": the machine files it under its own id. */
    suspend fun listedJob(): com.guaardvark.mobile.net.JobDto? {
        val c = client() ?: return null
        return try {
            c.on(c.ops, "/api/jobs/") { jobs(limit = 50) }.jobs.firstOrNull { isJob(it.title) && it.status !in com.guaardvark.mobile.jobs.JobKinds.TERMINAL }
        } catch (_: GxError) {
            null
        }
    }

    // The models

    /** Opens the viewer and brings the file down, kept on the phone for the next look. */
    fun open(m: Model3dDto, play: String = USUAL_MOVE) {
        fetch?.cancel()
        val key = m.toShow(smallPhone) ?: return
        val path = m.urls.getValue(key)
        // What ended badly last time is not said again.
        _state.update { it.copy(open = Open3d(m, key = key, total = m.sizes[key], play = play.takeIf { p -> Model3dDto.moving(key) && m.moves.any { it.name == p } }), moves = it.moves.filterValues { r -> !r.ended }) }
        fetch = viewModelScope.launch {
            val c = client() ?: return@launch
            val r = runCatching { withContext(Dispatchers.IO) { bring(c, path, m) } }
            r.exceptionOrNull()?.let { if (it is CancellationException) throw it }
            change(m) { it.copy(file = r.getOrNull()).because(r.exceptionOrNull()) }
        }
    }

    private suspend fun bring(c: GxClient, path: String, m: Model3dDto): File {
        val dir = File(context.cacheDir, "models3d/${common.value.machine?.id}").apply { mkdirs() }
        val file = File(dir, path.substringAfterLast('/').substringBefore('?'))
        val size = m.sizes.entries.firstOrNull { m.urls[it.key] == path }?.value
        if (file.isFile && (size == null || file.length() == size)) {
            file.setLastModified(System.currentTimeMillis())
            return file
        }
        trim(dir.parentFile ?: dir, KEEP_BYTES - (size ?: 0))
        if (size != null && dir.usableSpace < size + SPARE_BYTES) throw PhoneStorageException(null)
        // Its own name: a viewer closed and opened again has two of these for a moment.
        val part = File.createTempFile(file.name, ".part", dir)
        try {
            var told = 0L
            part.outputStream().guarded().use { out ->
                c.download(path, out) { d, t ->
                    if (d - told >= TELL_EVERY || d == t) { told = d; change(m) { it.copy(done = d, total = t ?: it.total) } }
                }
            }
            if (!part.renameTo(file)) throw PhoneStorageException(null)
        } finally {
            part.delete()
        }
        return file
    }

    /** Drops the models looked at longest ago until what is left fits in [room]. */
    private fun trim(root: File, room: Long) {
        val files = root.walkTopDown().filter { it.isFile }.sortedByDescending { it.lastModified() }.toList()
        var sum = 0L
        files.forEach { f -> sum += f.length(); if (sum > room) f.delete() }
    }

    private fun change(m: Model3dDto, edit: (Open3d) -> Open3d) =
        _state.update { s -> if (s.open?.model?.stem == m.stem) s.copy(open = edit(s.open)) else s }

    fun retryOpen() { _state.value.open?.let { open(it.model, it.play ?: USUAL_MOVE) } }

    fun closeViewer() {
        fetch?.cancel()
        // A share sheet that opened over another page would be a surprise; a save carries on.
        sharing?.cancel()
        _state.update { it.copy(open = null) }
    }

    /** Carries on if the viewer or the page is closed; the phone then says how it ended. */
    fun save() {
        export(runs.scope) { m, name, write ->
            saveToPhone(context, name, "model", write)
            change(m) { it.copy(saved = true) }
            if (_state.value.open?.model?.stem != m.stem || !watched) tell(context.getString(R.string.saved_to, name, SaveFolder.DOWNLOADS.shown))
        }
    }

    fun share() {
        sharing = export(viewModelScope) { _, name, write -> _launch.value = HandOff.shareIntent(HandOff.put(context, name, write), name) }
    }

    private var watched = true

    override fun onCleared() { watched = false }

    private fun tell(text: String) = Toast.makeText(context, text, Toast.LENGTH_LONG).show()

    /** What went wrong, as the machine's fault or the phone's. */
    private fun Open3d.because(t: Throwable?): Open3d = when {
        t == null -> copy(error = null, phoneFull = false)
        PhoneStorageException.within(t) -> copy(error = null, phoneFull = true)
        else -> copy(error = GxError.from(t), phoneFull = false)
    }

    fun consumeLaunch() { _launch.value = null }

    /**
     * Saves and shares the fullest file whichever one the viewer drew: that is the one other apps
     * want. The viewer's own copy is used when it is that file, so nothing comes down twice.
     */
    private fun export(scope: CoroutineScope, block: suspend (Model3dDto, String, suspend (OutputStream) -> Unit) -> Unit) = scope.launch {
        val open = _state.value.open ?: return@launch
        val m = open.model
        val key = m.toSave ?: return@launch
        val path = m.urls.getValue(key)
        val c = client() ?: return@launch
        change(m) { it.copy(busy = true, error = null, phoneFull = false, saved = false) }
        val failed = try {
            block(m, m.savedName) { out ->
                val here = open.file?.takeIf { open.key == key && it.isFile }
                if (here != null) withContext(Dispatchers.IO) { here.inputStream().use { it.copyTo(out) } } else c.download(path, out, null)
            }
            null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            e
        }
        change(m) { it.copy(busy = false).because(failed) }
        if (failed != null && (!watched || _state.value.open?.model?.stem != m.stem)) {
            tell(if (PhoneStorageException.within(failed)) context.getString(R.string.model3d_phone_full) else context.getString(R.string.media_handoff_failed, failed.message.orEmpty()))
        }
    }

    fun delete(m: Model3dDto) = viewModelScope.launch {
        guarded { c ->
            c.on(c.imageTo3d, "/api/image-to-3d/models/${m.stem}") { delete(m.stem) }
            withContext(Dispatchers.IO) { File(context.cacheDir, "models3d/${common.value.machine?.id}").listFiles { f -> f.name.startsWith(m.stem) }?.forEach { it.delete() } }
            readModels(c)
        }
    }

    // The model pack

    /** Install, as the Image Models window does it: the machine downloads the pack while this reads how far it is. */
    fun install() = viewModelScope.launch {
        val pack = _state.value.caps?.install ?: return@launch
        _state.update { it.copy(installRefused = null) }
        guarded { c ->
            c.on(c.infographic, "/api/batch-image/models/download") { install(buildJsonObject { put("model_path", JsonPrimitive(pack.id)) }) }
            _state.update { it.copy(install = ModelDownloadDto(isDownloading = true, currentModel = pack.id, status = "starting", totalGb = pack.downloadGb ?: 0.0)) }
            watchInstall()
        }
    }

    private fun watchInstall() {
        if (watch?.isActive == true) return
        watch = viewModelScope.launch {
            var was = _state.value.install?.isDownloading == true
            while (true) {
                val c = client() ?: return@launch
                val pack = _state.value.caps?.install?.id
                val d = try {
                    c.on(c.infographic, "/api/batch-image/models/download-status") { downloadStatus() }.data
                } catch (_: GxError) {
                    null
                }
                val mine = d?.isDownloading == true && d.currentModel?.removePrefix("comfy:") == pack
                if (d != null) _state.update { it.copy(install = d.takeIf { mine }, installRefused = d.error?.takeIf { was && !mine } ?: it.installRefused) }
                if (d != null && !mine) {
                    if (was) {
                        val caps = runCatching { c.on(c.imageTo3d, "/api/image-to-3d/capabilities") { capabilities() }.data }.getOrNull()
                        if (caps != null) _state.update { it.copy(caps = caps) }
                    }
                    return@launch
                }
                was = was || mine
                delay(INSTALL_POLL_MS)
            }
        }
    }

    companion object {
        /** tool_jobs.py TOOL_TITLES["generate_3d_model"]. */
        const val JOB_TITLE = "3D model"
        /** The machine lists a run by its latest message: "3D model", "3D model: denoising 4/12", "3D model: done". */
        fun isJob(title: String?) = title == JOB_TITLE || title?.startsWith("$JOB_TITLE: ") == true
        /** Shaped like a tool job's id and never one: asking for it tests the right to read jobs. */
        private const val NO_JOB = "tooljob_000000_000000000000"
        private const val POLL_WAIT_S = 5
        private const val POLL_GAP_MS = 400L
        private const val RETRY_MS = 3_000L
        private const val MISSES = 3
        private const val LIST_TRIES = 4
        private const val INSTALL_POLL_MS = 1_500L
        private const val INSTALLING = "installing"
        /** What a figure does when its viewer opens, and the first thing it does once it can move. */
        private const val USUAL_MOVE = "Idle"
        private const val FIRST_MOVE = "Walk"
        private const val LIBRARY_PAGE = 60
        /** The ring moves this many bytes at a time, not with every read. */
        private const val TELL_EVERY = 512L * 1024
        private const val SPARE_BYTES = 50L * 1024 * 1024
        private const val KEEP_BYTES = 400L * 1024 * 1024
        private const val SMALL_PHONE_BYTES = 3_500L * 1024 * 1024
    }
}
