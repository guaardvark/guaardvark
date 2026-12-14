package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.BatchForm
import com.guaardvark.mobile.net.FileGen
import com.guaardvark.mobile.net.FileGenClientDto
import com.guaardvark.mobile.net.FileGenProjectDto
import com.guaardvark.mobile.net.FileGenWebsiteDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.RuleDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import javax.inject.Inject

data class CsvStart(val message: String?, val details: String, val jobId: String?, val taskId: String?)

data class SingleForm(val filename: String = "", val instructions: String = "", val ruleId: Int? = null)

data class FileGenUiState(
    val machine: SavedMachine? = null,
    val loading: Boolean = true,
    val rules: List<RuleDto> = emptyList(),
    val projects: List<FileGenProjectDto> = emptyList(),
    val clients: List<FileGenClientDto> = emptyList(),
    val models: List<String> = emptyList(),
    val websites: List<FileGenWebsiteDto> = emptyList(),
    val currentModel: String? = null,
    /** A refusal of a read, for the key notice. */
    val refused: GxError.Refused? = null,
    val batch: BatchForm = BatchForm(),
    val batchBusy: Boolean = false,
    val batchFeedback: Msg? = null,
    /** A CSV job the machine started: shown as the page's csvStarted line. */
    val csvStarted: CsvStart? = null,
    /** A list that failed to load: loadErrors.<step> and the error. */
    val prereqFailed: Pair<String, String>? = null,
    val single: SingleForm = SingleForm(),
    val singleBusy: Boolean = false,
    val singleFeedback: Msg? = null,
) {
    val batchRules: List<RuleDto> get() = rules.filter { it.isActive && it.type in FileGen.BATCH_TYPES }
    val codeRules: List<RuleDto> get() = rules.filter { FileGen.isCodeRule(it) }
    val website: FileGenWebsiteDto? get() = websites.firstOrNull { it.id == batch.websiteId }
}

/**
 * FileGenerationPage.jsx on the phone: the batch card (CSV for Enfold or XML for the Llamanator
 * import, filename, prompt rule, project, client website, competitor, page count, enhanced
 * context, client, model, items, the content insert; Save as Task, Duplicate, Clear Form and
 * Start) and the single-file card (filename, code rule, instructions, generate). The page has no
 * live feed; a started CSV job is followed on the Jobs screen, as the page says.
 */
@HiltViewModel
class FileGenViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(FileGenUiState())
    val state: StateFlow<FileGenUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { FileGenUiState(machine = m) }
        return c
    }

    /** fetchRequiredData: rules, projects, clients, models and websites, in that order; the first failure is said. */
    private suspend fun load() {
        val c = client() ?: return
        _state.update { it.copy(loading = true, prereqFailed = null) }
        var step = "rules"
        try {
            val rules = c.on(c.fileGen, "/api/rules") { rules(mapOf("is_active" to "true")) }
            _state.update { it.copy(rules = rules) }
            step = "projects"
            val projects = c.on(c.fileGen, "/api/projects") { projects() }
            _state.update { it.copy(projects = projects) }
            step = "clients"
            val clients = c.on(c.fileGen, "/api/clients") { clients() }
            _state.update { it.copy(clients = clients) }
            step = "models"
            val models = c.on(c.chat, "/api/model/list") { models() }.data?.models.orEmpty().map { it.name }
            _state.update { it.copy(models = models) }
            step = "websites"
            val websites = c.on(c.fileGen, "/api/websites") { websites() }
            _state.update { it.copy(websites = websites, loading = false, refused = null) }
        } catch (e: GxError) {
            _state.update {
                it.copy(loading = false, refused = e as? GxError.Refused, prereqFailed = step to e.message.orEmpty())
            }
        }
        runCatching { c.on(c.fileGen, "/api/model/") { currentModel() }.data?.model }.getOrNull()?.let { m -> _state.update { it.copy(currentModel = m) } }
    }

    fun start() = viewModelScope.launch { load() }
    fun refresh() = pulls.pull { load() }

    fun dismissBatch() = _state.update { it.copy(batchFeedback = null, csvStarted = null, prereqFailed = null) }
    fun dismissSingle() = _state.update { it.copy(singleFeedback = null) }

    fun edit(change: (BatchForm) -> BatchForm) = _state.update { it.copy(batch = change(it.batch)) }

    fun editSingle(change: (SingleForm) -> SingleForm) = _state.update { it.copy(single = change(it.single)) }

    /**
     * handleWebsiteSelection: the site's address, its client (the full record from the clients list,
     * so its notes and competitors come along), the client's first competitor when that switch is on,
     * and a filename from the domain. Clearing the site clears what it filled.
     */
    fun pickWebsite(id: Int?) = _state.update { s ->
        val w = s.websites.firstOrNull { it.id == id }
        val b = s.batch
        if (w == null) {
            s.copy(batch = b.copy(websiteId = null, clientWebsite = "", client = null, filename = "", targetWebsite = if (b.useClientCompetitors) "" else b.targetWebsite))
        } else {
            val client = w.client?.let { ref -> s.clients.firstOrNull { it.id == ref.id } ?: FileGenClientDto(ref.id, ref.name.orEmpty()) } ?: b.client
            val target = if (b.useClientCompetitors && client?.competitorUrls?.isNotEmpty() == true) client.competitorUrls.first() else b.targetWebsite
            s.copy(batch = b.copy(websiteId = w.id, clientWebsite = w.url, client = client, targetWebsite = target, filename = BatchForm.filenameFor(w.url, b.format)))
        }
    }

    /** handleClientSelection */
    fun pickClient(id: Int?) = _state.update { s ->
        val c = s.clients.firstOrNull { it.id == id }
        val b = s.batch
        val target = when {
            !b.useClientCompetitors -> b.targetWebsite
            c?.competitorUrls?.isNotEmpty() == true -> c.competitorUrls.first()
            else -> ""
        }
        s.copy(batch = b.copy(client = c, targetWebsite = target))
    }

    /** handleCompetitorToggle: turning it on fills the client's first competitor; off keeps the field as it is. */
    fun setUseCompetitors(on: Boolean) = edit { b ->
        val first = b.client?.competitorUrls?.firstOrNull()
        b.copy(useClientCompetitors = on, targetWebsite = if (on && first != null) first else b.targetWebsite)
    }

    fun duplicate() {
        val stamp = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH-mm-ss"))
        _state.update { it.copy(batch = it.batch.copy(filename = BatchForm.copyName(it.batch.filename, stamp)), batchFeedback = Msg.of("fileGeneration.page.duplicated")) }
    }

    /** handleClearForm: the batch fields and the code rule; the format, switches and single file stay. */
    fun clear() = _state.update {
        it.copy(
            batch = BatchForm(format = it.batch.format, useClientCompetitors = it.batch.useClientCompetitors, enhanced = it.batch.enhanced),
            single = it.single.copy(ruleId = null),
            batchFeedback = Msg.of("fileGeneration.page.cleared"),
        )
    }

    fun saveAsTask() = viewModelScope.launch {
        val s = _state.value
        val b = s.batch
        val rule = s.rules.firstOrNull { it.id == b.ruleId }
        if (b.filename.isBlank() || rule == null) {
            _state.update { it.copy(batchFeedback = Msg.of("fileGeneration.page.taskRequired")) }
            return@launch
        }
        val c = client() ?: return@launch
        try {
            c.on(c.fileGen, "/api/tasks") { createTask(b.taskBody(rule.name.orEmpty(), s.website)) }
            _state.update { it.copy(batchFeedback = Msg.of("fileGeneration.page.taskSaved")) }
        } catch (e: GxError) {
            _state.update { it.copy(batchFeedback = Msg.of("fileGeneration.page.taskSaveFailed", "error" to e.message.orEmpty(), error = true), refused = (e as? GxError.Refused) ?: it.refused) }
        }
    }

    /** handleGenerateBatchCsv, and the XML path when XML is chosen. */
    fun startBatch() = viewModelScope.launch {
        val b = _state.value.batch
        if (b.filename.isBlank() || b.ruleId == null) {
            _state.update { it.copy(batchFeedback = Msg.of("fileGeneration.page.batchRequired", error = true)) }
            return@launch
        }
        if (b.items.isBlank() && b.pageCount <= 0) {
            _state.update { it.copy(batchFeedback = Msg.of("fileGeneration.page.batchItemsOrCount", error = true)) }
            return@launch
        }
        val c = client() ?: return@launch
        _state.update { it.copy(batchBusy = true, batchFeedback = null, csvStarted = null) }
        val xml = b.format == "xml"
        try {
            if (xml) {
                val r = c.on(c.fileGen, "/api/bulk-generate/xml") { xml(b.xmlBody()) }
                val err = FileGen.str(r, "error")
                _state.update {
                    it.copy(
                        batchFeedback = if (err != null) Msg.of("fileGeneration.page.xmlError", "error" to (FileGen.str(r, "details") ?: err), error = true)
                        else FileGen.str(r, "message")?.let { m -> Msg.raw(m) } ?: Msg.of("fileGeneration.page.xmlDone"),
                    )
                }
            } else {
                val r = c.on(c.fileGen, "/api/bulk-generate/csv") { csv(b.csvBody()) }
                val err = FileGen.str(r, "error")
                _state.update {
                    if (err != null) it.copy(batchFeedback = Msg.of("fileGeneration.page.csvError", "error" to (FileGen.str(r, "details") ?: err), error = true))
                    else it.copy(csvStarted = CsvStart(FileGen.str(r, "message"), FileGen.str(r, "details").orEmpty(), FileGen.str(r, "job_id"), FileGen.str(r, "task_id")))
                }
            }
        } catch (e: GxError) {
            _state.update {
                it.copy(
                    batchFeedback = Msg.of(if (xml) "fileGeneration.page.xmlError" else "fileGeneration.page.csvError", "error" to e.message.orEmpty(), error = true),
                    refused = (e as? GxError.Refused) ?: it.refused,
                )
            }
        } finally {
            _state.update { it.copy(batchBusy = false) }
        }
    }

    fun generateSingle() = viewModelScope.launch {
        val f = _state.value.single
        if (f.filename.isBlank() || f.instructions.isBlank()) {
            _state.update { it.copy(singleFeedback = Msg.of("fileGeneration.page.singleRequired")) }
            return@launch
        }
        val c = client() ?: return@launch
        _state.update { it.copy(singleBusy = true, singleFeedback = Msg.of("fileGeneration.page.singleGenerating")) }
        try {
            val r = c.on(c.fileGen, "/api/generate/direct_generate_and_save") { single(FileGen.singleBody(f.filename, f.instructions, f.ruleId)) }
            val err = FileGen.str(r, "error")
            if (err != null) {
                _state.update { it.copy(singleFeedback = Msg.of("fileGeneration.page.singleError", "error" to (FileGen.str(r, "details") ?: err), error = true)) }
            } else {
                _state.update {
                    it.copy(
                        single = SingleForm(),
                        singleFeedback = FileGen.str(r, "message")?.let { m -> Msg.raw(m) } ?: Msg.of("fileGeneration.page.singleDone"),
                    )
                }
            }
        } catch (e: GxError) {
            _state.update { it.copy(singleFeedback = Msg.of("fileGeneration.page.singleError", "error" to e.message.orEmpty(), error = true), refused = (e as? GxError.Refused) ?: it.refused) }
        } finally {
            _state.update { it.copy(singleBusy = false) }
        }
    }
}
