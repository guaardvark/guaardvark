package com.guaardvark.mobile.ui.library

import android.content.Context
import android.net.Uri
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.walkTree
import com.guaardvark.mobile.net.BulkImportJobDto
import com.guaardvark.mobile.net.BulkImportStatsDto
import com.guaardvark.mobile.net.ClientDto
import com.guaardvark.mobile.net.FolderDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ImportRules
import com.guaardvark.mobile.net.ImportStatus
import com.guaardvark.mobile.net.ProjectDto
import com.guaardvark.mobile.net.ServerFolderDto
import com.guaardvark.mobile.net.SkippedPrivateDto
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.WebsiteRefDto
import com.guaardvark.mobile.net.uploadFile
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.json.JSONArray
import org.json.JSONObject
import javax.inject.Inject

/** One file staged from the phone: its path from the picked folder ("Trip/a.jpg") or just its name. */
data class StagedFile(val uri: Uri, val name: String, val relativePath: String, val size: Long?, val mime: String?)

/** What the import reads from: a folder on the machine, or files from this phone. */
sealed interface ImportSource {
    data class Server(val path: String) : ImportSource
    data class Phone(
        val files: List<StagedFile>,
        /** The picked folder's name when every file came from one folder. */
        val topFolder: String?,
        val skipped: SkippedPrivateDto,
        val tooLarge: List<String>,
    ) : ImportSource {
        val bytes: Long get() = files.sumOf { it.size ?: 0L }
    }
}

/** The Into choice: an existing Files folder, or a top-level one the import will make. */
data class IntoFolder(val id: Int?, val path: String?, val name: String, val isNew: Boolean = false) {
    /** "Imports › 2026", as the page joins path segments. */
    val label: String get() = (path ?: name).trim('/').split('/').filter { it.isNotEmpty() }.joinToString(" › ").ifEmpty { name }
}

enum class ImportMode(val preview: Boolean) { IMPORT(false), PREVIEW(true), MOVE_PREVIEW(true), MOVE(false) }

/** The status card: a server job followed by polling, or this phone's uploads. */
data class ImportJob(
    val jobId: String? = null,
    val mode: ImportMode = ImportMode.IMPORT,
    val fromPhone: Boolean = false,
    val status: String = "queued",
    val progress: Double? = null,
    /** The machine's own words, or a web UI key. */
    val message: Msg? = null,
    val stats: BulkImportStatsDto? = null,
    val failures: List<String> = emptyList(),
    val tooLarge: List<String> = emptyList(),
    val sourceLabel: Msg? = null,
    val intoLabel: String = "",
    val intoPath: String? = null,
    val finishedAway: Boolean = false,
    /** The phone upload this card belongs to. */
    val run: Int = 0,
) {
    val terminal: Boolean get() = ImportStatus.terminal(status)
    val success: Boolean get() = ImportStatus.success(status)
}

/** The server folder picker (DirectoryPicker in folder mode). */
data class PickerState(
    val open: Boolean = false,
    val loading: Boolean = false,
    val folder: ServerFolderDto? = null,
    val typed: String = "",
    val query: String = "",
    val error: GxError? = null,
    val notFoundShowing: String? = null,
)

data class BulkImportUiState(
    val machine: SavedMachine? = null,
    val loading: Boolean = true,
    val error: GxError? = null,
    val topFolders: List<FolderDto> = emptyList(),
    val into: IntoFolder = IntoFolder(null, null, DEFAULT_INTO, isNew = true),
    val clients: List<ClientDto> = emptyList(),
    val projects: List<ProjectDto> = emptyList(),
    val websites: List<WebsiteRefDto> = emptyList(),
    val clientId: Int? = null,
    val projectId: Int? = null,
    val websiteId: Int? = null,
    val reindexMissing: Boolean = true,
    /** The machine's allowed roots and its home, for the quick chips and writing paths with "~". */
    val roots: List<String> = emptyList(),
    val home: String? = null,
    val recent: List<String> = emptyList(),
    val source: ImportSource? = null,
    val reading: Boolean = false,
    val starting: Boolean = false,
    val job: ImportJob? = null,
    /** A finished move preview with files to move: the confirmation is showing. */
    val confirmMove: ImportJob? = null,
    val picker: PickerState = PickerState(),
    val notice: Msg? = null,
) {
    val busy: Boolean get() = starting || (job != null && !job.terminal)

    /** A server path with the home folder written "~", as displayPath.js writes it. */
    fun shown(path: String): String {
        val h = home ?: return path
        return when {
            path == h -> "~"
            path.startsWith("$h/") -> "~" + path.removePrefix(h)
            else -> path
        }
    }
}

const val DEFAULT_INTO = "Imports"

/** importStatus.js:skippedPhrase: hidden or internal folders and hidden or private files, or null when none. */
fun skippedMsg(s: SkippedPrivateDto?): Msg? {
    s ?: return null
    val folders = s.folders.takeIf { it > 0 }?.let { Msg.of("upload.bulk.skipped.folders", "count" to it) }
    val files = s.files.takeIf { it > 0 }?.let { Msg.of("upload.bulk.skipped.files", "count" to it) }
    return when {
        folders != null && files != null -> Msg.of("upload.bulk.skipped.foldersAndFiles", "folders" to folders, "files" to files)
        else -> folders ?: files
    }
}
private const val POLL_MS = 3000L

/**
 * BulkImportDocumentsPage.jsx on the phone. From the phone: a folder (walked whole) or files,
 * filtered by the page's fixed rules, uploaded one at a time into Files folders that mirror the
 * picked folder (POST /api/files/upload with import_rules=bulk and relative_path), skipping names
 * already there. From the machine: a folder chosen in the server folder picker, imported by one
 * background job (POST /api/files/bulk-import) followed every 3 s; preview, and move with the
 * page's confirmation. What the page keeps in localStorage (the running job, the last Into, recent
 * paths) is kept per machine on the phone.
 */
@HiltViewModel
class BulkImportViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(BulkImportUiState())
    val state: StateFlow<BulkImportUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private val prefs = context.getSharedPreferences("bulk_import", Context.MODE_PRIVATE)
    private var poll: Job? = null
    private var upload: Job? = null
    /** Each phone upload has its own number; Stop and Start over name the run they stop. */
    private var phoneRun = 0
    @Volatile private var stoppedRun = -1
    private var pickerRequest = 0

    private suspend fun machine(): SavedMachine? = _state.value.machine
        ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { m -> _state.update { it.copy(machine = m) } }

    private suspend fun client(): GxClient? = machine()?.let { connections.client(it) }

    private fun key(name: String) = "${_state.value.machine?.id}:$name"

    private var started = false

    /** First show: everything the page reads on load, and a saved job resumed. */
    fun start() {
        if (started) return
        started = true
        viewModelScope.launch {
            load()
            resume()
        }
    }

    fun refresh() = pulls.pull {
        load()
        _state.value.job?.takeIf { !it.fromPhone && it.jobId != null && !it.terminal }?.let { pollOnce(it.jobId!!) }
    }

    private suspend fun load() {
        val c = client() ?: run { _state.update { it.copy(loading = false) }; return }
        _state.update { it.copy(loading = true, recent = readRecent()) }
        try {
            val folders = loadTopFolders(c)
            _state.update { s -> s.copy(loading = false, error = null, topFolders = folders, into = initialInto(s.into, folders)) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
        }
        // As the page: any failure hides the link choices quietly.
        try {
            kotlinx.coroutines.coroutineScope {
                val cl = async { c.on(c.library, "/api/clients") { clients() } }
                val pr = async { c.on(c.library, "/api/projects") { projects() } }
                val ws = async { c.on(c.bulkImport, "/api/websites") { websites() } }
                _state.update { it.copy(clients = cl.await(), projects = pr.await(), websites = ws.await()) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(clients = emptyList(), projects = emptyList(), websites = emptyList()) }
        }
        // Roots for the chips; a machine that refuses browse-server shows none.
        runCatching { c.on(c.bulkImport, "/api/files/browse-server") { browseServer("") } }.getOrNull()?.let { f ->
            _state.update { it.copy(roots = f.roots, home = f.home) }
        }
    }

    private suspend fun loadTopFolders(c: GxClient): List<FolderDto> =
        c.on(c.library, "/api/files/browse") { browse("/", fields = "light") }.data?.folders.orEmpty()
            .filter { it.intId != null }.sortedBy { it.name.lowercase() }

    private fun initialInto(current: IntoFolder, folders: List<FolderDto>): IntoFolder {
        if (!current.isNew) folders.firstOrNull { it.intId == current.id }?.let { return current }
        val remembered = prefs.getInt(key("into"), -1)
        folders.firstOrNull { it.intId == remembered }?.let { return IntoFolder(it.intId, it.path, it.name) }
        if (current.isNew && current.name != DEFAULT_INTO) return current
        folders.firstOrNull { it.name == DEFAULT_INTO }?.let { return IntoFolder(it.intId, it.path, it.name) }
        return IntoFolder(null, null, DEFAULT_INTO, isNew = true)
    }

    fun chooseInto(f: FolderDto) {
        _state.update { it.copy(into = IntoFolder(f.intId, f.path, f.name)) }
        f.intId?.let { prefs.edit().putInt(key("into"), it).apply() }
    }

    /** The New folder dialog: picks a top-level folder of that exact name, else one the import makes. */
    fun newInto(name: String) {
        val n = name.trim().takeIf { it.isNotEmpty() } ?: return
        val existing = _state.value.topFolders.firstOrNull { it.name == n }
        if (existing != null) chooseInto(existing) else {
            _state.update { it.copy(into = IntoFolder(null, null, n, isNew = true)) }
            prefs.edit().remove(key("into")).apply()
        }
    }

    fun setReindex(on: Boolean) = _state.update { it.copy(reindexMissing = on) }
    fun setLinks(client: Int? = _state.value.clientId, project: Int? = _state.value.projectId, website: Int? = _state.value.websiteId) =
        _state.update { it.copy(clientId = client, projectId = project, websiteId = website) }
    fun clearNotice() = _state.update { it.copy(notice = null) }

    // --- sources ---------------------------------------------------------------------------

    fun useServerFolder(path: String) = _state.update { it.copy(source = ImportSource.Server(path)) }

    fun clearSource() = _state.update { it.copy(source = null) }

    /** A folder picked on the phone: walked whole, then staged under the page's rules. */
    fun pickedTree(tree: Uri) = viewModelScope.launch {
        _state.update { it.copy(reading = true) }
        try {
            val listing = withContext(Dispatchers.IO) { walkTree(context, tree) }
            stage(listing.files.map { StagedFile(it.uri, it.name, it.relativePath, it.size, it.mime) }, listing.name, listing.hiddenDirs)
        } catch (t: Throwable) {
            if (t is kotlinx.coroutines.CancellationException) throw t
            _state.update { it.copy(notice = Msg.of("upload.bulk.readDropFailed", "reason" to (t.message ?: "?"), error = true)) }
        } finally {
            _state.update { it.copy(reading = false) }
        }
    }

    fun pickedFiles(files: List<LocalFile>) = stage(files.map { StagedFile(it.uri, it.name, it.name, it.size, it.mime) }, null, 0)

    private fun stage(candidates: List<StagedFile>, top: String?, hiddenDirsWalked: Int) {
        var hiddenDirs = hiddenDirsWalked
        var hiddenFiles = 0
        var sensitive = 0
        val countedDirs = mutableSetOf<String>()
        val tooLarge = mutableListOf<String>()
        val kept = candidates.filter { f ->
            when (ImportRules.refusal(f.relativePath)) {
                ImportRules.Skip.HIDDEN_DIR -> {
                    val dir = f.relativePath.split('/').let { parts -> parts.take(parts.dropLast(1).indexOfFirst { it.startsWith(".") } + 1).joinToString("/") }
                    if (countedDirs.add(dir)) hiddenDirs++
                    false
                }
                ImportRules.Skip.HIDDEN_FILE -> { hiddenFiles++; false }
                ImportRules.Skip.SENSITIVE -> { sensitive++; false }
                null -> if ((f.size ?: 0) > ImportRules.MAX_FILE_BYTES) { tooLarge += f.relativePath; false } else true
            }
        }
        val skipped = SkippedPrivateDto(hiddenDirs = hiddenDirs, hiddenFiles = hiddenFiles, sensitiveFiles = sensitive)
        if (kept.isEmpty()) {
            val why = listOfNotNull(
                skippedMsg(skipped),
                tooLarge.size.takeIf { it > 0 }?.let { Msg.of("upload.bulk.tooLargeCount", "count" to it) },
            )
            _state.update { it.copy(notice = if (why.isEmpty()) Msg.of("upload.bulk.nothingToImport") else Msg("upload.bulk.nothingToImportSkipped", mapOf("why" to why))) }
            return
        }
        _state.update { it.copy(source = ImportSource.Phone(kept, top, skipped, tooLarge)) }
    }

    // --- start ----------------------------------------------------------------------------

    fun startImport(mode: ImportMode) {
        when (val src = _state.value.source) {
            is ImportSource.Server -> startServer(src.path, mode)
            is ImportSource.Phone -> if (mode == ImportMode.IMPORT) startPhone(src)
            null -> Unit
        }
    }

    private fun startServer(path: String, mode: ImportMode) = viewModelScope.launch {
        val c = client() ?: return@launch
        val s = _state.value
        _state.update { it.copy(starting = true, confirmMove = null) }
        val body = buildJsonObject {
            put("source_path", path)
            put("target_folder", s.into.path ?: s.into.name)
            put("target_folder_id", s.into.id?.let { JsonPrimitive(it) } ?: JsonNull)
            put("project_id", s.projectId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("client_id", s.clientId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("website_id", s.websiteId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("reindex_missing", s.reindexMissing)
            put("force_copy", mode != ImportMode.MOVE)
            put("dry_run", mode.preview)
        }
        try {
            val r = c.on(c.bulkImport, "/api/files/bulk-import") { start(body) }
            val id = r.jobId
            if (id == null) {
                _state.update { it.copy(notice = r.message?.let { m -> Msg.raw(m, error = true) } ?: Msg.of("upload.bulk.notStarted", error = true)) }
                return@launch
            }
            val job = ImportJob(
                jobId = id, mode = mode, status = r.status ?: "queued",
                message = Msg.of(if (mode.preview) "upload.bulk.job.counting" else "upload.bulk.job.started"),
                sourceLabel = Msg.of("upload.bulk.job.fromServer", "path" to s.shown(path)),
                intoLabel = s.into.label, intoPath = s.into.path ?: s.into.name,
            )
            _state.update { it.copy(job = job) }
            saveJob(job, path)
            follow(id)
        } catch (e: GxError) {
            val queueDown = (e as? GxError.Server)?.let { it.status == 503 && it.code == "task_queue_unreachable" } == true
            _state.update {
                it.copy(
                    error = e as? GxError.Refused ?: it.error,
                    notice = if (queueDown) Msg.of("messages.taskQueue.unreachable", error = true) else Msg(key = "upload.bulk.startFailed", raw = (e as? GxError.Server)?.serverMessage, error = true),
                )
            }
        } finally {
            _state.update { it.copy(starting = false) }
        }
    }

    private fun follow(id: String) {
        poll?.cancel()
        poll = viewModelScope.launch {
            while (true) {
                val job = _state.value.job ?: return@launch
                if (job.jobId != id || job.terminal) return@launch
                pollOnce(id)
                delay(POLL_MS)
            }
        }
    }

    private suspend fun pollOnce(id: String) {
        val c = client() ?: return
        try {
            val r = c.on(c.bulkImport, "/api/files/bulk-import/$id/status") { status(id) }
            applyStatus(id, r)
        } catch (e: GxError) {
            // The machine keeps a job's status for an hour, then answers 404 {"error": "Job not found"}.
            if (e is GxError.NotFound || (e as? GxError.Server)?.status == 404) {
                update(id) { it.copy(status = "error", message = Msg.of("upload.bulk.job.expired")) }
                clearSavedJob()
            } else {
                update(id) { it.copy(message = Msg.of("upload.bulk.job.unreachable")) }
            }
        }
    }

    private fun update(id: String, change: (ImportJob) -> ImportJob) =
        _state.update { s -> s.copy(job = s.job?.takeIf { it.jobId == id }?.let(change) ?: s.job) }

    private fun applyStatus(id: String, r: BulkImportJobDto) {
        update(id) { it.copy(status = r.status, progress = r.progress, message = r.message?.let { m -> Msg.raw(m) } ?: it.message, stats = r.stats ?: it.stats) }
        val job = _state.value.job ?: return
        if (!job.terminal) return
        clearSavedJob()
        if (job.mode == ImportMode.MOVE_PREVIEW && job.success) {
            if ((job.stats?.totalFiles ?: 0) == 0) update(id) { it.copy(message = Msg.of("upload.bulk.job.nothingToMove")) }
            else _state.update { it.copy(confirmMove = job) }
        }
        if (job.success && !job.mode.preview && _state.value.into.isNew) reloadIntoAfterCreate()
    }

    fun cancelMove() = _state.update { it.copy(confirmMove = null) }

    fun confirmMove() {
        val path = (_state.value.source as? ImportSource.Server)?.path ?: return
        startServer(path, ImportMode.MOVE)
    }

    private fun reloadIntoAfterCreate() = viewModelScope.launch {
        val c = client() ?: return@launch
        val name = _state.value.into.name
        runCatching { loadTopFolders(c) }.getOrNull()?.let { folders ->
            _state.update { s -> s.copy(topFolders = folders, into = folders.firstOrNull { it.name == name }?.let { IntoFolder(it.intId, it.path, it.name) } ?: s.into) }
        }
    }

    private fun startPhone(src: ImportSource.Phone) = viewModelScope.launch {
        upload?.cancel()
        val c = client() ?: return@launch
        val run = ++phoneRun
        val s = _state.value
        val total = src.files.size
        val label = if (src.topFolder != null) Msg.of("upload.bulk.job.fromBrowserFolder", "name" to "\"${src.topFolder}\"")
        else Msg.of("upload.bulk.job.fromBrowserFiles", "count" to total)
        _state.update {
            it.copy(job = ImportJob(
                fromPhone = true, status = "uploading", progress = 0.0, message = Msg.of("upload.bulk.job.uploadStarting"),
                sourceLabel = label, intoLabel = s.into.label, intoPath = s.into.path ?: s.into.name, tooLarge = src.tooLarge, run = run,
            ))
        }
        // Only this run's card changes; a stopped run's late answers land nowhere.
        fun mine(change: (ImportJob) -> ImportJob) = _state.update { st -> st.copy(job = st.job?.takeIf { it.fromPhone && it.run == run }?.let(change) ?: st.job) }
        upload = viewModelScope.launch {
            var imported = 0
            var skipped = 0
            var errors = 0
            var queued = 0
            val failures = mutableListOf<String>()
            val folderCache = mutableMapOf<String, String>()
            val existing = mutableMapOf<String, Set<String>>()
            var done = 0
            try {
                val base = s.into.path?.takeIf { s.into.id != null } ?: ensureChild(c, "/", s.into.name, folderCache)
                for (f in src.files) {
                    if (stoppedRun == run) break
                    mine { it.copy(progress = done * 100.0 / total, message = Msg.of("upload.bulk.job.uploadingFile", "number" to done + 1, "total" to total, "name" to f.name)) }
                    try {
                        var folder = base
                        for (seg in f.relativePath.split('/').dropLast(1).filter { it.isNotEmpty() }) folder = ensureChild(c, folder, seg, folderCache)
                        val names = existing.getOrPut(folder) {
                            c.on(c.library, "/api/files/browse") { browse(folder, fields = "light") }.data?.documents.orEmpty().map { it.filename }.toSet()
                        }
                        if (f.name in names || ImportRules.secureFilename(f.name) in names) {
                            skipped++
                        } else {
                            val extra = buildMap {
                                put("import_rules", "bulk")
                                put("relative_path", f.relativePath)
                                s.clientId?.let { put("client_id", it.toString()) }
                                s.websiteId?.let { put("website_id", it.toString()) }
                            }
                            val doc = c.uploadFile(f.name, f.mime, f.size, UploadTarget(folderPath = folder, projectId = s.projectId), extraFields = extra) {
                                context.contentResolver.openInputStream(f.uri) ?: error("cannot read ${f.name}")
                            }
                            imported++
                            if (doc.jobId != null) queued++
                        }
                    } catch (e: GxError) {
                        errors++
                        failures += "${f.relativePath}: ${reason(e)}"
                    } catch (t: Exception) {
                        if (t is kotlinx.coroutines.CancellationException) throw t
                        errors++
                        failures += "${f.relativePath}: ${t.message ?: "?"}"
                    }
                    done++
                }
                val stopped = stoppedRun == run && done < total
                val stats = BulkImportStatsDto(totalFiles = total, imported = imported, skipped = skipped, errors = errors, queuedForIndexing = queued, skippedPrivate = src.skipped)
                mine {
                    it.copy(
                        status = if (stopped) "stopped" else "complete", progress = 100.0, stats = stats, failures = failures,
                        message = if (stopped) Msg.of("upload.bulk.job.uploadStopped", "count" to done, "total" to total) else Msg.of("upload.bulk.job.uploadFinished"),
                    )
                }
                if (s.into.isNew) reloadIntoAfterCreate()
            } catch (e: GxError) {
                _state.update { st -> st.copy(error = e as? GxError.Refused ?: st.error) }
                mine { it.copy(status = "error", message = (e as? GxError.Server)?.serverMessage?.let { m -> Msg.raw(m) } ?: Msg.of("upload.bulk.job.uploadFailed")) }
            }
        }
    }

    private fun reason(e: GxError): String = when (e) {
        is GxError.Server -> e.serverMessage ?: "HTTP ${e.status}"
        is GxError.Refused -> e.serverMessage
        else -> e::class.simpleName ?: "upload failed"
    }

    /** ensureFolderPath: the child [name] of [parent], made when missing; a 409 means it was just made elsewhere. */
    private suspend fun ensureChild(c: GxClient, parent: String, name: String, cache: MutableMap<String, String>): String {
        val cacheKey = "$parent\u0000$name"
        cache[cacheKey]?.let { return it }
        suspend fun find(): String? = c.on(c.library, "/api/files/browse") { browse(parent, fields = "light") }.data?.folders.orEmpty()
            .firstOrNull { it.intId != null && (it.name == name || it.name == ImportRules.secureFilename(name)) }?.path
        val path = find() ?: try {
            c.on(c.bulkImport, "/api/files/folder") { createFolder(buildJsonObject { put("name", name); put("parent_path", parent) }) }.data?.path
                ?: find()
        } catch (e: GxError.Server) {
            if (e.status == 409) find() else throw e
        } ?: throw GxError.Server(404, "Folder not found: $name", null)
        cache[cacheKey] = path
        return path
    }

    /** Stop: the file in progress finishes, then nothing more is sent. */
    fun stop() { stoppedRun = phoneRun }

    /** Start over: a phone upload stops at the next file; a server job keeps running on the machine. */
    fun startOver() {
        stoppedRun = phoneRun
        poll?.cancel()
        clearSavedJob()
        _state.update { it.copy(source = null, job = null, confirmMove = null) }
    }

    // --- saved job and recent paths --------------------------------------------------------

    private fun saveJob(job: ImportJob, path: String) {
        val o = JSONObject().put("jobId", job.jobId).put("mode", job.mode.name).put("path", path)
            .put("intoLabel", job.intoLabel).put("intoPath", job.intoPath)
        prefs.edit().putString(key("job"), o.toString()).apply()
    }

    private fun clearSavedJob() = prefs.edit().remove(key("job")).apply()

    private suspend fun resume() {
        val raw = prefs.getString(key("job"), null) ?: return
        val o = runCatching { JSONObject(raw) }.getOrNull() ?: return
        val id = o.optString("jobId").takeIf { it.isNotEmpty() } ?: return
        val mode = runCatching { ImportMode.valueOf(o.optString("mode")) }.getOrDefault(ImportMode.IMPORT)
        val path = o.optString("path")
        _state.update {
            it.copy(
                source = ImportSource.Server(path),
                job = ImportJob(
                    jobId = id, mode = mode, status = "processing",
                    sourceLabel = Msg.of("upload.bulk.job.fromServer", "path" to it.shown(path)),
                    intoLabel = o.optString("intoLabel"), intoPath = o.optString("intoPath").takeIf { p -> p.isNotEmpty() },
                ),
            )
        }
        pollOnce(id)
        if (_state.value.job?.terminal == true) _state.update { s -> s.copy(job = s.job?.copy(finishedAway = true)) }
        else follow(id)
    }

    private fun readRecent(): List<String> = runCatching {
        val a = JSONArray(prefs.getString(key("recent"), "[]"))
        (0 until a.length()).map { a.getString(it) }
    }.getOrDefault(emptyList())

    private fun remember(path: String) {
        val list = (listOf(path) + readRecent().filter { it != path }).take(5)
        prefs.edit().putString(key("recent"), JSONArray(list).toString()).apply()
        _state.update { it.copy(recent = list) }
    }

    fun forgetRecent(path: String) {
        val list = readRecent().filter { it != path }
        prefs.edit().putString(key("recent"), JSONArray(list).toString()).apply()
        _state.update { it.copy(recent = list) }
    }

    // --- the server folder picker -----------------------------------------------------------

    fun openPicker() {
        val start = (_state.value.source as? ImportSource.Server)?.path ?: "~"
        _state.update { it.copy(picker = PickerState(open = true)) }
        browse(start)
    }

    fun closePicker() = _state.update { it.copy(picker = PickerState()) }

    fun pickerTyped(text: String) = _state.update { it.copy(picker = it.picker.copy(typed = text)) }
    fun pickerQuery(text: String) = _state.update { it.copy(picker = it.picker.copy(query = text)) }

    /** Opens [path] in the picker; only the newest request may change what it shows. */
    fun browse(path: String, startedAt: String? = null) {
        val n = ++pickerRequest
        _state.update { it.copy(picker = it.picker.copy(loading = true, error = null, query = "")) }
        viewModelScope.launch {
            val c = client() ?: return@launch
            try {
                val f = c.on(c.bulkImport, "/api/files/browse-server") { browseServer(path) }
                if (n != pickerRequest) return@launch
                _state.update { it.copy(roots = f.roots.ifEmpty { it.roots }, home = f.home ?: it.home, picker = it.picker.copy(loading = false, folder = f, typed = it.shown(f.path), notFoundShowing = startedAt)) }
            } catch (e: GxError) {
                if (n != pickerRequest) return@launch
                // A start path that is gone: show the home folder and say so, as the picker does.
                if ((e is GxError.NotFound || (e as? GxError.Server)?.status == 404) && startedAt == null && path != "~") { browse("~", startedAt = path); return@launch }
                _state.update { it.copy(error = e as? GxError.Refused ?: it.error, picker = it.picker.copy(loading = false, error = e)) }
            }
        }
    }

    fun selectPicked() {
        val f = _state.value.picker.folder ?: return
        remember(f.path)
        useServerFolder(f.path)
        closePicker()
    }
}
