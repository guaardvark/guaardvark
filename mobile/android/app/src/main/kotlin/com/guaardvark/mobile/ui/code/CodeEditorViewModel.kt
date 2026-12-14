package com.guaardvark.mobile.ui.code

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.FolderDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.sessionTabs
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put
import java.time.Instant
import javax.inject.Inject

/** Where an open tab came from decides where Save goes (tabOrigin.js TAB_SOURCE). */
object TabSource {
    const val LOCAL = "local"
    const val DOCUMENT = "document"
    const val FILESYSTEM = "filesystem"
    const val LIVE_REPO = "live_repo"
    const val WORDPRESS = "wordpress"
}

/** An editor tab: tabOrigin.js's fields, and the session's own record of it kept for the round trip. */
data class CodeTab(
    val id: String,
    val filePath: String?,
    val language: String,
    val source: String,
    val documentId: Int?,
    val readOnly: Boolean,
    val content: String,
    /** What was loaded or last saved; null while loading or after a failed load. */
    val savedContent: String?,
    val loadState: String,
    val loadError: String?,
    val raw: JsonObject = JsonObject(emptyMap()),
) {
    val name: String get() = filePath?.substringAfterLast('/') ?: ""
    val dirty: Boolean get() = savedContent?.let { content != it } ?: (raw["isModified"] as? JsonPrimitive)?.contentOrNull == "true"
    val editable: Boolean get() = !readOnly && source != TabSource.LIVE_REPO && loadState == LOADED

    fun toJson(): JsonObject = JsonObject(
        raw + mapOf(
            "id" to JsonPrimitive(id), "filePath" to (filePath?.let(::JsonPrimitive) ?: JsonNull), "language" to JsonPrimitive(language),
            "source" to JsonPrimitive(source), "documentId" to (documentId?.let(::JsonPrimitive) ?: JsonNull), "readOnly" to JsonPrimitive(readOnly),
            "content" to JsonPrimitive(content), "savedContent" to (savedContent?.let(::JsonPrimitive) ?: JsonNull), "loadState" to JsonPrimitive(loadState),
            "loadError" to (loadError?.let(::JsonPrimitive) ?: JsonNull), "isModified" to JsonPrimitive(dirty),
        ),
    )

    companion object {
        const val LOADING = "loading"
        const val LOADED = "loaded"
        const val FAILED = "failed"

        fun fromJson(o: JsonObject): CodeTab? {
            fun s(k: String) = (o[k] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull
            val id = s("id") ?: return null
            val path = s("filePath")
            return CodeTab(
                id = id, filePath = path, language = s("language") ?: languageFor(path), source = s("source") ?: TabSource.LOCAL,
                documentId = (o["documentId"] as? JsonPrimitive)?.let { it.intOrNull ?: it.contentOrNull?.toIntOrNull() },
                readOnly = s("readOnly") == "true", content = s("content").orEmpty(), savedContent = s("savedContent"),
                // A tab saved while it was loading never finished; on the phone it shows as not loaded.
                loadState = s("loadState")?.let { if (it == LOADING) FAILED else it } ?: LOADED, loadError = s("loadError"), raw = o,
            )
        }

        /** languageDetector.getLanguageFromFilename, the languages Run, Format and Debug know. */
        fun languageFor(name: String?): String {
            val ext = name?.substringAfterLast('.', "")?.lowercase().orEmpty()
            return EXT[ext] ?: "plaintext"
        }

        private val EXT = mapOf(
            "html" to "html", "htm" to "html", "css" to "css", "scss" to "scss", "sass" to "scss", "less" to "less",
            "js" to "javascript", "mjs" to "javascript", "cjs" to "javascript", "jsx" to "javascript", "ts" to "typescript", "tsx" to "typescript",
            "vue" to "html", "svelte" to "html", "json" to "json", "xml" to "xml", "svg" to "xml", "yaml" to "yaml", "yml" to "yaml",
            "toml" to "ini", "ini" to "ini", "conf" to "ini", "cfg" to "ini", "py" to "python", "pyw" to "python", "pyi" to "python",
            "java" to "java", "kt" to "kotlin", "kts" to "kotlin", "scala" to "scala", "c" to "c", "h" to "c", "cpp" to "cpp", "hpp" to "cpp",
            "cs" to "csharp", "go" to "go", "rs" to "rust", "rb" to "ruby", "php" to "php", "swift" to "swift", "r" to "r", "lua" to "lua",
            "pl" to "perl", "dart" to "dart", "sh" to "shell", "bash" to "shell", "zsh" to "shell", "sql" to "sql", "md" to "markdown", "txt" to "plaintext",
        )

        /** FileTreeCard's code-file test: the extensions it opens in the editor. */
        val CODE_FILE = Regex("""\.(js|jsx|ts|tsx|py|php|java|cpp|c|h|css|html|json|xml|yaml|yml|md|txt|sql|sh|bash|go|rs|rb|swift|kt|dart|scala|r|m|mm|cs|vb|pl|lua|vim|conf|cfg|ini|toml|env)$""", RegexOption.IGNORE_CASE)
    }
}

/** One Run, Debug or Build result on the Output card. */
data class OutputEntry(val kind: String, val label: String, val message: String, val at: Long = System.currentTimeMillis())

/** The file browser: the library one folder at a time, or the running checkout (read-only). */
data class Browse(
    val repo: Boolean = false,
    val path: String = "/",
    val folders: List<FolderDto> = emptyList(),
    val files: List<FileDto> = emptyList(),
    val loading: Boolean = false,
    val error: GxError? = null,
)

data class CodeEditorUiState(
    val machine: SavedMachine? = null,
    val sessionLoaded: Boolean = false,
    val tabs: List<CodeTab> = emptyList(),
    val active: Int = -1,
    val browse: Browse = Browse(),
    val query: String = "",
    val searchResults: List<FileDto>? = null,
    val output: List<OutputEntry> = emptyList(),
    val busy: String? = null,
    val notice: CodeNotice? = null,
    val refusal: GxError.Refused? = null,
    val savingSession: Boolean = false,
    val lastSessionSave: Long? = null,
) {
    val current: CodeTab? get() = tabs.getOrNull(active)
}

/**
 * CodeEditorPage.jsx on the phone: the saved session's open tabs (read from and written back to
 * /api/state/code-editor/session, so the machine's editor and the phone share them), a file
 * browser over the library and the running checkout, the editor with Save through the same routes
 * and refusals as the web page, Run, Format and Debug with the Output card, search and
 * replace in the open tabs, and the metrics.
 */
@HiltViewModel
class CodeEditorViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(CodeEditorUiState())
    val state: StateFlow<CodeEditorUiState> = _state.asStateFlow()
    val pull = PullRefresh(viewModelScope)
    /** The session as read, so the other cards' state (chat, search results) goes back unchanged. */
    private var session: JsonObject = JsonObject(emptyMap())
    private var lastSavedFingerprint: String? = null
    private var sessionSave: Job? = null
    private var searchJob: Job? = null

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        if (!active) {
            flushSession()
            return
        }
        if (_state.value.sessionLoaded) return
        viewModelScope.launch {
            val c = client() ?: return@launch
            launch { loadSession(c) }
            browseTo(c, _state.value.browse.repo, _state.value.browse.path)
        }
    }

    fun refresh() = pull.pull {
        val c = client() ?: return@pull
        val b = _state.value.browse
        browseTo(c, b.repo, b.path)
        if (!_state.value.sessionLoaded) loadSession(c)
    }

    private suspend fun loadSession(c: GxClient) {
        try {
            val s = c.on(c.codeEditor, "/api/state/code-editor/session") { session() }
            session = s
            val tabs = sessionTabs(s).mapNotNull { CodeTab.fromJson(it) }
            val active = ((s["activeTabIndex"] as? JsonPrimitive)?.intOrNull ?: 0).coerceIn(if (tabs.isEmpty()) -1 else 0, tabs.size - 1)
            _state.update { it.copy(tabs = tabs, active = active, sessionLoaded = true) }
        } catch (e: GxError) {
            // No saved session yet (404) is an empty editor; a refusal is shown.
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(sessionLoaded = e !is GxError.Refused) }
        }
        lastSavedFingerprint = fingerprint()
    }

    private fun fingerprint(): String {
        val st = _state.value
        return st.tabs.joinToString("|") { "${it.id}:${it.filePath}:${it.content.length}:${it.content.hashCode()}:${it.dirty}" } + "#" + st.active
    }

    /** The page's autosave: three seconds after the tabs change, the whole session, other cards untouched. */
    private fun scheduleSessionSave() {
        if (!_state.value.sessionLoaded) return
        sessionSave?.cancel()
        sessionSave = viewModelScope.launch {
            delay(SESSION_SAVE_MS)
            saveSession()
        }
    }

    /** Leaving the screen writes a waiting session at once, on a scope that outlives the screen. */
    private fun flushSession() {
        if (sessionSave?.isActive == true) {
            sessionSave?.cancel()
            flushScope.launch { runCatching { saveSession() } }
        }
    }

    private suspend fun saveSession() {
        val fp = fingerprint()
        if (fp == lastSavedFingerprint) return
        val c = client() ?: return
        val st = _state.value
        val body = JsonObject(
            session + mapOf(
                "openTabs" to JsonArray(st.tabs.map { it.toJson() }),
                "activeTabIndex" to JsonPrimitive(st.active),
                "lastSaved" to JsonPrimitive(Instant.now().toString()),
            ),
        )
        _state.update { it.copy(savingSession = true) }
        try {
            c.on(c.codeEditor, "/api/state/code-editor/session") { saveSession(body) }
            session = body
            lastSavedFingerprint = fp
            _state.update { it.copy(lastSessionSave = System.currentTimeMillis()) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
        } finally {
            _state.update { it.copy(savingSession = false) }
        }
    }

    // ---- The file browser ----

    fun open(folder: FolderDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        if (folder.liveRepo) browseTo(c, true, repoRelative(folder.path))
        else browseTo(c, _state.value.browse.repo, folder.path)
    }

    /** Up one folder; from the checkout's top back to the library root. */
    fun up() = viewModelScope.launch {
        val c = client() ?: return@launch
        val b = _state.value.browse
        if (b.repo) {
            if (b.path.isEmpty()) browseTo(c, false, "/") else browseTo(c, true, b.path.substringBeforeLast('/', ""))
        } else {
            val parent = b.path.trimEnd('/').substringBeforeLast('/', "").ifEmpty { "/" }
            browseTo(c, false, parent)
        }
    }

    private suspend fun browseTo(c: GxClient, repo: Boolean, path: String) {
        _state.update { it.copy(browse = it.browse.copy(repo = repo, path = path, loading = true, error = null)) }
        try {
            val (folders, files) = if (repo) {
                val d = c.on(c.codeEditor, "/api/self-code/browse") { repoBrowse(path) }.data
                d?.folders.orEmpty() to d?.documents.orEmpty()
            } else {
                val d = c.on(c.library, "/api/files/browse") { browse(path = path) }.data
                d?.folders.orEmpty() to d?.documents.orEmpty()
            }
            _state.update { it.copy(browse = Browse(repo, path, folders, files)) }
        } catch (e: GxError) {
            _state.update { it.copy(browse = it.browse.copy(loading = false, error = e)) }
        }
    }

    /** A search over every library file below the root, as the Files page searches. */
    fun setQuery(q: String) {
        _state.update { it.copy(query = q) }
        searchJob?.cancel()
        if (q.isBlank()) { _state.update { it.copy(searchResults = null) }; return }
        searchJob = viewModelScope.launch {
            delay(350)
            val c = client() ?: return@launch
            val r = runCatching { c.on(c.library, "/api/files/browse") { browse(path = "/", recursive = "1", query = q.trim(), limit = 200) }.data?.documents.orEmpty() }.getOrNull()
            _state.update { it.copy(searchResults = r.orEmpty()) }
        }
    }

    // ---- Tabs ----

    fun openFile(f: FileDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val repo = f.liveRepo
        val path = if (repo) repoRelative(f.path ?: f.filename) else f.filename
        val st = _state.value
        val existing = st.tabs.indexOfFirst { t -> if (repo) t.source == TabSource.LIVE_REPO && t.filePath == path else t.source == TabSource.DOCUMENT && t.documentId == f.intId }
        if (existing >= 0) { _state.update { it.copy(active = existing) }; return@launch }
        val id = "doc-${f.id.toString().trim('"')}-${System.currentTimeMillis()}"
        if (!CodeTab.CODE_FILE.containsMatchIn(f.filename)) {
            _state.update { it.copy(notice = CodeNotice("codeEditor.fileTree.notCodeFile", mapOf("name" to f.filename), level = CodeNotice.Level.WARNING)) }
            return@launch
        }
        val tab = CodeTab(
            id = id, filePath = path, language = CodeTab.languageFor(f.filename),
            source = if (repo) TabSource.LIVE_REPO else TabSource.DOCUMENT, documentId = if (repo) null else f.intId,
            readOnly = repo, content = "", savedContent = null, loadState = CodeTab.LOADING, loadError = null,
        )
        _state.update { it.copy(tabs = it.tabs + tab, active = it.tabs.size) }
        val settled = try {
            val text = if (repo) {
                c.on(c.codeEditor, "/api/self-code/file") { repoFile(path) }.data?.content.orEmpty()
            } else {
                val docId = f.intId ?: throw GxError.Server(400, null)
                withContext(Dispatchers.IO) { c.on(c.codeEditor, "/api/docs/$docId/content/raw") { documentText(docId) }.use { it.string() } }
            }
            tab.copy(content = text, savedContent = text, loadState = CodeTab.LOADED)
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            tab.copy(loadState = CodeTab.FAILED, loadError = e.say())
        }
        _state.update { st2 -> st2.copy(tabs = st2.tabs.map { if (it.id == tab.id) settled else it }) }
        scheduleSessionSave()
    }

    fun select(i: Int) {
        _state.update { it.copy(active = i) }
        scheduleSessionSave()
    }

    fun edit(text: String) {
        val cur = _state.value.current ?: return
        if (!cur.editable) return
        _state.update { st -> st.copy(tabs = st.tabs.map { if (it.id == cur.id) it.copy(content = text) else it }) }
        scheduleSessionSave()
    }

    fun close(id: String) {
        _state.update { st ->
            val i = st.tabs.indexOfFirst { it.id == id }
            if (i < 0) return@update st
            val tabs = st.tabs.filterIndexed { k, _ -> k != i }
            st.copy(tabs = tabs, active = when { tabs.isEmpty() -> -1; st.active >= tabs.size -> tabs.size - 1; st.active > i -> st.active - 1; else -> st.active })
        }
        scheduleSessionSave()
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }
    fun clearRefusal() = _state.update { it.copy(refusal = null) }

    /** CodeEditorCard.handleSave: the tab's origin picks the route; a tab still loading, failed or unchanged is never written. */
    fun save() = viewModelScope.launch {
        val c = client() ?: return@launch
        val tab = _state.value.current ?: run { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.noTabToSave")) }; return@launch }
        val name = tab.name.ifEmpty { "?" }
        when {
            tab.readOnly || tab.source == TabSource.LIVE_REPO -> { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.liveRepoReadOnly", level = CodeNotice.Level.WARNING)) }; return@launch }
            tab.loadState == CodeTab.LOADING -> { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.stillLoading", mapOf("name" to name), level = CodeNotice.Level.WARNING)) }; return@launch }
            tab.loadState == CodeTab.FAILED -> {
                _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.notLoaded", mapOf("name" to name, "error" to (tab.loadError ?: "")), level = CodeNotice.Level.ERROR)) }
                return@launch
            }
            !tab.dirty -> { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.noChanges", mapOf("name" to name))) }; return@launch }
        }
        val sent = tab.content
        _state.update { it.copy(busy = "save") }
        try {
            when (tab.source) {
                TabSource.DOCUMENT -> {
                    val id = tab.documentId ?: run { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.documentNoId", level = CodeNotice.Level.ERROR)) }; return@launch }
                    c.on(c.codeEditor, "/api/docs/$id") { saveDocument(id, buildJsonObject { put("content", sent) }) }
                }
                TabSource.FILESYSTEM -> {
                    val p = tab.filePath?.takeIf { it.isNotBlank() } ?: run { _state.update { it.copy(notice = CodeNotice("codeEditor.tabs.repoNoPath", level = CodeNotice.Level.ERROR)) }; return@launch }
                    c.on(c.codeEditor, "/api/files/write") { writeRepoFile(buildJsonObject { put("filePath", p); put("content", sent) }) }
                }
                else -> {
                    // A tab kept in a browser's own storage on the machine: the phone cannot write there.
                    _state.update { it.copy(notice = CodeNotice(res = com.guaardvark.mobile.R.string.code_local_tab, level = CodeNotice.Level.WARNING)) }
                    return@launch
                }
            }
            _state.update { st -> st.copy(tabs = st.tabs.map { if (it.id == tab.id) it.copy(savedContent = sent, loadState = CodeTab.LOADED, loadError = null) else it }, notice = CodeNotice("codeEditor.card.savedAs", mapOf("path" to (tab.filePath ?: "")), level = CodeNotice.Level.SUCCESS)) }
            scheduleSessionSave()
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(notice = CodeNotice("documents.codeViewer.saveFailed", mapOf("error" to e.say()), level = CodeNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(busy = null) }
        }
    }

    // ---- Run, Format, Debug ----

    private fun out(kind: String, label: String, message: String) = _state.update { it.copy(output = it.output + OutputEntry(kind, label, message)) }

    fun clearOutput() = _state.update { it.copy(output = emptyList()) }

    /** The Run action: Python and JavaScript run on the machine; other languages are refused as the page refuses them. */
    fun run(labelFor: (String) -> String) = viewModelScope.launch {
        val c = client() ?: return@launch
        val tab = _state.value.current?.takeIf { it.content.isNotEmpty() } ?: return@launch
        val language = tab.language
        if (language !in setOf("python", "javascript", "typescript")) {
            _state.update { it.copy(notice = CodeNotice("code.page.runUnsupported", mapOf("language" to language), level = CodeNotice.Level.WARNING)) }
            return@launch
        }
        _state.update { it.copy(busy = "run", notice = CodeNotice("code.page.running")) }
        val body = buildJsonObject { put("code", tab.content); put("timeout", 30); put("input", ""); put("environment", "default") }
        try {
            val r = if (language == "python") c.on(c.codeEditor, "/api/code-execution/python") { runPython(body) }
            else c.on(c.codeEditor, "/api/code-execution/javascript") { runJavaScript(body) }
            out(if ((r.exitCode ?: 0) != 0) "error" else "output", labelFor(language), (r.output?.takeIf { it.isNotEmpty() } ?: r.error?.takeIf { it.isNotEmpty() }) ?: NO_OUTPUT)
            _state.update { it.copy(notice = CodeNotice("code.page.runDone", level = CodeNotice.Level.SUCCESS)) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            out("error", labelFor(language), e.say())
            _state.update { it.copy(notice = CodeNotice(text = e.say(), level = CodeNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(busy = null) }
        }
    }

    fun format() = viewModelScope.launch {
        val c = client() ?: return@launch
        val tab = _state.value.current?.takeIf { it.content.isNotEmpty() && it.editable } ?: return@launch
        _state.update { it.copy(busy = "format", notice = CodeNotice("code.page.formatting")) }
        try {
            val r = c.on(c.codeEditor, "/api/code-execution/format") {
                format(buildJsonObject {
                    put("code", tab.content); put("language", tab.language)
                    put("options", buildJsonObject { put("indentSize", 2); put("useTabs", false); put("maxLineLength", 80) })
                })
            }
            val formatted = r.formattedCode ?: tab.content
            _state.update { st -> st.copy(tabs = st.tabs.map { if (it.id == tab.id) it.copy(content = formatted) else it }, notice = CodeNotice("code.page.formatDone", level = CodeNotice.Level.SUCCESS)) }
            scheduleSessionSave()
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(notice = CodeNotice(text = e.say(), level = CodeNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(busy = null) }
        }
    }

    /** Debug: lint or syntax-check the file and list the problems on the Output card. */
    fun debug(words: DebugWords) = viewModelScope.launch {
        val c = client() ?: return@launch
        val tab = _state.value.current?.takeIf { it.content.isNotEmpty() } ?: return@launch
        _state.update { it.copy(busy = "debug", notice = CodeNotice("code.page.analyzing")) }
        try {
            val r = c.on(c.codeEditor, "/api/code-execution/lint") {
                lint(buildJsonObject { put("code", tab.content); put("language", tab.language); put("options", buildJsonObject { put("strict", false); put("rules", JsonObject(emptyMap())) }) })
            }
            val score = (r.score as? JsonPrimitive)?.contentOrNull ?: "0"
            val issues = r.errors.map { "error" to it } + r.warnings.map { "warning" to it }
            val lines = issues.map { (k, i) -> "$k line ${i.line}:${i.column ?: 1} ${i.code?.let { "[$it] " }.orEmpty()}${i.message.orEmpty()}" } + listOfNotNull(r.note?.takeIf { it.isNotBlank() })
            out(
                if (r.errors.isNotEmpty()) "error" else if (issues.isNotEmpty()) "warning" else "output",
                r.tool?.let { words.labelTool(it) } ?: words.label,
                if (lines.isEmpty()) words.noProblems else lines.joinToString("\n"),
            )
            _state.update { it.copy(notice = CodeNotice(if (r.tool != null) "code.page.analysisDoneTool" else "code.page.analysisDone", mapOf("tool" to r.tool, "score" to score), level = CodeNotice.Level.SUCCESS)) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            out("error", words.label, e.say())
            _state.update { it.copy(notice = CodeNotice(text = e.say(), level = CodeNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(busy = null) }
        }
    }

    // ---- Search and replace over the open tabs (SearchCard) ----

    data class Hit(val tab: Int, val name: String, val line: Int, val text: String)

    fun search(term: String): List<Hit> {
        if (term.isBlank()) return emptyList()
        val q = term.lowercase()
        return _state.value.tabs.flatMapIndexed { ti, t ->
            t.content.lines().mapIndexedNotNull { li, line -> if (line.lowercase().contains(q)) Hit(ti, t.name.ifEmpty { "untitled" }, li + 1, line.trim()) else null }
        }
    }

    /** Replace every case-insensitive match in the editable tabs; nothing is saved until Save. */
    fun replaceAll(term: String, replacement: String): Pair<Int, Int> {
        if (term.isEmpty()) return 0 to 0
        val pattern = Regex(Regex.escape(term), RegexOption.IGNORE_CASE)
        var replaced = 0; var files = 0
        _state.update { st ->
            st.copy(tabs = st.tabs.map { t ->
                if (!t.editable) return@map t
                val n = pattern.findAll(t.content).count()
                if (n == 0) return@map t
                replaced += n; files += 1
                t.copy(content = t.content.replace(pattern) { replacement })
            })
        }
        if (replaced > 0) scheduleSessionSave()
        return replaced to files
    }

    override fun onCleared() {
        flushSession()
    }

    companion object {
        private val flushScope = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + Dispatchers.IO)
        const val SESSION_SAVE_MS = 3_000L
        const val NO_OUTPUT = "\u0000no-output"

        /** The checkout's mount path ("/__repo__/backend/app.py") as a repo-relative path. */
        fun repoRelative(path: String): String = path.removePrefix("/__repo__").trimStart('/').let { if (it == ".") "" else it }
    }
}

/** The Debug result's words, resolved by the screen. */
data class DebugWords(val label: String, val labelTool: (String) -> String, val noProblems: String)
