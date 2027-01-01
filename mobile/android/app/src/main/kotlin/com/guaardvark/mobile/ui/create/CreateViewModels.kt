package com.guaardvark.mobile.ui.create

import android.content.Context
import android.net.Uri
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GenerationQueue
import com.guaardvark.mobile.data.QUEUEABLE_ROUTES
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.net.Delivery
import com.guaardvark.mobile.net.deliveryOf
import kotlinx.serialization.json.JsonObject
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.ACE_STEP_15
import com.guaardvark.mobile.net.ArrangementDto
import com.guaardvark.mobile.net.AudioModelDto
import com.guaardvark.mobile.net.ComfyInstallDto
import com.guaardvark.mobile.net.CreateFailure
import com.guaardvark.mobile.net.CreateSurface
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.ImageModelDto
import com.guaardvark.mobile.net.ImageOptions
import com.guaardvark.mobile.net.ImagePresetDto
import com.guaardvark.mobile.net.PluginStateDto
import com.guaardvark.mobile.net.SoundKind
import com.guaardvark.mobile.net.SoundOptions
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.VideoModelDto
import com.guaardvark.mobile.net.VideoOptions
import com.guaardvark.mobile.net.VideoQueueRowDto
import com.guaardvark.mobile.net.audioDocumentId
import com.guaardvark.mobile.net.buildPrompts
import com.guaardvark.mobile.net.imageRequest
import com.guaardvark.mobile.net.kokoroVoices
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.planRequest
import com.guaardvark.mobile.net.soundRemake
import com.guaardvark.mobile.net.soundRequest
import com.guaardvark.mobile.net.uploadFile
import com.guaardvark.mobile.net.nearestVideoAspect
import com.guaardvark.mobile.net.videoRequest
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import javax.inject.Inject

private const val REMAKE_APPLIED = "remakeApplied"
private const val SOUND_DOC_APPLIED = "soundDocApplied"

/** How many of a batch's files the card shows; the rest are a tap away in Media. */
const val RESULTS_SHOWN = 8

/** How often an install of ComfyUI is read while it runs, and how many reads in a row may fail before it is given up on. */
const val COMFYUI_INSTALL_POLL_MS = 2000L
private const val COMFYUI_INSTALL_MISSES = 15

/** One queued batch or job followed on the create screen until it ends. */
data class Tracked(
    val id: String,
    val label: String,
    val status: String = "queued",
    /** 0 to 100 when the machine reports it. */
    val percent: Int? = null,
    val detail: String? = null,
    val failure: CreateFailure? = null,
    /** The audio document a finished sound job registered. */
    val documentId: Int? = null,
    /** What a finished image or video batch made, read from its library folder. */
    val results: List<FileDto> = emptyList(),
    /** How many files that folder holds, shown or not. */
    val resultsTotal: Int = 0,
    /** The prompt as it was sent, for Retry on a failed card; null where the job cannot be repeated from the card (a video from photos). */
    val again: String? = null,
) {
    val finished: Boolean get() = status in TERMINAL
    val succeeded: Boolean get() = status == "completed" || status == "done"

    /** A video batch paused on the machine: it goes on only when someone resumes it there, so it is no longer polled on a timer. */
    val paused: Boolean get() = status == "paused"

    companion object {
        /** batch_image_generator.py, batch_video_generator.py and the Audio Foundry job statuses that end a job. */
        val TERMINAL = setOf("completed", "done", "error", "failed", "cancelled")
    }
}

/** What every create screen shares: the prompt, the jobs it started, and why the machine said no. */
data class CreateCommon(
    val machine: SavedMachine? = null,
    val prompt: String = "",
    val submitting: Boolean = false,
    val tracked: List<Tracked> = emptyList(),
    val failure: CreateFailure? = null,
    val error: GxError? = null,
    /** A line from the machine after queueing ("GPU in use by …; your batch is queued"). */
    val notice: String? = null,
    val startingPlugin: Boolean = false,
    /** ComfyUI is being installed on the machine: the job's own words and percent ("Downloading… 40%"). */
    val installingComfyui: String? = null,
    /** The machine was away; the request waits in the queue (shown in Activity). */
    val queued: Boolean = false,
    /** The send may have reached the machine; nothing was queued. */
    val outcomeUnknown: Boolean = false,
    /** A pull to refresh is reading the screen's choices and jobs again. */
    val refreshing: Boolean = false,
)

/**
 * The shared half of the create view models: the selected machine's client,
 * refusals turned into [CreateFailure], the explicit Start for a stopped
 * service, and polling a queued job until it ends.
 */
abstract class CreateViewModelBase(
    protected val store: MachineStore,
    protected val connections: Connections,
    private val surface: CreateSurface,
    private val queue: GenerationQueue,
) : ViewModel() {
    protected val common = MutableStateFlow(CreateCommon())
    val commonState: StateFlow<CreateCommon> = common.asStateFlow()
    /** Tells the followed jobs to read now instead of at their next tick. */
    private val nudges = kotlinx.coroutines.flow.MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    private val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)
    /** The first read of the screen's choices (models, presets) has answered or failed. */
    protected val optionsRead = MutableStateFlow(false)

    init {
        viewModelScope.launch {
            val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return@launch
            common.update { it.copy(machine = m) }
            try { loadOptions() } finally { optionsRead.value = true }
        }
        viewModelScope.launch { pulls.refreshing.collect { r -> common.update { it.copy(refreshing = r) } } }
    }

    /**
     * Pull to refresh: the models, presets and other choices read again (a model installed in the
     * web UI shows up), and every job this screen follows reads its state now, once, in place of
     * its next timed read.
     */
    fun pull() = pulls.pull {
        nudges.tryEmit(Unit)
        loadOptions()
    }

    fun client(): GxClient? = common.value.machine?.let { connections.client(it) }

    /** The machine's job behind the batch [batchId] this screen started, for following it in the background. */
    suspend fun jobOf(batchId: String): com.guaardvark.mobile.net.JobDto? {
        val c = client() ?: return null
        return try {
            c.on(c.ops, "/api/jobs/") { jobs(limit = 50) }.jobs.firstOrNull { it.id == batchId || it.id.endsWith(":$batchId") }
        } catch (_: GxError) {
            null
        }
    }

    protected abstract suspend fun loadOptions()

    fun setPrompt(text: String) = common.update { it.copy(prompt = text) }

    /**
     * Opened from a finished item's Adjust or Retry: its prompt goes in the box once, and for
     * Retry ("go") the screen sends it once its choices are read, with the screen's own settings.
     * Each happens once per opening, not again when the screen is rebuilt.
     */
    protected fun remakeFrom(saved: SavedStateHandle, send: () -> Unit) {
        val prompt = saved.get<String>("prompt")?.takeIf { it.isNotBlank() } ?: return
        if (saved.get<Boolean>(REMAKE_APPLIED) == true) return
        saved[REMAKE_APPLIED] = true
        setPrompt(prompt)
        if (saved.get<String>("go") == "true") viewModelScope.launch { optionsRead.first { it }; send() }
    }

    fun dismiss() = common.update { it.copy(failure = null, error = null, notice = null, queued = false, outcomeUnknown = false) }

    /** A failed call as the screen shows it: a key or network refusal, or the generator's own reason. */
    protected fun fail(e: GxError) {
        val f = CreateFailure.from(e, surface)
        common.update { it.copy(submitting = false, failure = f, error = if (f == null) e else null) }
    }

    protected suspend fun <T> guarded(block: suspend (GxClient) -> T): T? {
        val c = client() ?: run {
            common.update { it.copy(submitting = false) }
            return null
        }
        return try {
            block(c)
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            fail(e)
            null
        }
    }

    /**
     * Sends a generation. When the machine is away and the request certainly did
     * not leave the phone, it is saved in the queue (Activity shows it) and sent
     * when the machine answers. When it may have reached the machine, the screen
     * says so and nothing is queued: the person decides whether to try again.
     */
    protected suspend fun <T> sendOrQueue(route: String, body: JsonObject, summary: String, block: suspend (GxClient) -> T): T? {
        val c = client() ?: run {
            common.update { it.copy(submitting = false) }
            return null
        }
        return try {
            block(c)
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            val m = common.value.machine
            when {
                e.isAway() && deliveryOf(e) == Delivery.NOT_SENT && m != null && route in QUEUEABLE_ROUTES -> {
                    queue.enqueue(m.id, route, body, summary)
                    common.update { it.copy(submitting = false, prompt = "", queued = true) }
                }
                e is GxError.Unreachable -> common.update { it.copy(submitting = false, outcomeUnknown = true) }
                else -> fail(e)
            }
            null
        }
    }

    /** POST /api/plugins/<id>/start, only when the person taps Start on the refusal. */
    fun startPlugin(id: String) = viewModelScope.launch {
        common.update { it.copy(startingPlugin = true) }
        val r = guarded { c -> c.on(c.create, "/api/plugins/$id/start") { startPlugin(id) } }
        common.update { it.copy(startingPlugin = false) }
        if (r != null) {
            // A gated start (cooldown, GPU exclusivity) answers 200 with success false and says why.
            val gated = r.data?.get("success")?.let { (it as? JsonPrimitive)?.contentOrNull } == "false"
            common.update { it.copy(failure = if (gated) CreateFailure(r.message ?: "") else null, notice = if (gated) null else r.message) }
            if (!gated) loadOptions()
        }
    }

    /**
     * POST /api/plugins/comfyui/install, only when the person taps Install on a refusal that says
     * the machine has no ComfyUI. The job is followed until it ends; [then] (the request that was
     * refused) runs once ComfyUI is installed and running. A refused or failed install is shown in
     * the machine's words, with no second Install.
     */
    fun installComfyui(everyMs: Long = COMFYUI_INSTALL_POLL_MS, then: () -> Unit) = viewModelScope.launch {
        if (common.value.installingComfyui != null) return@launch
        common.update { it.copy(installingComfyui = "") }
        var job = guarded { c -> c.on(c.create, "/api/plugins/comfyui/install") { installComfyui() } }?.data
        var misses = 0
        while (job?.running == true) {
            val at = job
            common.update { it.copy(installingComfyui = installLine(at)) }
            delay(everyMs)
            val c = client() ?: break
            job = try {
                c.on(c.create, "/api/plugins/comfyui/update/status") { comfyuiInstallStatus() }.data.also { misses = 0 }
            } catch (e: GxError) {
                // The backend restarts ComfyUI's host of work while it installs; a few missed reads are not the end.
                if (++misses > COMFYUI_INSTALL_MISSES) { fail(e); null } else at
            }
        }
        common.update { it.copy(installingComfyui = null) }
        val ended = job
        when {
            ended == null -> Unit // guarded() or the last read already said why
            ended.succeeded -> { common.update { it.copy(failure = null, error = null) }; loadOptions(); then() }
            else -> common.update { it.copy(failure = CreateFailure(ended.message?.ifEmpty { null } ?: ended.phaseLabel ?: ended.state ?: "")) }
        }
    }

    private fun installLine(job: ComfyInstallDto): String =
        listOfNotNull(job.phaseLabel?.ifEmpty { null }, job.percent?.let { "${it.toInt()}%" }).joinToString(" ")

    protected fun track(t: Tracked, poll: suspend (GxClient, Tracked) -> Tracked, everyMs: Long) {
        common.update { s -> s.copy(tracked = listOf(t) + s.tracked.filterNot { it.id == t.id }) }
        viewModelScope.launch {
            var cur = t
            var misses = 0
            while (!cur.finished) {
                // A paused batch is read again only on a pull to refresh, which sends a nudge.
                if (cur.paused) nudges.first() else kotlinx.coroutines.withTimeoutOrNull(everyMs) { nudges.first() }
                val c = client() ?: return@launch
                cur = try {
                    poll(c, cur).also { misses = 0 }
                } catch (e: CancellationException) {
                    throw e
                } catch (e: GxError) {
                    // A blip (Wi-Fi handover) keeps the last state; a job the machine forgot ends here.
                    if (e is GxError.Server && e.status == 404 || ++misses > 20) cur.copy(status = "error", detail = e.message) else cur
                }
                common.update { s -> s.copy(tracked = s.tracked.map { if (it.id == cur.id) cur else it }) }
            }
            val root = resultsRoot
            if (cur.succeeded && root != null) {
                val c = client() ?: return@launch
                // A batch files its output in <root>/<batch id>; a folder that was renamed or moved leaves the card as it was.
                val folder = try {
                    c.on(c.library, "/api/files/browse") {
                        browse(path = "$root/${cur.id}", fields = "media", mediaOnly = "1", sortBy = "name", sortDir = "asc", limit = RESULTS_SHOWN)
                    }.data
                } catch (e: CancellationException) {
                    throw e
                } catch (_: GxError) {
                    null
                }
                val made = folder?.documents.orEmpty()
                if (made.isNotEmpty()) {
                    val total = maxOf(folder?.totalDocuments ?: 0, made.size)
                    common.update { s -> s.copy(tracked = s.tracked.map { if (it.id == cur.id) it.copy(results = made, resultsTotal = total) else it }) }
                }
            }
        }
    }

    /** The library folder a batch's output goes under, for showing it on the card; null where a job says what it made itself. */
    protected open val resultsRoot: String? = null

    fun dismissTracked(id: String) = common.update { s -> s.copy(tracked = s.tracked.filterNot { it.id == id }) }
}

// ---------------------------------------------------------------------------

data class ImageCreateState(
    val options: ImageOptions = ImageOptions(),
    val perLine: Boolean = false,
    val models: List<ImageModelDto> = emptyList(),
    val unavailable: List<ImageModelDto> = emptyList(),
    val autoModel: String? = null,
    val styles: List<String> = emptyList(),
    val presets: List<ImagePresetDto> = emptyList(),
    val warnings: List<String> = emptyList(),
) {
    /** A picked model that is not on disk holds Generate, as modelInstallNeed does on the page. */
    val needsInstall: ImageModelDto? get() = models.firstOrNull { it.id == options.model && !it.isDownloaded }
}

/** BatchImageGeneratorPage's single and bulk modes. */
@HiltViewModel
class ImageCreateViewModel @Inject constructor(store: MachineStore, connections: Connections, queue: GenerationQueue, saved: SavedStateHandle) :
    CreateViewModelBase(store, connections, CreateSurface.IMAGE, queue) {
    private val _state = MutableStateFlow(ImageCreateState())
    val state: StateFlow<ImageCreateState> = _state.asStateFlow()

    init { remakeFrom(saved) { generate() } }

    override suspend fun loadOptions() {
        guarded { c ->
            val m = c.on(c.create, "/api/batch-image/models") { imageModels() }.data
            val p = runCatching { c.on(c.create, "/api/batch-image/presets") { imagePresets() }.data }.getOrNull()
            _state.update { s ->
                s.copy(
                    models = m?.models.orEmpty(), unavailable = m?.unavailable.orEmpty(), autoModel = m?.autoModel,
                    styles = p?.styles.orEmpty(), presets = p?.presets?.values?.toList().orEmpty(),
                    // The machine's default style applies on the first read; a re-read keeps the person's choice.
                    options = if (s.styles.isEmpty()) s.options.copy(style = p?.defaultStyle ?: s.options.style) else s.options,
                )
            }
        }
    }

    fun setOptions(o: ImageOptions) = _state.update { it.copy(options = o) }
    fun setPerLine(on: Boolean) = _state.update { it.copy(perLine = on) }

    fun promptsToSend(): List<String> = _state.value.let { s -> buildPrompts(common.value.prompt, s.perLine, s.options.lookAndFeel, s.options.quantity) }

    fun generate() = viewModelScope.launch {
        val prompts = promptsToSend()
        if (prompts.isEmpty() || common.value.submitting || _state.value.needsInstall != null) return@launch
        val sent = common.value.prompt
        common.update { it.copy(submitting = true, failure = null, error = null, notice = null, queued = false, outcomeUnknown = false) }
        val body = imageRequest(prompts, _state.value.options)
        val route = "/api/batch-image/generate/prompts"
        val q = sendOrQueue(route, body, prompts.first()) { c -> c.on(c.create, route) { generateImages(body) }.data } ?: return@launch
        _state.update { it.copy(warnings = q.validation?.warnings.orEmpty()) }
        common.update { it.copy(submitting = false, prompt = "") }
        track(Tracked(q.batchId, prompts.first(), detail = null, again = sent), { c, t ->
            val s = c.on(c.create, "/api/batch-image/status") { imageStatus(t.id) }.data ?: return@track t
            t.copy(
                status = s.status, percent = s.percent,
                detail = s.gpuWaitReason ?: "${s.completed}/${s.total}",
                failure = if (s.status == "error" || s.status == "failed" || s.failed > 0) CreateFailure.of(s.failure, s.error, CreateSurface.IMAGE) else null,
            )
        }, everyMs = 2000)
    }

    fun cancel(id: String) = viewModelScope.launch { guarded { c -> c.on(c.create, "/api/batch-image/cancel") { cancelImages(id) } } }

    override val resultsRoot = "/Images"
}

// ---------------------------------------------------------------------------

/** A photo from the phone on its way to (or in) the library, used as a start frame. */
data class StartImage(val name: String, val documentId: Int? = null, val uploading: Boolean = true, val localUri: Uri? = null, val width: Int? = null, val height: Int? = null)

data class VideoCreateState(
    val options: VideoOptions = VideoOptions(),
    val models: List<VideoModelDto> = emptyList(),
    val activeT2v: String? = null,
    val activeI2v: String? = null,
    val startImages: List<StartImage> = emptyList(),
    val queue: List<VideoQueueRowDto> = emptyList(),
) {
    val imageMode: Boolean get() = startImages.isNotEmpty()

    /** The model this request renders with: the picked one, else the machine's active one for the mode. */
    val effectiveModel: String? get() = options.model ?: if (imageMode) activeI2v else activeT2v
    val effective: VideoModelDto? get() = models.firstOrNull { it.id == effectiveModel }

    /** Camera and Photos show when the model that would render takes a start image. */
    val takesImage: Boolean get() = effective?.capabilities?.i2v ?: models.any { it.isReady && it.capabilities.i2v }

    /** The page's pre-flight: never queue on a model that is not fully installed. */
    val notReady: VideoModelDto? get() = effective?.takeIf { !it.isReady }

    val choices: List<VideoModelDto> get() = models.filter { it.generates && (if (imageMode) it.capabilities.i2v else it.capabilities.t2v) }
}

/** VideoGeneratorPage's text and image modes, with the queue panel. */
@HiltViewModel
class VideoCreateViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    store: MachineStore,
    connections: Connections,
    saved: SavedStateHandle,
    queue: GenerationQueue,
) : CreateViewModelBase(store, connections, CreateSurface.VIDEO, queue) {
    private val _state = MutableStateFlow(VideoCreateState())
    val state: StateFlow<VideoCreateState> = _state.asStateFlow()

    init {
        // "Make a video from this" on a Media picture: that document is the start frame.
        saved.get<String>("image")?.toIntOrNull()?.let { id ->
            _state.update { it.copy(startImages = listOf(StartImage(saved.get<String>("name") ?: "#$id", id, uploading = false))) }
        }
        remakeFrom(saved) { generate() }
        viewModelScope.launch {
            while (true) {
                delay(QUEUE_EVERY_MS)
                client()?.let { c -> runCatching { c.on(c.create, "/api/batch-video/queue") { videoQueue() }.data }.getOrNull() }
                    ?.let { q -> _state.update { it.copy(queue = q.queue) } }
            }
        }
    }

    override suspend fun loadOptions() {
        guarded { c ->
            val m = c.on(c.create, "/api/batch-video/models") { videoModels() }.data
            _state.update { it.copy(models = m?.models.orEmpty(), activeT2v = m?.activeT2v, activeI2v = m?.activeI2v) }
            runCatching { c.on(c.create, "/api/batch-video/queue") { videoQueue() }.data }.getOrNull()?.let { q -> _state.update { it.copy(queue = q.queue) } }
        }
    }

    fun setOptions(o: VideoOptions) = _state.update { it.copy(options = o) }

    /**
     * Uploads a picked or captured photo as the Video page does (Files > Images,
     * auto_index off) and keeps its document id for image_paths. The Images
     * folder is the page's; a machine without it takes the photo at the root.
     */
    fun addPhoto(uri: Uri) = viewModelScope.launch {
        // A picked photo may live in the cloud, so its name and size are read off the main thread.
        val (f, size) = withContext(Dispatchers.IO) { runCatching { describe(context, uri) }.getOrNull()?.let { it to pictureSize(uri) } } ?: return@launch
        val key = uri.toString()
        val (w, h) = size
        // Back from the camera the screen may have been rebuilt, and its machine is still being read.
        withTimeoutOrNull(MACHINE_WAIT_MS) { common.first { it.machine != null } }
        _state.update { it.copy(startImages = it.startImages + StartImage(f.name, localUri = uri, width = w, height = h)) }
        val doc = guarded { c ->
            val open = { context.contentResolver.openInputStream(uri) ?: error("cannot read ${f.name}") }
            try {
                c.uploadFile(f.name, f.mime, f.size, UploadTarget(folderPath = IMAGES_FOLDER), autoIndex = false, open = open)
            } catch (e: GxError.Server) {
                if (e.status != 400 || e.serverMessage?.contains("Folder not found") != true) throw e
                c.uploadFile(f.name, f.mime, f.size, UploadTarget(folderPath = "/"), autoIndex = false, open = open)
            }
        }
        _state.update { s ->
            s.copy(startImages = s.startImages.mapNotNull {
                if (it.localUri?.toString() != key) it else doc?.intId?.let { id -> it.copy(documentId = id, uploading = false) }
            })
        }
    }

    /** The picture's pixel size from its header alone, or nulls when it cannot be read. */
    private fun pictureSize(uri: Uri): Pair<Int?, Int?> = runCatching {
        val o = android.graphics.BitmapFactory.Options().apply { inJustDecodeBounds = true }
        context.contentResolver.openInputStream(uri)?.use { android.graphics.BitmapFactory.decodeStream(it, null, o) }
        if (o.outWidth > 0 && o.outHeight > 0) o.outWidth to o.outHeight else null to null
    }.getOrDefault(null to null)

    fun removePhoto(i: StartImage) = _state.update { s -> s.copy(startImages = s.startImages - i) }

    fun generate() = viewModelScope.launch {
        val s = _state.value
        val text = common.value.prompt
        val refs = s.startImages.mapNotNull { it.documentId?.toString() }
        if (common.value.submitting || s.startImages.any { it.uploading } || s.notReady != null) return@launch
        if (refs.isEmpty() && text.isBlank()) return@launch
        common.update { it.copy(submitting = true, failure = null, error = null, notice = null, queued = false, outcomeUnknown = false) }
        val first = s.startImages.firstOrNull()
        val body = videoRequest(text, refs, s.options, aspectRatio = if (refs.isEmpty()) null else nearestVideoAspect(first?.width, first?.height))
        val route = if (refs.isEmpty()) "/api/batch-video/generate/text" else "/api/batch-video/generate/image"
        val summary = text.lineSequence().firstOrNull { it.isNotBlank() }?.trim() ?: s.startImages.firstOrNull()?.name.orEmpty()
        val q = sendOrQueue(route, body, summary) { c ->
            if (refs.isEmpty()) c.on(c.create, route) { generateVideoFromText(body) }.data
            else c.on(c.create, route) { generateVideoFromImages(body) }.data
        } ?: return@launch
        common.update { it.copy(submitting = false, prompt = if (refs.isEmpty()) "" else it.prompt, notice = q.gpu?.message) }
        track(Tracked(q.batchId, text.lineSequence().firstOrNull { it.isNotBlank() }?.trim() ?: s.startImages.first().name, again = text.takeIf { refs.isEmpty() }), { c, t ->
            val st = c.on(c.create, "/api/batch-video/status") { videoStatus(t.id) }.data ?: return@track t
            t.copy(
                status = st.status, percent = st.percent?.toInt(),
                detail = listOfNotNull(st.stage, "${st.completed}/${st.total}").joinToString(" · "),
                failure = if (st.status == "error" || st.failed > 0) CreateFailure.of(st.failure ?: st.results.firstOrNull { !it.success }?.failure, st.error, CreateSurface.VIDEO) else null,
            )
        }, everyMs = 2000)
    }

    fun cancel(id: String) = viewModelScope.launch { guarded { c -> c.on(c.create, "/api/batch-video/cancel") { cancelVideo(id) } } }

    override val resultsRoot = "/Videos"

    companion object {
        const val IMAGES_FOLDER = "/Images"
        const val QUEUE_EVERY_MS = 5000L
    }
}

// ---------------------------------------------------------------------------

data class SoundCreateState(
    val kind: SoundKind = SoundKind.MUSIC,
    val options: SoundOptions = SoundOptions(),
    val plugin: PluginStateDto = PluginStateDto(),
    val models: List<AudioModelDto> = emptyList(),
    /** Kokoro's voices as (id, label), from /api/audio-foundry/voices. */
    val voices: List<Pair<String, String>> = emptyList(),
    /** ACE-Step 1.5's plan, shown and edited before it renders. */
    val arrangement: ArrangementDto? = null,
    val arranging: Boolean = false,
) {
    val musicModels: List<AudioModelDto> get() = models.filter { it.group == "music" }

    /** The catalog rows this tab needs (AudioFoundryPage idsForTab), any one of them for speech. */
    val missing: AudioModelDto? get() = when (kind) {
        SoundKind.MUSIC -> models.firstOrNull { it.id == options.musicModel && !it.installed }
        SoundKind.FX -> models.firstOrNull { it.id == "stable-audio-open" && !it.installed }
        SoundKind.SPEECH -> models.filter { it.id == "chatterbox" || it.id == "kokoro" }.takeIf { r -> r.isNotEmpty() && r.none { it.installed } }?.first()
    }

    /** MiniMax Music 3 runs through ComfyUI; everything else needs the Audio Foundry service. */
    val needsService: Boolean get() = !(kind == SoundKind.MUSIC && options.musicModel.startsWith("minimax-music3"))
    val ace15: Boolean get() = kind == SoundKind.MUSIC && options.musicModel == ACE_STEP_15
}

/**
 * The music model the tab opens on. The built-in default stands only while it is installed:
 * otherwise ACE-Step 1.5 when it is (its catalog row says it is the default once installed),
 * else the first installed music model. A model the person picked is kept.
 */
internal fun startingMusicModel(current: String, models: List<AudioModelDto>): String {
    if (current != SoundOptions().musicModel) return current
    val music = models.filter { it.group == "music" }
    if (music.any { it.id == current && it.installed }) return current
    return music.firstOrNull { it.id == ACE_STEP_15 && it.installed }?.id
        ?: music.firstOrNull { it.installed }?.id
        ?: current
}

/**
 * The Sound screen's last kind and options while the app runs, so leaving the screen and coming back
 * keeps the song's settings (the web page saves them the same way). Nothing is written to disk.
 */
@javax.inject.Singleton
class SoundFormMemory @Inject constructor() {
    var kind: SoundKind = SoundKind.MUSIC
    var options: SoundOptions = SoundOptions()
    /** The style prompt (or the text to speak), kept as the web page keeps its drafts. */
    var prompt: String = ""
}

/** AudioFoundryPage's Music, FX and Voice tabs (voice cloning stays in the web UI behind its consent steps). */
@HiltViewModel
class SoundCreateViewModel @Inject constructor(
    store: MachineStore,
    connections: Connections,
    queue: GenerationQueue,
    saved: SavedStateHandle,
    private val memory: SoundFormMemory,
) : CreateViewModelBase(store, connections, CreateSurface.SOUND, queue) {
    private val _state = MutableStateFlow(SoundCreateState(kind = memory.kind, options = memory.options))
    val state: StateFlow<SoundCreateState> = _state.asStateFlow()

    init {
        // The kept draft first, so a remake (Adjust or Retry on a song) replaces it.
        if (memory.prompt.isNotBlank()) setPrompt(memory.prompt)
        remakeFrom(saved) {}
        restoreFrom(saved)
        viewModelScope.launch { common.collect { memory.prompt = it.prompt } }
    }

    /**
     * Adjust on a song or effect: its document's metadata refills the tab, the length, the words and,
     * for ACE-Step 1.5, the accepted arrangement (AudioFoundryPage's retry_doc). Once per opening, after the screen's options are read;
     * when the machine cannot be asked, the prompt remakeFrom put in the box stays.
     */
    private fun restoreFrom(saved: SavedStateHandle) {
        val doc = saved.get<String>("doc")?.toIntOrNull() ?: return
        if (saved.get<Boolean>(SOUND_DOC_APPLIED) == true) return
        saved[SOUND_DOC_APPLIED] = true
        viewModelScope.launch {
            // After the machine answered and the models are read, so the model list does not replace the song's model.
            optionsRead.first { it }
            val meta = guarded { c -> c.on(c.library, "/api/files/document/$doc") { document(doc) }.data?.metadata } ?: return@launch
            val r = soundRemake(meta, _state.value.options) ?: return@launch
            memory.kind = r.kind
            memory.options = r.options
            _state.update { it.copy(kind = r.kind, options = r.options, arrangement = r.arrangement) }
            setPrompt(r.prompt)
        }
    }

    override suspend fun loadOptions() {
        guarded { c ->
            val m = c.on(c.create, "/api/audio-foundry/models") { audioModels() }
            _state.update { it.copy(plugin = m.plugin, models = m.models, options = it.options.copy(musicModel = startingMusicModel(it.options.musicModel, m.models))) }
            val v = runCatching { c.on(c.create, "/api/audio-foundry/voices") { audioVoices() } }.getOrNull()
            _state.update { it.copy(voices = kokoroVoices(v)) }
        }
    }

    fun setKind(k: SoundKind) {
        memory.kind = k
        _state.update { it.copy(kind = k, arrangement = null) }
    }

    fun setOptions(o: SoundOptions) {
        memory.options = o
        _state.update { it.copy(options = o, arrangement = if (o.musicModel != it.options.musicModel) null else it.arrangement) }
    }
    fun editArrangement(a: ArrangementDto?) = _state.update { it.copy(arrangement = a) }

    /** ACE-Step 1.5: ask the planner first (nothing renders); the person reads and edits the plan, then Generate renders it. */
    fun arrange() = viewModelScope.launch {
        val prompt = common.value.prompt.trim()
        if (prompt.isEmpty()) return@launch
        _state.update { it.copy(arranging = true) }
        common.update { it.copy(failure = null, error = null) }
        val r = guarded { c -> c.on(c.create, "/api/audio-foundry/plan-music") { planMusic(planRequest(prompt, _state.value.options)) } }
        val a = r?.get("arrangement")?.let { runCatching { GxJson.decodeFromJsonElement(ArrangementDto.serializer(), it) }.getOrNull() }
        _state.update { it.copy(arranging = false, arrangement = a?.takeIf { x -> x.caption.isNotBlank() }) }
    }

    fun generate() = viewModelScope.launch {
        val s = _state.value
        val prompt = common.value.prompt.trim()
        if (prompt.isEmpty() || common.value.submitting || s.missing != null) return@launch
        if (s.ace15 && s.arrangement == null) return@launch
        common.update { it.copy(submitting = true, failure = null, error = null, notice = null, queued = false, outcomeUnknown = false) }
        val body = soundRequest(s.kind, prompt, s.options, s.arrangement)
        // Only music is queued; sound effects and speech need the machine there (speech can use a cloned voice).
        val route = if (s.kind == SoundKind.MUSIC) "/api/audio-foundry/generate/music" else "/api/audio-foundry/generate/${if (s.kind == SoundKind.FX) "fx" else "voice"}"
        val r = sendOrQueue(route, body, prompt) { c ->
            when (s.kind) {
                SoundKind.MUSIC -> c.on(c.create, "/api/audio-foundry/generate/music") { generateMusic(body) }
                SoundKind.FX -> c.on(c.create, "/api/audio-foundry/generate/fx") { generateFx(body) }
                SoundKind.SPEECH -> c.on(c.create, "/api/audio-foundry/generate/voice") { generateVoice(body) }
            }
        } ?: return@launch
        common.update { it.copy(submitting = false) }
        _state.update { it.copy(arrangement = null) }
        val jobId = (r["job_id"] as? JsonPrimitive)?.contentOrNull
        if (jobId == null) {
            // Short work answers inline with the registered document (finishWithResult).
            track(Tracked(r.hashCode().toString(), prompt, status = "done", documentId = audioDocumentId(r), again = prompt), { _, t -> t }, everyMs = 0)
            return@launch
        }
        track(Tracked(jobId, prompt, again = prompt), { c, t ->
            val j = c.on(c.create, "/api/audio-foundry/jobs") { audioJob(t.id) }
            t.copy(
                status = j.status,
                percent = j.progress?.takeIf { it.total > 0 }?.let { it.current * 100 / it.total },
                documentId = audioDocumentId(j.result),
                failure = if (j.status == "error") CreateFailure.of(null, j.error, CreateSurface.SOUND) else null,
            )
        }, everyMs = 3000)
    }

    fun cancel(id: String) = viewModelScope.launch { guarded { c -> c.on(c.create, "/api/audio-foundry/jobs/cancel") { cancelAudioJob(id) } } }
}

/** How long an added photo waits for the saved machine to be read. */
private const val MACHINE_WAIT_MS = 5_000L
