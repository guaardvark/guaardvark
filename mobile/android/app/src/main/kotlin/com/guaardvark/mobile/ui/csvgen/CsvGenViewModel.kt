package com.guaardvark.mobile.ui.csvgen

import android.content.Context
import android.content.Intent
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.OutputDto
import com.guaardvark.mobile.net.Outputs
import com.guaardvark.mobile.net.RowRecordDto
import com.guaardvark.mobile.ui.library.AppMsg
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/** What an output's sheet is doing; one at a time, as OutputModal disables its buttons while one runs. */
enum class OutputAction { CSV, XML, SHARE_CSV, DELETE }

data class CsvGenUiState(
    val machine: SavedMachine? = null,
    val outputs: List<OutputDto> = emptyList(),
    val loading: Boolean = true,
    /** Loading the list failed (ContentLibraryPage's error alert), or a key refusal from any call. */
    val error: GxError? = null,
    /** The page's snackbar: a web UI key with arguments, or the machine's words. */
    val notice: Msg? = null,
    /** The output whose sheet is open (OutputModal). */
    val open: OutputDto? = null,
    val rows: List<RowRecordDto>? = null,
    val rowsLoading: Boolean = false,
    val rowsError: GxError? = null,
    val action: OutputAction? = null,
    /** Outputs whose retry is running; the machine answers when the retry has finished. */
    val retrying: Set<String> = emptySet(),
    val confirmDelete: OutputDto? = null,
    val confirmClearAll: Boolean = false,
    val clearing: Boolean = false,
)

sealed interface CsvGenEffect {
    data class Launch(val intent: Intent) : CsvGenEffect
}

/**
 * ContentLibraryPage.jsx on the phone: the bulk CSV outputs (GET /api/outputs/), one output's
 * summary and rows (OutputModal: GET /api/outputs/<file>), the merged CSV and the XML saved to the
 * phone or shared, retry of the failed rows (POST /api/bulk-generate/retry, as the card's and the
 * sheet's quick retry send it), delete and Clear All. The page has no live feed; the list is read
 * when the screen shows and on refresh.
 */
@HiltViewModel
class CsvGenViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
    @param:ApplicationContext private val context: Context,
) : ViewModel() {
    private val _state = MutableStateFlow(CsvGenUiState())
    val state: StateFlow<CsvGenUiState> = _state.asStateFlow()
    private val _effects = MutableStateFlow<CsvGenEffect?>(null)
    val effects: StateFlow<CsvGenEffect?> = _effects.asStateFlow()

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?: return null.also { _state.update { it.copy(loading = false) } }
        if (_state.value.machine?.id != m.id) _state.update { CsvGenUiState(machine = m) }
        return connections.client(m)
    }

    fun consumeEffect() { _effects.value = null }

    fun dismissNotice() = _state.update { it.copy(notice = null) }

    fun refresh() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(loading = true) }
        try {
            val r = c.on(c.outputs, "/api/outputs/") { list() }
            _state.update { s ->
                s.copy(
                    loading = false,
                    outputs = r.outputs,
                    error = r.error?.let { GxError.Server(500, it, null, null) },
                    // The open sheet follows the list's newer counts, and closes if its file is gone.
                    open = s.open?.let { o -> r.outputs.firstOrNull { it.filename == o.filename } },
                )
            }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    fun open(o: OutputDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(open = o, rows = null, rowsLoading = true, rowsError = null) }
        try {
            val d = c.on(c.outputs, "/api/outputs/${o.filename}") { details(o.filename) }
            if (_state.value.open?.filename == o.filename) _state.update { it.copy(rows = d.data?.rowRecords.orEmpty(), rowsLoading = false) }
        } catch (e: GxError) {
            if (_state.value.open?.filename == o.filename) _state.update { it.copy(rowsLoading = false, rowsError = e) }
        }
    }

    fun close() = _state.update { it.copy(open = null, rows = null, rowsError = null, action = null) }

    fun askDelete(o: OutputDto) = _state.update { it.copy(confirmDelete = o) }
    fun cancelDelete() = _state.update { it.copy(confirmDelete = null) }

    fun confirmDelete() = viewModelScope.launch {
        val o = _state.value.confirmDelete ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDelete = null, action = if (it.open?.filename == o.filename) OutputAction.DELETE else it.action) }
        try {
            c.on(c.outputs, "/api/outputs/${o.filename}") { delete(o.filename) }
            _state.update { s ->
                s.copy(
                    outputs = s.outputs.filterNot { it.filename == o.filename },
                    open = s.open?.takeUnless { it.filename == o.filename },
                    action = null,
                    notice = Msg.of("library.feedback.deleted", "jobId" to o.jobId),
                )
            }
        } catch (e: GxError) {
            _state.update { it.copy(action = null, error = e as? GxError.Refused ?: it.error, notice = Msg.of("library.feedback.deleteFailed", "message" to e, error = true)) }
        }
    }

    fun askClearAll() {
        if (_state.value.outputs.isEmpty()) _state.update { it.copy(notice = Msg.of("library.feedback.nothingToClear")) }
        else _state.update { it.copy(confirmClearAll = true) }
    }

    fun cancelClearAll() = _state.update { it.copy(confirmClearAll = false) }

    /** handleClearAllOutputs: every output deleted, then the list read again. */
    fun confirmClearAll() = viewModelScope.launch {
        val c = client() ?: return@launch
        val all = _state.value.outputs
        _state.update { it.copy(confirmClearAll = false, clearing = true, notice = Msg.of("library.feedback.clearing")) }
        try {
            for (o in all) c.on(c.outputs, "/api/outputs/${o.filename}") { delete(o.filename) }
            _state.update { it.copy(notice = Msg.of("library.feedback.cleared", "count" to all.size)) }
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused ?: it.error, notice = Msg.of("library.feedback.clearFailed", "message" to e, error = true)) }
        } finally {
            _state.update { it.copy(clearing = false) }
            refresh()
        }
    }

    /** The card's and the sheet's retry: every inactive row with the original model (handleRetryOutput). */
    fun retry(o: OutputDto) = viewModelScope.launch {
        if (o.filename in _state.value.retrying) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(retrying = it.retrying + o.filename, notice = Msg.of("library.feedback.retryStarting", "count" to o.inactiveRows)) }
        try {
            val r = c.on(c.outputs, "/api/bulk-generate/retry") { retry(Outputs.quickRetry(o)) }
            _state.update { it.copy(notice = Msg.of("library.feedback.retryStarted", "jobId" to (r.retryJobId ?: ""))) }
        } catch (e: GxError) {
            // OutputModal's wording when the machine finds nothing to retry.
            val nothing = (e as? GxError.Server)?.serverMessage?.contains("No failed topics found") == true
            _state.update {
                it.copy(
                    error = e as? GxError.Refused ?: it.error,
                    notice = if (nothing) Msg.of("dialogs.output.noFailedTopics", error = true)
                    else Msg.of("library.feedback.retryFailed", "message" to e, error = true),
                )
            }
        } finally {
            _state.update { it.copy(retrying = it.retrying - o.filename) }
            refresh()
        }
    }

    /** OutputModal's CSV button (merged with retry results) or XML button, saved to Download/Guaardvark. */
    fun save(o: OutputDto, xml: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        val name = if (xml) Outputs.xmlName(o.filename) else Outputs.csvName(o.filename)
        _state.update { it.copy(action = if (xml) OutputAction.XML else OutputAction.CSV) }
        try {
            saveToPhone(context, c, if (xml) Outputs.xmlPath(o.filename) else Outputs.csvPath(o.filename), name, "document", null)
            _state.update { it.copy(notice = Msg(AppMsg.SAVED, mapOf("name" to name, "folder" to SaveFolder.DOWNLOADS.shown))) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val err = e as? GxError ?: GxError.from(e)
            val key = if (xml) "dialogs.output.downloadXmlFailed" else "dialogs.output.downloadCsvFailed"
            _state.update { it.copy(error = err as? GxError.Refused ?: it.error, notice = Msg.of(key, "error" to err, error = true)) }
        } finally {
            _state.update { it.copy(action = null) }
        }
    }

    /** The merged CSV handed to another app through Android's share sheet. */
    fun shareCsv(o: OutputDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val name = Outputs.csvName(o.filename)
        _state.update { it.copy(action = OutputAction.SHARE_CSV) }
        try {
            val uri = HandOff.fetch(context, c, Outputs.csvPath(o.filename), name, null)
            _effects.value = CsvGenEffect.Launch(HandOff.shareIntent(uri, name))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val err = e as? GxError ?: GxError.from(e)
            _state.update { it.copy(error = err as? GxError.Refused ?: it.error, notice = Msg.of("dialogs.output.downloadCsvFailed", "error" to err, error = true)) }
        } finally {
            _state.update { it.copy(action = null) }
        }
    }
}
