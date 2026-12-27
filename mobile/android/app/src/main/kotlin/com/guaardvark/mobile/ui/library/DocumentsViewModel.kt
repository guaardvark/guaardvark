package com.guaardvark.mobile.ui.library

import android.content.Context
import android.content.Intent
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.AwayRetry
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.Lists
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.net.BrowseDto
import com.guaardvark.mobile.net.BulkDeleteBody
import com.guaardvark.mobile.net.BulkDeleteItem
import com.guaardvark.mobile.net.CrumbDto
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.FolderDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexBulkBody
import com.guaardvark.mobile.net.IndexStatus
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.kindOf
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

/** A selectable item, keyed as FileDesktop keys them ("folder-3", "file-11"). */
fun folderKey(f: FolderDto) = "folder-${f.intId}"
fun fileKey(f: FileDto) = "file-${f.intId}"

data class DocumentsUiState(
    val machine: SavedMachine? = null,
    val path: String = "/",
    val crumbs: List<CrumbDto> = listOf(CrumbDto("Root", "/")),
    val folders: List<FolderDto> = emptyList(),
    val files: List<FileDto> = emptyList(),
    /** Search runs over every file below the root (browse recursive + q), as the web UI's All items search. */
    val search: String = "",
    val results: List<FileDto>? = null,
    val selected: Set<String> = emptySet(),
    val detail: FileDto? = null,
    /** Keys waiting for the delete confirmation (documents.delete.confirm*). */
    val confirmDelete: List<String>? = null,
    val transfers: List<Transfer> = emptyList(),
    val loading: Boolean = false,
    val error: GxError? = null,
    val message: Msg? = null,
    /** Set while the folder on screen is the saved copy because the machine did not answer. */
    val savedAt: Long? = null,
) {
    val shownFiles: List<FileDto> get() = results ?: files
    val shownFolders: List<FolderDto> get() = if (results != null) emptyList() else folders
}

/** One-off things the screen does for the view model: start another app. */
sealed interface DocumentsEffect {
    data class Launch(val intent: Intent) : DocumentsEffect
}

/**
 * The Files page (components/documents/FileDesktop.jsx) for a phone: one folder
 * at a time with breadcrumbs, search, open, import, index and delete with the
 * web UI's confirmation, and the web UI's indexing follow-up.
 */
@HiltViewModel
class DocumentsViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val saved: SavedLists,
    away: AwayRetry,
) : ViewModel() {
    private val _state = MutableStateFlow(DocumentsUiState())
    val state: StateFlow<DocumentsUiState> = _state.asStateFlow()
    private val _effects = MutableStateFlow<DocumentsEffect?>(null)
    val effects: StateFlow<DocumentsEffect?> = _effects.asStateFlow()
    private var searchJob: Job? = null
    private var pollJob: Job? = null
    private var loadJob: Job? = null
    /** The folder last asked for: a pull or a retry reads it again, even when its first read failed. */
    private var target = "/"
    val pulls = PullRefresh(viewModelScope)

    init {
        viewModelScope.launch {
            val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return@launch
            _state.update { it.copy(machine = m) }
            load("/")
        }
        away.retryWhileAway(viewModelScope, { _state.value.savedAt != null }) { load().join() }
    }

    /** A re-read of the same folder keeps what is picked, less anything no longer there. */
    private fun show(path: String, b: BrowseDto, savedAt: Long?) = _state.update {
        val present = b.folders.map(::folderKey).toSet() + b.documents.map(::fileKey) + it.results.orEmpty().map(::fileKey)
        it.copy(path = path, crumbs = b.breadcrumbs.ifEmpty { listOf(CrumbDto("Root", "/")) }, folders = b.folders,
            files = b.documents, selected = if (it.path == path) it.selected.filterTo(mutableSetOf()) { k -> k in present } else emptySet(), savedAt = savedAt)
    }

    private fun client(): GxClient? = _state.value.machine?.let { connections.client(it) }

    fun consumeEffect() { _effects.value = null }

    /**
     * Reads [path] (files_api.py:browse_folder, fields=media). A newer read replaces one still
     * under way, so a slow answer for the folder left behind cannot land over the one opened.
     */
    fun load(path: String = target): Job {
        loadJob?.cancel()
        target = path
        return read(path).also { loadJob = it }
    }

    /** Pull to refresh: the folder on screen (or being opened) again, and the search shown, if any. */
    fun pull() = pulls.pull {
        val q = _state.value.search
        load().join()
        if (q.isNotBlank() && _state.value.results != null) {
            searchJob?.cancel()
            search(q)
        }
    }

    private fun read(path: String) = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val c = client() ?: return@launch
        // The folder as saved last time, at once; the machine's answer replaces it.
        val copy = saved.load(m.id, Lists.folder(path), BrowseDto.serializer())
        copy?.items?.firstOrNull()?.let { b -> show(path, b, _state.value.savedAt.takeIf { _state.value.path == path }) }
        _state.update { it.copy(loading = true, error = null) }
        try {
            val b = c.on(c.library, "/api/files/browse") { browse(path) }.data ?: return@launch
            saved.save(m.id, Lists.folder(path), listOf(b), BrowseDto.serializer())
            show(path, b, savedAt = null)
            _state.update { it.copy(loading = false) }
        } catch (e: GxError) {
            val b = copy?.items?.firstOrNull()
            if (e.isAway() && b != null) {
                show(path, b, copy.savedAt)
                _state.update { it.copy(loading = false) }
            } else {
                _state.update { it.copy(loading = false, error = e) }
            }
        }
    }

    fun open(folder: FolderDto) {
        if (folder.liveRepo) return
        _state.update { it.copy(search = "", results = null) }
        load(folder.path)
    }

    fun setSearch(q: String) {
        _state.update { it.copy(search = q) }
        searchJob?.cancel()
        if (q.isBlank()) {
            _state.update { it.copy(results = null) }
            return
        }
        searchJob = viewModelScope.launch {
            delay(300)
            search(q)
        }
    }

    private suspend fun search(q: String) {
        val c = client() ?: return
        try {
            val b = c.on(c.library, "/api/files/browse") { browse("/", recursive = "1", query = q.trim()) }.data
            _state.update { it.copy(results = b?.documents.orEmpty()) }
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    fun toggle(key: String) = _state.update { it.copy(selected = if (key in it.selected) it.selected - key else it.selected + key) }
    fun clearSelection() = _state.update { it.copy(selected = emptySet()) }
    fun dismiss() = _state.update { it.copy(message = null, error = null) }

    /** Shows a file's details, completed from /api/files/document/<id> (error_message, project). */
    fun showDetail(file: FileDto?) {
        _state.update { it.copy(detail = file) }
        val id = file?.intId ?: return
        viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching { c.on(c.library, "/api/files/document/$id") { document(id) }.data }.getOrNull()?.let { full ->
                _state.update { s -> if (s.detail?.intId == id) s.copy(detail = full.copy(media = file.media, title = file.title, prompt = file.prompt)) else s }
            }
        }
    }

    fun askDelete(keys: List<String>) {
        val writable = keys.filter { k -> k.substringAfter('-').toIntOrNull() != null }
        if (writable.isEmpty()) {
            _state.update { it.copy(message = Msg.of("documents.delete.liveRepoReadOnly")) }
            return
        }
        _state.update { it.copy(confirmDelete = writable) }
    }

    fun cancelDelete() = _state.update { it.copy(confirmDelete = null) }

    /**
     * FileDesktop.jsx:handleDeleteConfirm: POST /api/files/bulk-delete. The web UI
     * falls back to one DELETE per item when the bulk route fails; here only when the
     * route is missing (an older machine), never after a refusal.
     */
    fun confirmDelete() = viewModelScope.launch {
        val keys = _state.value.confirmDelete ?: return@launch
        _state.update { it.copy(confirmDelete = null, detail = null) }
        val c = client() ?: return@launch
        val items = keys.map { k -> BulkDeleteItem(if (k.startsWith("folder")) "folder" else "document", k.substringAfter('-').toInt()) }
        try {
            try {
                c.on(c.library, "/api/files/bulk-delete") { bulkDelete(BulkDeleteBody(items)) }
            } catch (e: GxError.NotFound) {
                for (i in items) {
                    if (i.type == "folder") c.on(c.library, "/api/files/folder/${i.id}") { deleteFolder(i.id) }
                    else c.on(c.library, "/api/files/document/${i.id}") { deleteDocument(i.id) }
                }
            }
            _state.update { s ->
                s.copy(
                    folders = s.folders.filterNot { folderKey(it) in keys }, files = s.files.filterNot { fileKey(it) in keys },
                    results = s.results?.filterNot { fileKey(it) in keys }, selected = s.selected - keys.toSet(),
                    message = Msg.of("documents.delete.deleted", "count" to keys.size),
                )
            }
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
            load()
        }
    }

    /**
     * Index: one file through POST /api/index/<id> (FilePropertiesModal's re-index),
     * anything else through POST /api/index/bulk, worded as indexingMessage; then the
     * listing is re-read while something is still indexing.
     */
    fun index(keys: List<String>) = viewModelScope.launch {
        val c = client() ?: return@launch
        val folders = keys.filter { it.startsWith("folder-") }.mapNotNull { it.substringAfter('-').toIntOrNull() }
        val docs = keys.filter { it.startsWith("file-") }.mapNotNull { it.substringAfter('-').toIntOrNull() }
        if (folders.isEmpty() && docs.isEmpty()) return@launch
        try {
            if (folders.isEmpty() && docs.size == 1) {
                val r = c.on(c.library, "/api/index/${docs[0]}") { index(docs[0]) }
                _state.update { it.copy(message = r.message?.let { m -> Msg.raw(m) } ?: Msg.of("documents.properties.reindexStarted")) }
                follow()
            } else {
                val r = c.on(c.library, "/api/index/bulk") { indexBulk(IndexBulkBody(folders, docs)) }
                _state.update { it.copy(message = Msg(AppMsg.INDEXING, mapOf("queued" to r.totalDocuments, "skipped" to r.skipped, "folders" to folders.size))) }
                if (r.totalDocuments > 0) follow()
            }
            clearSelection()
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    /**
     * FileDesktop.jsx:followIndexing: re-read every 3 s while a shown document is
     * INDEXING or PENDING, at most 40 times.
     */
    private fun follow() {
        pollJob?.cancel()
        pollJob = viewModelScope.launch {
            repeat(POLL_MAX_TICKS) {
                delay(POLL_INTERVAL_MS)
                load().join()
                val s = _state.value
                if (s.files.none { it.indexStatus in IndexStatus.IN_PROGRESS } && s.detail?.indexStatus !in IndexStatus.IN_PROGRESS) return@launch
                s.detail?.let { d -> s.files.firstOrNull { it.intId == d.intId }?.let { f -> _state.update { it.copy(detail = d.copy(indexStatus = f.indexStatus)) } } }
            }
        }
    }

    /**
     * Imports picked files into the folder shown, one request each, as FileDesktop
     * does (folder_path); the machine indexes them itself. The message is
     * documents.import.imported.
     */
    fun upload(files: List<LocalFile>) = viewModelScope.launch {
        val c = client() ?: return@launch
        val path = _state.value.path
        var ok = 0
        var lastError: GxError? = null
        for (f in files) {
            val id = UUID.randomUUID().toString()
            _state.update { it.copy(transfers = it.transfers + Transfer(id, f.name, total = f.size, upload = true)) }
            try {
                c.uploadFile(f.name, f.mime, f.size, UploadTarget(folderPath = path), { d, t -> progress(id, d, t) }) {
                    context.contentResolver.openInputStream(f.uri) ?: throw java.io.FileNotFoundException(f.name)
                }
                ok++
                finish(id, null)
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                lastError = e
                finish(id, e)
            } catch (e: Exception) {
                val err = GxError.from(e)
                lastError = err
                finish(id, err)
            }
        }
        val folder = _state.value.crumbs.lastOrNull()?.takeIf { it.path != "/" }?.name
        _state.update {
            it.copy(message = when {
                ok == files.size -> Msg.of("documents.import.imported", "count" to ok, "folder" to (folder ?: RootFolder))
                ok > 0 -> Msg.of("documents.import.importedPartly", "count" to ok, "folder" to (folder ?: RootFolder),
                    "failed" to files.size - ok, "error" to (lastError?.message ?: ""), error = true)
                else -> Msg.of("documents.import.failed", "error" to (lastError?.message ?: ""), error = true)
            })
        }
        load().join()
        follow()
    }

    private fun progress(id: String, done: Long, total: Long?) =
        _state.update { s -> s.copy(transfers = s.transfers.map { if (it.id == id) it.copy(done = done, total = total ?: it.total) else it }) }

    private fun finish(id: String, e: GxError?) {
        _state.update { s -> s.copy(transfers = s.transfers.map { if (it.id == id) it.copy(finished = true, failed = e) else it }) }
        if (e == null) viewModelScope.launch {
            delay(1500)
            _state.update { s -> s.copy(transfers = s.transfers.filterNot { it.id == id }) }
        }
    }

    fun dismissTransfer(id: String) = _state.update { s -> s.copy(transfers = s.transfers.filterNot { it.id == id }) }

    /** Open: the file is fetched into the app's cache and handed to an app that can show it. */
    fun openFile(file: FileDto) = handOff(file) { uri -> HandOff.viewIntent(uri, file.filename) }

    /** Android's share sheet with the file itself. */
    fun shareFile(file: FileDto) = handOff(file) { uri -> HandOff.shareIntent(uri, file.filename) }

    private fun handOff(file: FileDto, intent: (android.net.Uri) -> Intent) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = file.intId ?: return@launch
        val tid = UUID.randomUUID().toString()
        _state.update { it.copy(transfers = it.transfers + Transfer(tid, file.filename, total = file.size)) }
        try {
            val uri = HandOff.fetch(context, c, downloadPath(id), file.filename) { d, t -> progress(tid, d, t) }
            finish(tid, null)
            _effects.value = DocumentsEffect.Launch(intent(uri))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            finish(tid, GxError.from(e))
        }
    }

    /** Saves the file into the phone's shared storage (Download/Guaardvark, or Pictures, Movies, Music by kind). */
    fun saveFile(file: FileDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = file.intId ?: return@launch
        val tid = UUID.randomUUID().toString()
        _state.update { it.copy(transfers = it.transfers + Transfer(tid, file.filename, total = file.size)) }
        try {
            saveToPhone(context, c, downloadPath(id), file.filename, kindOf(file)) { d, t -> progress(tid, d, t) }
            finish(tid, null)
            _state.update { it.copy(message = Msg(AppMsg.SAVED, mapOf("name" to file.filename, "folder" to SaveFolder.forKind(kindOf(file)).shown))) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            finish(tid, e)
        } catch (e: Exception) {
            finish(tid, GxError.from(e))
        }
    }

    companion object {
        const val POLL_INTERVAL_MS = 3_000L
        const val POLL_MAX_TICKS = 40
    }
}
