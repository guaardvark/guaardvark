package com.guaardvark.mobile.ui.library

import android.content.Context
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.AwayRetry
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.Lists
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ClientBody
import com.guaardvark.mobile.net.ClientDto
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexStatus
import com.guaardvark.mobile.net.ProjectBody
import com.guaardvark.mobile.net.ProjectDto
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.uploadFile
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.UUID
import javax.inject.Inject

/** The add/edit dialog of ProjectsPage: name, a client (picked, or a new name to create) and a description. */
data class ProjectForm(
    val id: Int? = null,
    val name: String = "",
    val client: String = "",
    val description: String = "",
    val saving: Boolean = false,
)

data class ProjectsUiState(
    val machine: SavedMachine? = null,
    val projects: List<ProjectDto> = emptyList(),
    val clients: List<ClientDto> = emptyList(),
    val search: String = "",
    val form: ProjectForm? = null,
    val confirmDelete: ProjectDto? = null,
    val loading: Boolean = false,
    val error: GxError? = null,
    val message: Msg? = null,
    // ProjectDetailPage
    val project: ProjectDto? = null,
    val documents: List<FileDto> = emptyList(),
    val docsLoading: Boolean = false,
    val confirmDocDelete: FileDto? = null,
    val transfers: List<Transfer> = emptyList(),
    /** Set once the project is deleted; the screen goes back to the list. */
    val deleted: Boolean = false,
    /** Set while the screen shows its saved copy because the machine did not answer. */
    val savedAt: Long? = null,
) {
    /** Name, client and description matched case-insensitively. */
    val shown: List<ProjectDto>
        get() = if (search.isBlank()) projects else projects.filter { p ->
            listOfNotNull(p.name, p.client?.name, p.description).any { it.contains(search.trim(), ignoreCase = true) }
        }
}

/**
 * ProjectsPage and ProjectDetailPage: the list with add, edit and delete, and one
 * project's documents with index and delete as the detail page offers them, plus
 * uploading into the project (POST /api/files/upload with project_id).
 */
@HiltViewModel
class ProjectsViewModel @Inject constructor(
    savedState: SavedStateHandle,
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val saved: SavedLists,
    away: AwayRetry,
) : ViewModel() {
    private val projectId: Int? = savedState.get<String>("id")?.toIntOrNull()
    private val _state = MutableStateFlow(ProjectsUiState())
    val state: StateFlow<ProjectsUiState> = _state.asStateFlow()
    private var pollJob: Job? = null
    private var listJob: Job? = null
    private var docsJob: Job? = null
    val pulls = PullRefresh(viewModelScope)

    init {
        viewModelScope.launch {
            val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return@launch
            _state.update { it.copy(machine = m) }
            showSaved(m.id)
            if (projectId != null) loadDetail() else refresh()
        }
        away.retryWhileAway(viewModelScope, { _state.value.savedAt != null }) {
            if (projectId != null) loadDetail().join() else refresh().join()
        }
    }

    /** The projects, clients and this project's documents as saved last time, before the network answers. */
    private suspend fun showSaved(machineId: String) {
        val projects = saved.load(machineId, Lists.PROJECTS, ProjectDto.serializer())?.items.orEmpty()
        val clients = saved.load(machineId, Lists.CLIENTS, ClientDto.serializer())?.items.orEmpty()
        val docs = projectId?.let { saved.load(machineId, Lists.projectDocs(it), FileDto.serializer())?.items }.orEmpty()
        _state.update {
            it.copy(projects = projects, clients = clients, documents = docs,
                project = projectId?.let { id -> projects.firstOrNull { p -> p.id == id } })
        }
    }

    /** A failure while something saved is on screen: the quiet saved state when the machine is away, the error otherwise. */
    private suspend fun failed(e: GxError, list: String, hasCopy: Boolean, extra: (ProjectsUiState) -> ProjectsUiState) {
        val m = _state.value.machine
        if (e.isAway() && hasCopy && m != null) {
            val at = saved.savedAt(m.id, list)
            _state.update { extra(it).copy(savedAt = at ?: it.savedAt) }
        } else {
            _state.update { extra(it).copy(error = e) }
        }
    }

    private fun client(): GxClient? = _state.value.machine?.let { connections.client(it) }

    /** Pull to refresh: the list, or this project and its documents. */
    fun pull() = pulls.pull { if (projectId != null) loadDetail().join() else refresh().join() }

    /** The list; a newer read replaces one still under way. */
    fun refresh(): Job {
        listJob?.cancel()
        return readList().also { listJob = it }
    }

    private fun readList() = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(loading = true, error = null) }
        try {
            val projects = c.on(c.library, "/api/projects") { projects() }
            saved.save(m.id, Lists.PROJECTS, projects, ProjectDto.serializer())
            val clients = runCatching { c.on(c.library, "/api/clients") { clients() } }.getOrNull()
                ?.also { saved.save(m.id, Lists.CLIENTS, it, ClientDto.serializer()) } ?: _state.value.clients
            _state.update { it.copy(projects = projects, clients = clients, loading = false, savedAt = null) }
        } catch (e: GxError) {
            failed(e, Lists.PROJECTS, _state.value.projects.isNotEmpty()) { it.copy(loading = false) }
        }
    }

    fun setSearch(q: String) = _state.update { it.copy(search = q) }
    fun dismiss() = _state.update { it.copy(message = null, error = null) }

    fun edit(p: ProjectDto?) {
        _state.update {
            it.copy(form = if (p == null) ProjectForm() else ProjectForm(p.id, p.name, p.client?.name
                ?: it.clients.firstOrNull { c -> c.id == p.clientId }?.name.orEmpty(), p.description.orEmpty()))
        }
        if (_state.value.clients.isEmpty()) viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching { c.on(c.library, "/api/clients") { clients() } }.getOrNull()?.let { l -> _state.update { it.copy(clients = l) } }
        }
    }

    fun updateForm(f: ProjectForm) = _state.update { it.copy(form = f) }
    fun closeForm() = _state.update { it.copy(form = null) }

    /**
     * ProjectsPage.jsx:handleSave: name and client are required; a client typed that
     * matches none (case-insensitively) is created first with POST /api/clients/.
     */
    fun save() = viewModelScope.launch {
        val f = _state.value.form ?: return@launch
        if (f.name.isBlank()) { _state.update { it.copy(message = Msg.of("projects.list.nameRequired", error = true)) }; return@launch }
        if (f.client.isBlank()) { _state.update { it.copy(message = Msg.of("projects.list.clientRequired", error = true)) }; return@launch }
        val c = client() ?: return@launch
        _state.update { it.copy(form = f.copy(saving = true)) }
        try {
            val clientId = _state.value.clients.firstOrNull { it.name.equals(f.client.trim(), ignoreCase = true) }?.id
                ?: c.on(c.library, "/api/clients/") { createClient(ClientBody(f.client.trim())) }.id
            val body = ProjectBody(f.name.trim(), f.description.trim(), clientId)
            if (f.id != null) c.on(c.library, "/api/projects/${f.id}") { updateProject(f.id, body) }
            else c.on(c.library, "/api/projects/") { createProject(body) }
            _state.update { it.copy(form = null, message = Msg.of(if (f.id != null) "projects.list.updated" else "projects.list.created")) }
            if (projectId != null) loadDetail() else refresh()
        } catch (e: GxError) {
            _state.update { it.copy(form = f.copy(saving = false), message = if (e is GxError.Refused) null else Msg.of("projects.list.saveFailed", "error" to (e.message ?: ""), error = true),
                error = e as? GxError.Refused) }
        }
    }

    fun askDelete(p: ProjectDto?) = _state.update { it.copy(confirmDelete = p) }

    /** DELETE /api/projects/<id> after the web UI's confirmation (projects.list.deleteConfirm). */
    fun confirmDelete() = viewModelScope.launch {
        val p = _state.value.confirmDelete ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDelete = null) }
        try {
            c.on(c.library, "/api/projects/${p.id}") { deleteProject(p.id) }
            _state.update { it.copy(projects = it.projects.filterNot { x -> x.id == p.id }, message = Msg.of("projects.list.deleted"), deleted = projectId == p.id) }
        } catch (e: GxError) {
            _state.update { it.copy(message = if (e is GxError.Refused) null else Msg.of("projects.list.deleteFailed", "error" to (e.message ?: ""), error = true),
                error = e as? GxError.Refused) }
        }
    }

    /** Deletes the projects picked in the list, one after another; the first refusal stops it and shows. */
    fun deleteMany(picked: List<ProjectDto>) = viewModelScope.launch {
        val c = client() ?: return@launch
        for (p in picked) {
            try {
                c.on(c.library, "/api/projects/${p.id}") { deleteProject(p.id) }
                _state.update { it.copy(projects = it.projects.filterNot { x -> x.id == p.id }, message = Msg.of("projects.list.deleted")) }
            } catch (e: GxError) {
                _state.update { it.copy(message = if (e is GxError.Refused) null else Msg.of("projects.list.deleteFailed", "error" to (e.message ?: ""), error = true),
                    error = e as? GxError.Refused) }
                break
            }
        }
    }

    // ProjectDetailPage

    fun loadDetail() = viewModelScope.launch {
        val id = projectId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(loading = true, docsLoading = true, error = null) }
        try {
            val p = c.on(c.library, "/api/projects/$id") { project(id) }
            _state.update { it.copy(project = p, loading = false, savedAt = null) }
            if (_state.value.clients.isEmpty()) runCatching { c.on(c.library, "/api/clients") { clients() } }.getOrNull()?.let { l -> _state.update { it.copy(clients = l) } }
        } catch (e: GxError) {
            failed(e, Lists.PROJECTS, _state.value.project != null) { it.copy(loading = false) }
            if (e.isAway()) {
                _state.update { it.copy(docsLoading = false) }
                return@launch
            }
        }
        loadDocs().join()
    }

    /**
     * GET /api/docs/?project_id=<id>&page=1&per_page=100, as fetchDocuments asks. A newer read
     * replaces one still under way (the indexing follow-up and a pull do not both ask).
     */
    fun loadDocs(): Job {
        docsJob?.cancel()
        return readDocs().also { docsJob = it }
    }

    private fun readDocs() = viewModelScope.launch {
        val id = projectId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(docsLoading = true) }
        try {
            val docs = c.on(c.library, "/api/docs/") { docs(projectId = id, page = 1, perPage = 100) }.documents
            _state.value.machine?.let { m -> saved.save(m.id, Lists.projectDocs(id), docs, FileDto.serializer()) }
            _state.update { it.copy(documents = docs, docsLoading = false) }
        } catch (e: GxError) {
            failed(e, Lists.projectDocs(id), _state.value.documents.isNotEmpty()) { it.copy(docsLoading = false) }
        }
    }

    /** handleTriggerDocIndex: POST /api/index/<id>, its message or projects.detail.indexTriggered, then the list again. */
    fun indexDoc(d: FileDto) = viewModelScope.launch {
        val id = d.intId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(message = Msg.of("projects.detail.indexRequesting", "id" to id)) }
        try {
            val r = c.on(c.library, "/api/index/$id") { index(id) }
            _state.update { it.copy(message = r.message?.let { m -> Msg.raw(m) } ?: Msg.of("projects.detail.indexTriggered", "id" to id)) }
            followDocs()
        } catch (e: GxError) {
            _state.update { it.copy(message = if (e is GxError.Refused) null else Msg.of("projects.detail.indexError", "error" to (e.message ?: ""), error = true),
                error = e as? GxError.Refused) }
        }
    }

    /** The detail page re-reads once after 3 s; here every 3 s while a document is still indexing, at most 40 times. */
    private fun followDocs() {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            repeat(DocumentsViewModel.POLL_MAX_TICKS) {
                delay(DocumentsViewModel.POLL_INTERVAL_MS)
                loadDocs().join()
                if (_state.value.documents.none { it.indexStatus in IndexStatus.IN_PROGRESS }) return@launch
            }
        }
    }

    fun askDocDelete(d: FileDto?) = _state.update { it.copy(confirmDocDelete = d) }

    /** Deletes the documents picked in the project, one after another; the first refusal stops it and shows. */
    fun deleteDocs(picked: List<FileDto>) = viewModelScope.launch {
        val c = client() ?: return@launch
        for (d in picked) {
            val id = d.intId ?: continue
            try {
                c.on(c.library, "/api/docs/$id") { deleteDoc(id) }
                _state.update { it.copy(documents = it.documents.filterNot { x -> x.intId == id }, message = Msg.of("projects.detail.docDeleted", "id" to id)) }
            } catch (e: GxError) {
                _state.update { it.copy(message = if (e is GxError.Refused) null else Msg.of("projects.detail.docDeleteError", "error" to (e.message ?: ""), error = true),
                    error = e as? GxError.Refused) }
                break
            }
        }
        loadDocs()
    }

    /** handleDeleteDoc: DELETE /api/docs/<id> after projects.detail.docDeleteConfirm. */
    fun confirmDocDelete() = viewModelScope.launch {
        val d = _state.value.confirmDocDelete ?: return@launch
        val id = d.intId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDocDelete = null, message = Msg.of("projects.detail.docDeleting", "id" to id)) }
        try {
            val r = c.on(c.library, "/api/docs/$id") { deleteDoc(id) }
            val text = (r["message"] as? kotlinx.serialization.json.JsonPrimitive)?.content
            _state.update { it.copy(documents = it.documents.filterNot { x -> x.intId == id },
                message = text?.let { m -> Msg.raw(m) } ?: Msg.of("projects.detail.docDeleted", "id" to id)) }
            loadDocs()
        } catch (e: GxError) {
            _state.update { it.copy(message = if (e is GxError.Refused) null else Msg.of("projects.detail.docDeleteError", "error" to (e.message ?: ""), error = true),
                error = e as? GxError.Refused) }
        }
    }

    /** Uploads picked files into this project (files_api.py:upload_file with project_id; indexed on arrival). */
    fun upload(files: List<LocalFile>) = viewModelScope.launch {
        val id = projectId ?: return@launch
        val c = client() ?: return@launch
        for (f in files) {
            val tid = UUID.randomUUID().toString()
            _state.update { it.copy(transfers = it.transfers + Transfer(tid, f.name, total = f.size, upload = true)) }
            val err = try {
                c.uploadFile(f.name, f.mime, f.size, UploadTarget(projectId = id), { d, t ->
                    _state.update { s -> s.copy(transfers = s.transfers.map { if (it.id == tid) it.copy(done = d, total = t ?: it.total) else it }) }
                }) { context.contentResolver.openInputStream(f.uri) ?: throw java.io.FileNotFoundException(f.name) }
                null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                GxError.from(e)
            }
            _state.update { s -> s.copy(transfers = if (err == null) s.transfers.filterNot { it.id == tid } else s.transfers.map { if (it.id == tid) it.copy(finished = true, failed = err) else it }) }
        }
        loadDocs().join()
        followDocs()
    }

    fun dismissTransfer(id: String) = _state.update { s -> s.copy(transfers = s.transfers.filterNot { it.id == id }) }
}
