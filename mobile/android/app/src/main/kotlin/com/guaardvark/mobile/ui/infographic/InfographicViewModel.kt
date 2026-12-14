package com.guaardvark.mobile.ui.infographic

import android.content.Context
import androidx.core.content.edit
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.BatchSummaryDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ImageQueueRowDto
import com.guaardvark.mobile.net.InfographicBatchDto
import com.guaardvark.mobile.net.InfographicForm
import com.guaardvark.mobile.net.InfographicModelDto
import com.guaardvark.mobile.net.InfographicPreviewDto
import com.guaardvark.mobile.net.InfographicStatusDto
import com.guaardvark.mobile.net.InfographicText
import com.guaardvark.mobile.net.ModelDownloadDto
import com.guaardvark.mobile.net.POLLABLE_BATCH_STATUSES
import com.guaardvark.mobile.net.TERMINAL_BATCH_STATUSES
import com.guaardvark.mobile.net.clampQuantity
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
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import javax.inject.Inject

/** A line for the person: a web UI key with arguments, or the machine's own words. */
data class InfoNotice(val key: String? = null, val text: String? = null, val args: Map<String, Any?> = emptyMap(), val error: Boolean = false)

/** The prompt preview: open while loading, then the prompt or why it failed. */
data class PreviewState(val loading: Boolean = true, val data: InfographicPreviewDto? = null, val error: String? = null)

data class InfographicUiState(
    val machine: SavedMachine? = null,
    val form: InfographicForm = InfographicForm(),
    /** Null until the model list has answered. */
    val status: InfographicStatusDto? = null,
    val statusError: GxError? = null,
    val queue: List<ImageQueueRowDto> = emptyList(),
    val history: List<BatchSummaryDto> = emptyList(),
    val historyLoaded: Boolean = false,
    val currentBatchId: String? = null,
    val currentBatch: InfographicBatchDto? = null,
    val queuing: Boolean = false,
    val refusal: GxError.Refused? = null,
    val notice: InfoNotice? = null,
    val preview: PreviewState? = null,
    /** The models dialog: its list, and the image downloader's run. */
    val modelsOpen: Boolean = false,
    val models: List<InfographicModelDto>? = null,
    val modelsError: String? = null,
    val download: ModelDownloadDto? = null,
) {
    val installed: List<InfographicModelDto> get() = status?.models.orEmpty().filter { it.installed }
    val blocked: String? get() = InfographicText.blockedReason(form, installed.isNotEmpty())
    val activeCount: Int get() = queue.count { it.status in POLLABLE_BATCH_STATUSES }
    val currentRunning: Boolean get() = currentBatchId != null && (currentBatch == null || currentBatch.running)
}

/**
 * InfographicGenerator.jsx on the phone: compose a structured or freeform infographic, queue it
 * on the image batch queue (/api/infographic/batch), follow the queue and the open batch as the
 * page polls them, read recent infographics back, Adjust & Retry, preview the prompt, and install
 * a model from the models dialog. The page polls rather than listens, so this does too, only
 * while shown.
 */
@HiltViewModel
class InfographicViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
    @ApplicationContext context: Context,
) : ViewModel() {
    private val prefs = context.getSharedPreferences("gx_infographic", Context.MODE_PRIVATE)
    private val _state = MutableStateFlow(InfographicUiState(form = savedForm()))
    val state: StateFlow<InfographicUiState> = _state.asStateFlow()
    private var live: Job? = null
    private var downloadWatch: Job? = null

    /** A batch already rendering when the screen opened is followed once, as the page does. */
    private var followed = false

    /** A model the form was loaded with, kept until the model list has arrived. */
    private var pendingModel: String? = null

    private suspend fun client(): GxClient? {
        val m = _state.value.machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { m -> _state.update { it.copy(machine = m) } } ?: return null
        return connections.client(m)
    }

    fun clientNow(): GxClient? = _state.value.machine?.let { connections.client(it) }

    // ------------------------------------------------------------------ saved settings

    /** SETTING_DEFAULTS and the settings the tab remembers between visits. */
    private fun savedForm() = InfographicForm(
        freeform = prefs.getString("mode", "structured") == "freeform",
        style = prefs.getString("style", null) ?: InfographicForm().style,
        aspect = prefs.getString("aspect", null) ?: InfographicForm().aspect,
        model = prefs.getString("model", "") ?: "",
        quantity = clampQuantity(prefs.getInt("quantity", 1)),
    )

    private fun save(f: InfographicForm) = prefs.edit {
        putString("mode", if (f.freeform) "freeform" else "structured")
        putString("style", f.style); putString("aspect", f.aspect); putString("model", f.model); putInt("quantity", f.quantity)
    }

    /** Reset settings: a first visit's values; the text stays. */
    fun resetSettings() {
        prefs.edit { clear() }
        val s = _state.value
        val installed = s.installed.map { it.id }
        val model = s.status?.defaultModel?.takeIf { it in installed } ?: installed.firstOrNull() ?: ""
        val f = s.form.copy(style = InfographicForm().style, aspect = InfographicForm().aspect, quantity = 1, model = model)
        _state.update { it.copy(form = f, notice = InfoNotice("layout.savedSettings.resetDone")) }
        if (s.status != null) save(f)
    }

    fun edit(change: (InfographicForm) -> InfographicForm) {
        val f = change(_state.value.form).let { it.copy(quantity = clampQuantity(it.quantity)) }
        _state.update { it.copy(form = f) }
        if (_state.value.status != null) save(f)
    }

    private fun hidden(): Set<String> = prefs.getStringSet("hidden", emptySet()).orEmpty()

    // ------------------------------------------------------------------ live while shown

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            launch { refreshStatus(c) }
            launch { loadHistory(c) }
            var slow = 0
            while (true) {
                val s = _state.value
                val busy = s.activeCount > 0 || s.currentRunning
                // useImageBatchQueue: 2.5 s while something waits or runs, 15 s while finished rows are listed.
                if (busy || slow == 0 || (s.queue.isNotEmpty() && slow % 6 == 0)) fetchQueue(c)
                if (_state.value.currentRunning) fetchBatch(c)
                slow = (slow + 1) % 6
                delay(RESULTS_POLL_MS)
            }
        }
    }

    private suspend fun refreshStatus(c: GxClient) {
        try {
            val next = c.on(c.infographic, "/api/infographic/status") { status() }
            val wanted = pendingModel ?: _state.value.form.model
            pendingModel = null
            _state.update { it.copy(status = next, statusError = null, form = it.form.copy(model = InfographicText.pickModel(next, wanted))) }
            save(_state.value.form)
        } catch (e: GxError) {
            _state.update { it.copy(status = it.status ?: InfographicStatusDto(), statusError = e, refusal = (e as? GxError.Refused) ?: it.refusal) }
        }
    }

    fun refreshHistory() = viewModelScope.launch { client()?.let { loadHistory(it) } }

    private suspend fun loadHistory(c: GxClient) {
        // History is a convenience; the queue and results still work without it.
        val list = runCatching { c.on(c.infographic, "/api/batch-image/list") { batches() }.data?.batches }.getOrNull() ?: return
        val hide = hidden()
        _state.update { it.copy(history = list.filter { b -> b.kind == "infographic" && b.batchId !in hide }, historyLoaded = true) }
    }

    private suspend fun fetchQueue(c: GxClient) {
        val rows = try {
            c.on(c.infographic, "/api/batch-image/queue") { queueRows() }.data?.queue.orEmpty()
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            return
        }
        val cleared = prefs.getStringSet("clearedQueue", emptySet()).orEmpty()
        val visible = rows.filterNot { it.status in TERMINAL_BATCH_STATUSES && it.batchId in cleared }
        _state.update { it.copy(queue = visible) }
        // Opened while an infographic is already rendering or waiting: show that one.
        if (!followed && _state.value.currentBatchId == null) {
            visible.firstOrNull { it.kind == "infographic" && it.status in POLLABLE_BATCH_STATUSES }?.let { a ->
                followed = true
                _state.update { it.copy(currentBatchId = a.batchId, currentBatch = null) }
            }
        }
    }

    private suspend fun fetchBatch(c: GxClient) {
        val id = _state.value.currentBatchId ?: return
        val b = runCatching { c.on(c.infographic, "/api/batch-image/status/$id") { batch(id) }.data }.getOrNull() ?: return
        if (_state.value.currentBatchId != id) return
        _state.update { it.copy(currentBatch = b) }
        if (!b.running) loadHistory(c)
    }

    // ------------------------------------------------------------------ generate, cancel, open

    fun generate() = viewModelScope.launch {
        val s = _state.value
        if (s.queuing || s.blocked != null) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(queuing = true, notice = null) }
        try {
            val q = c.on(c.infographic, "/api/infographic/batch") { queue(s.form.batchRequest()) }
            followed = true
            _state.update {
                it.copy(
                    currentBatchId = q.batchId, currentBatch = null, refusal = null,
                    notice = InfoNotice("images.infographic.queued", args = mapOf("count" to q.totalImages)),
                )
            }
            fetchQueue(c)
            fetchBatch(c)
        } catch (e: GxError) {
            _state.update {
                it.copy(
                    refusal = e as? GxError.Refused,
                    notice = if (e is GxError.Refused) null else InfoNotice(text = (e as? GxError.Server)?.serverMessage, key = "images.infographic.failed".takeIf { (e as? GxError.Server)?.serverMessage == null }, error = true),
                )
            }
        } finally {
            _state.update { it.copy(queuing = false) }
        }
    }

    fun cancel(batchId: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            c.on(c.infographic, "/api/batch-image/cancel/$batchId") { cancel(batchId) }
        } catch (e: GxError) {
            _state.update { it.copy(refusal = (e as? GxError.Refused) ?: it.refusal, notice = InfoNotice(text = e.message, error = true)) }
        }
        fetchQueue(c)
    }

    /** Clear Completed: finished rows stay hidden on this phone. */
    fun clearCompleted() {
        val done = _state.value.queue.filter { it.status in TERMINAL_BATCH_STATUSES }.map { it.batchId }
        if (done.isEmpty()) return
        prefs.edit { putStringSet("clearedQueue", prefs.getStringSet("clearedQueue", emptySet()).orEmpty() + done) }
        _state.update { s -> s.copy(queue = s.queue.filterNot { it.batchId in done }) }
    }

    fun openBatch(batchId: String) {
        _state.update { it.copy(currentBatchId = batchId, currentBatch = null) }
        viewModelScope.launch { client()?.let { fetchBatch(it) } }
    }

    /** Closing the one that is rendering does not reopen it a poll later. */
    fun closeBatch() {
        followed = true
        _state.update { it.copy(currentBatchId = null, currentBatch = null) }
    }

    /** Clear from list: hidden on this phone, as the page hides it in its browser. */
    fun hideBatch(batchId: String) {
        prefs.edit { putStringSet("hidden", hidden() + batchId) }
        _state.update { s -> s.copy(history = s.history.filterNot { it.batchId == batchId }, currentBatchId = s.currentBatchId.takeUnless { it == batchId }) }
    }

    // ------------------------------------------------------------------ Adjust & Retry, seed

    fun adjustRetry(batchId: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val b = c.on(c.infographic, "/api/batch-image/status/$batchId") { batch(batchId, null) }.data ?: return@launch
            val loaded = _state.value.form.withRetry(b.retryData)
            if (loaded == null) {
                _state.update { it.copy(notice = InfoNotice("images.infographic.retryNoSettings", error = true)) }
                return@launch
            }
            val (form, model) = loaded
            val installed = _state.value.installed.map { it.id }
            val nextModel = when {
                model == null -> form.model
                model in installed -> model
                else -> { pendingModel = model; form.model }
            }
            edit { form.copy(model = nextModel) }
            _state.update { it.copy(notice = InfoNotice("images.infographic.retryLoaded", args = mapOf("name" to (b.displayName ?: batchId)))) }
        } catch (e: GxError) {
            _state.update { it.copy(notice = InfoNotice("images.infographic.retryFailed", args = mapOf("error" to e.message), error = true)) }
        }
    }

    /** The lightbox's Use seed: that seed, one picture. */
    fun useSeed(seed: Long) = edit { it.copy(seedText = seed.toString(), quantity = 1) }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    // ------------------------------------------------------------------ preview

    fun openPreview() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(preview = PreviewState()) }
        val p = try {
            PreviewState(loading = false, data = c.on(c.infographic, "/api/infographic/preview") { preview(_state.value.form.specFields()) })
        } catch (e: GxError) {
            PreviewState(loading = false, error = (e as? GxError.Server)?.serverMessage ?: e.message)
        }
        _state.update { if (it.preview != null) it.copy(preview = p) else it }
    }

    fun closePreview() = _state.update { it.copy(preview = null) }

    /** Hands the composed prompt over to be edited freely. */
    fun editPreviewAsFreeform() {
        val prompt = _state.value.preview?.data?.prompt ?: return
        edit { it.copy(freeform = true, rawPrompt = prompt) }
        closePreview()
    }

    // ------------------------------------------------------------------ models dialog

    fun openModels() {
        _state.update { it.copy(modelsOpen = true, modelsError = null) }
        viewModelScope.launch {
            val c = client() ?: return@launch
            loadModels(c)
            watchDownload(c)
        }
    }

    fun closeModels() {
        _state.update { it.copy(modelsOpen = false) }
        downloadWatch?.cancel()
        viewModelScope.launch { client()?.let { refreshStatus(it) } }
    }

    private suspend fun loadModels(c: GxClient) {
        try {
            val list = c.on(c.infographic, "/api/infographic/models") { models() }.models
            _state.update { it.copy(models = list, modelsError = null) }
        } catch (e: GxError) {
            _state.update { it.copy(models = it.models ?: emptyList(), modelsError = (e as? GxError.Server)?.serverMessage ?: e.message, refusal = (e as? GxError.Refused) ?: it.refusal) }
        }
    }

    /** Follows the image downloader while the dialog is open; a finished run refreshes the list. */
    private fun watchDownload(c: GxClient) {
        downloadWatch?.cancel()
        downloadWatch = viewModelScope.launch {
            var was = false
            while (_state.value.modelsOpen) {
                val d = runCatching { c.on(c.infographic, "/api/batch-image/models/download-status") { downloadStatus() }.data }.getOrNull()
                _state.update { it.copy(download = d) }
                val now = d?.isDownloading == true
                if (was && !now) { loadModels(c); refreshStatus(c) }
                was = now
                delay(if (now) DOWNLOAD_POLL_MS else DOWNLOAD_IDLE_MS)
            }
        }
    }

    /** The dialog's Install: the image downloader fetches the catalog entry. */
    fun install(m: InfographicModelDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val r = c.on(c.infographic, "/api/batch-image/models/download") { install(buildJsonObject { put("model_path", JsonPrimitive(m.id)) }) }
            if ((r.data?.get("already_installed") as? JsonPrimitive)?.content == "true") {
                loadModels(c)
            } else {
                _state.update {
                    it.copy(
                        notice = InfoNotice("models.shared.startedDownloading", args = mapOf("name" to m.shown)),
                        download = ModelDownloadDto(isDownloading = true, currentModel = m.id, status = "starting", totalGb = m.sizeGb ?: 0.0),
                    )
                }
                watchDownload(c)
            }
        } catch (e: GxError) {
            val notice = when {
                e is GxError.Server && e.status == 409 -> InfoNotice("models.shared.anotherDownloadRunning", error = true)
                e is GxError.Server && e.serverMessage != null -> InfoNotice(text = e.serverMessage, error = true)
                e is GxError.Refused -> null
                else -> InfoNotice("models.shared.errorStartingDownload", error = true)
            }
            _state.update { it.copy(notice = notice, refusal = (e as? GxError.Refused) ?: it.refusal) }
        }
    }

    companion object {
        /** InfographicGenerator.jsx RESULTS_POLL_MS and useImageBatchQueue's fast poll. */
        const val RESULTS_POLL_MS = 2_500L
        const val DOWNLOAD_POLL_MS = 1_500L
        const val DOWNLOAD_IDLE_MS = 5_000L
    }
}
