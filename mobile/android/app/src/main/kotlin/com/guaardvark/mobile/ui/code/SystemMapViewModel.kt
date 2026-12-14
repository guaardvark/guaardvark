package com.guaardvark.mobile.ui.code

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.CodeIndexDto
import com.guaardvark.mobile.net.FindingDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MapCacheDto
import com.guaardvark.mobile.net.NodeMetaDto
import com.guaardvark.mobile.net.SystemMapDto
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
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import org.json.JSONObject
import javax.inject.Inject
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/** One section chip: SystemMapPage's legend, matched against a node's section by prefix. */
data class MapLayer(val key: String, val prefix: String, val hue: Float)

/**
 * The map ready to draw and browse: every module with its section, place on the phone's
 * constellation, what it imports and what imports it, and its findings.
 */
class MapModel(dto: SystemMapDto) {
    val ids: List<String> = (dto.nodeMeta.keys + dto.dependencyGraph.keys).distinct().sorted()
    val index: Map<String, Int> = ids.withIndex().associate { (i, id) -> id to i }
    val meta: Map<String, NodeMetaDto> = dto.nodeMeta
    val imports: Map<String, List<String>> = dto.dependencyGraph
    val importedBy: Map<String, List<String>> = buildMap<String, MutableList<String>> {
        dto.dependencyGraph.forEach { (from, tos) -> tos.forEach { to -> getOrPut(to) { mutableListOf() } += from } }
    }
    val edges: List<Pair<Int, Int>> = dto.dependencyGraph.flatMap { (from, tos) ->
        val a = index[from] ?: return@flatMap emptyList()
        tos.mapNotNull { to -> index[to]?.let { a to it } }
    }
    val edgeCount: Int = dto.dependencyGraph.values.sumOf { it.size }
    val findings: List<FindingDto> = dto.findings
    val cache: MapCacheDto? = dto.cache
    val toolCount: Int = dto.toolGraph?.registeredTools?.size ?: 0
    private fun toolNamesOf(e: kotlinx.serialization.json.JsonElement): String? =
        (e as? JsonPrimitive)?.contentOrNull ?: ((e as? JsonObject)?.get("name") as? JsonPrimitive)?.contentOrNull

    fun pathOf(id: String): String = meta[id]?.path ?: moduleNameToPath(id)
    fun sectionOf(id: String): String = pathToSection(pathOf(id))

    /** path -> module, so findings (which name files) find their module. */
    private val byPath: Map<String, String> = meta.entries.mapNotNull { (id, m) -> m.path?.let { it to id } }.toMap()
    fun moduleForPath(p: String): String? = byPath[p] ?: if (p.endsWith(".py")) p.dropLast(3).replace('/', '.').takeIf { it in index } else null

    /** The modules the registered tools live in: each tool's file, else its name matched as the page matches it. */
    val toolModules: Set<Int> by lazy {
        dto.toolGraph?.registeredTools.orEmpty().mapNotNull { e ->
            val o = e as? JsonObject
            val file = (o?.get("file") as? JsonPrimitive)?.contentOrNull
            file?.let { moduleForPath(it) } ?: toolNamesOf(e)?.let { SystemMapViewModel.findModuleForTool(it, ids) }
        }.mapNotNull { index[it] }.toSet()
    }

    val findingsByModule: Map<String, List<FindingDto>> = buildMap<String, MutableList<FindingDto>> {
        findings.filter { !it.dismissed }.forEach { f -> f.paths.forEach { p -> moduleForPath(p)?.let { getOrPut(it) { mutableListOf() } += f } } }
    }

    /** severityCounts: findings not dismissed, by severity. */
    val severity: Map<String, Int> = findings.filter { !it.dismissed }.groupingBy { it.severity ?: "info" }.eachCount()
    val ghostEndpoints: Int = findings.count { it.kind == "ghost-endpoint" }

    /**
     * Where each module sits on the phone's constellation: each layer is a cluster on a ring,
     * modules spiral out from their cluster's center by the golden angle, the most imported
     * first, so the hubs sit at the hearts of their clusters. Units are arbitrary; the canvas fits them.
     */
    val positions: FloatArray
    val weight: FloatArray
    val layerOf: IntArray

    init {
        val n = ids.size
        positions = FloatArray(n * 2)
        weight = FloatArray(n)
        layerOf = IntArray(n) { i -> LAYERS.indexOfFirst { sectionOf(ids[i]).startsWith(it.prefix) } }
        val groups = ids.indices.groupBy { layerOf[it] }
        val clusterCount = LAYERS.size + 1
        groups.forEach { (layer, members) ->
            val slot = if (layer < 0) LAYERS.size else layer
            val angle = 2 * PI * slot / clusterCount
            val ring = if (layer < 0) 0.0 else 1.0
            val cx = (cos(angle) * ring * 260).toFloat()
            val cy = (sin(angle) * ring * 260).toFloat()
            val sorted = members.sortedByDescending { meta[ids[it]]?.importers ?: 0 }
            sorted.forEachIndexed { k, i ->
                val r = 7f * sqrt(k.toFloat())
                val a = k * GOLDEN
                positions[2 * i] = cx + r * cos(a).toFloat()
                positions[2 * i + 1] = cy + r * sin(a).toFloat()
                weight[i] = (meta[ids[i]]?.importers ?: 0).toFloat()
            }
        }
    }

    companion object {
        private const val GOLDEN = 2.39996323
        /** SystemMapPage's legend: label key, the prefix matched, the hue its canvas gives the section. */
        val LAYERS = listOf(
            MapLayer("api", "backend/api", 195f), MapLayer("services", "backend/services", 207f), MapLayer("utils", "backend/utils", 215f),
            MapLayer("tools", "backend/tools", 187f), MapLayer("tasks", "backend/tasks", 224f), MapLayer("frontend", "frontend/", 209f),
            MapLayer("plugins", "plugins", 230f),
        )

        /** pathUtils.pathToSection. */
        fun pathToSection(path: String?): String {
            if (path.isNullOrEmpty()) return "other"
            if ('/' !in path) return "top-level"
            if (path.startsWith("backend/")) return "backend/" + path.removePrefix("backend/").substringBefore('/')
            if (path.startsWith("frontend/src/")) return "frontend/" + path.removePrefix("frontend/src/").substringBefore('/')
            if (path.startsWith("frontend/")) return "frontend/other"
            for (p in listOf("plugins", "scripts", "cli", "training")) if (path.startsWith("$p/")) return p
            return "other"
        }

        fun moduleNameToPath(name: String) = name.replace('.', '/') + ".py"
    }
}

/** One tool call seen on map:tool_activity, matched to a module where one fits. */
data class MapActivity(val id: Long, val kind: String, val tool: String, val module: String?, val at: Long)

data class SystemMapUiState(
    val machine: SavedMachine? = null,
    val map: MapModel? = null,
    val loading: Boolean = true,
    val computing: Boolean = false,
    val error: String? = null,
    val findings: List<FindingDto> = emptyList(),
    val sevFilter: String = "high,medium",
    val codeIndex: CodeIndexDto? = null,
    val codeIndexError: String? = null,
    val search: String = "",
    val layers: Set<String> = emptySet(),
    val showGhosts: Boolean = false,
    val showTools: Boolean = false,
    val selected: String? = null,
    val answer: String? = null,
    val answerLoading: Boolean = false,
    val activity: List<MapActivity> = emptyList(),
    val dispatchingId: String? = null,
    val notice: CodeNotice? = null,
    val refusal: GxError.Refused? = null,
    /** Bumped to ask the canvas to fly to [selected]. */
    val flyTick: Int = 0,
    val resetTick: Int = 0,
    /** Set when a rebuild was asked for, until the next read of the map says how it stands. */
    val rebuildAsked: Boolean = false,
) {
    val rebuilding: Boolean get() = computing || rebuildAsked || map?.cache?.refreshing == true

    /** Modules whose name contains the search, as the page's search finds its first match. */
    val matches: List<String>
        get() {
            val q = search.trim().lowercase()
            val m = map ?: return emptyList()
            if (q.isEmpty()) return emptyList()
            return m.ids.filter { it.lowercase().contains(q) || m.pathOf(it).lowercase().contains(q) }.take(60)
        }
}

/**
 * SystemMapPage.jsx on the phone: the map (a constellation drawn natively, the section chips, the
 * two overlays, search), the module under the finger with its findings and the module query the
 * chat's Ask runs, ranked findings with Plan fix, Dispatch and Dismiss, the code search index, the
 * rebuild, and live tool activity from map:tool_activity.
 */
@HiltViewModel
class SystemMapViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(SystemMapUiState())
    val state: StateFlow<SystemMapUiState> = _state.asStateFlow()
    val pull = PullRefresh(viewModelScope)
    private var live: Job? = null
    private var poll: Job? = null
    private var indexPoll: Job? = null
    private var activitySeq = 0L

    /** Module -> when it last pulsed, for the canvas. */
    private val _pulses = MutableStateFlow<Map<String, Long>>(emptyMap())
    val pulses: StateFlow<Map<String, Long>> = _pulses.asStateFlow()

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?: return null.also { _state.update { it.copy(loading = false) } }
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) { poll?.cancel(); indexPoll?.cancel(); return }
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            if (_state.value.map == null) launch { load(c) }
            launch { loadFindings(c) }
            launch { loadCodeIndex(c) }
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            runCatching { socket.connect() }
            socket.on("map:tool_activity").collect { arg ->
                val o = arg as? JSONObject ?: return@collect
                val tool = listOf("tool", "tool_name", "name").firstNotNullOfOrNull { k -> o.optString(k).ifBlank { null } } ?: return@collect
                val map = _state.value.map ?: return@collect
                val module = findModuleForTool(tool, map.ids)
                val e = MapActivity(++activitySeq, if (o.optString("kind") == "result") "result" else "call", tool, module, System.currentTimeMillis())
                _state.update { it.copy(activity = (listOf(e) + it.activity).take(30)) }
                if (module != null) _pulses.update { it + (module to e.at) }
            }
        }
    }

    fun refresh() = pull.pull {
        val c = client() ?: return@pull
        load(c); loadFindings(c); loadCodeIndex(c)
    }

    /** load(): the stored map; {status: computing} before the first one exists. */
    private suspend fun load(c: GxClient, quiet: Boolean = false) {
        if (!quiet) _state.update { it.copy(loading = true, error = null) }
        try {
            val dto = c.on(c.systemMap, "/api/system-map/snapshot") { snapshot() }
            when {
                dto.fileCount != null -> {
                    val model = withContext(Dispatchers.Default) { MapModel(dto) }
                    _state.update { it.copy(map = model, computing = false, rebuildAsked = false) }
                }
                dto.status == "computing" -> _state.update { it.copy(computing = true) }
                dto.success == false -> _state.update { it.copy(error = dto.error ?: dto.reason ?: SNAPSHOT_FAILED) }
                else -> _state.update { it.copy(map = withContext(Dispatchers.Default) { MapModel(dto) }) }
            }
        } catch (e: GxError) {
            if (!quiet) {
                if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
                _state.update { it.copy(error = e.say()) }
            }
        } finally {
            if (!quiet) _state.update { it.copy(loading = false) }
        }
        schedulePoll(c)
    }

    /** Ask again every 4 s while the first map or a rebuild is running. */
    private fun schedulePoll(c: GxClient) {
        poll?.cancel()
        if (!_state.value.rebuilding) return
        poll = viewModelScope.launch {
            delay(POLL_MS)
            loadFindings(c)
            load(c, quiet = true)
        }
    }

    private suspend fun loadFindings(c: GxClient) {
        val sev = _state.value.sevFilter
        runCatching { c.on(c.systemMap, "/api/system-map/findings") { findings(sev.ifEmpty { null }) }.findings }.getOrNull()?.let { f ->
            if (_state.value.sevFilter == sev) _state.update { it.copy(findings = f) }
        }
    }

    fun setSevFilter(f: String) {
        _state.update { it.copy(sevFilter = f) }
        viewModelScope.launch { client()?.let { loadFindings(it) } }
    }

    private suspend fun loadCodeIndex(c: GxClient) {
        val ci = runCatching { c.on(c.systemMap, "/api/system-map/code-index") { codeIndex() } }.getOrNull()
        _state.update { it.copy(codeIndex = ci) }
        indexPoll?.cancel()
        if (ci?.running == true) indexPoll = viewModelScope.launch { delay(POLL_MS); loadCodeIndex(c) }
    }

    fun buildCodeIndex() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(codeIndexError = null) }
        try {
            val r = c.on(c.systemMap, "/api/system-map/code-index") { buildCodeIndex() }
            if ((r["success"] as? JsonPrimitive)?.contentOrNull == "false") {
                _state.update { it.copy(codeIndexError = r.str("reason") ?: r.str("error") ?: "") }
            }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(codeIndexError = e.say()) }
        }
        loadCodeIndex(c)
    }

    /** Rebuild the map in the background; the page shows it as rebuilding and polls. */
    fun rebuild() = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            c.on(c.systemMap, "/api/system-map/refresh") { refresh() }
            _state.update { st -> if (st.map == null) st.copy(computing = true) else st.copy(rebuildAsked = true) }
            schedulePoll(c)
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(error = e.say()) }
        }
    }

    fun setSearch(q: String) = _state.update { it.copy(search = q) }
    fun toggleLayer(prefix: String) = _state.update { it.copy(layers = if (prefix in it.layers) it.layers - prefix else it.layers + prefix) }
    fun clearLayers() = _state.update { it.copy(layers = emptySet()) }
    fun toggleGhosts() = _state.update { it.copy(showGhosts = !it.showGhosts) }
    fun toggleTools() = _state.update { it.copy(showTools = !it.showTools) }
    fun resetView() = _state.update { it.copy(resetTick = it.resetTick + 1) }
    fun clearNotice() = _state.update { it.copy(notice = null) }
    fun clearRefusal() = _state.update { it.copy(refusal = null) }

    fun select(id: String?, fly: Boolean = false) = _state.update {
        it.copy(selected = id, answer = null, answerLoading = false, flyTick = if (fly && id != null) it.flyTick + 1 else it.flyTick)
    }

    /** flyToFinding: the first of its files that is on the map. */
    fun locate(f: FindingDto) {
        val m = _state.value.map ?: return
        f.paths.firstNotNullOfOrNull { m.moduleForPath(it) }?.let { select(it, fly = true) }
    }

    /**
     * The web page's Ask opens its chat with /sysmap module <path>, which runs the system_map_query
     * tool; the phone runs the same query and shows its answer under the module.
     */
    fun ask(id: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        val path = _state.value.map?.pathOf(id) ?: return@launch
        _state.update { it.copy(answerLoading = true, answer = null) }
        try {
            val r = c.on(c.systemMap, "/api/system-map/query") { query("module", path) }
            _state.update { it.copy(answer = r.answer ?: r.error.orEmpty(), answerLoading = false) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            _state.update { it.copy(answer = e.say(), answerLoading = false) }
        }
    }

    fun dispatch(f: FindingDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(dispatchingId = f.id) }
        val notice = try {
            val r = c.on(c.systemMap, "/api/system-map/findings/${f.id}/dispatch") { dispatch(f.id, buildJsonObject { put("priority", "medium") }) }
            val reason = r.str("reason") ?: (r["result"] as? JsonObject)?.str("reason")
            when {
                r.str("queued") == "true" -> reason?.let { CodeNotice(text = it) } ?: CodeNotice("systemMap.dispatch.queued")
                r.str("success") == "true" -> reason?.let { CodeNotice(text = it) } ?: CodeNotice("systemMap.dispatch.proposed")
                reason != null -> CodeNotice("systemMap.dispatch.notRun", mapOf("reason" to reason), level = CodeNotice.Level.WARNING)
                else -> CodeNotice("systemMap.dispatch.notRunNoReason", level = CodeNotice.Level.WARNING)
            }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            CodeNotice("systemMap.dispatch.failed", mapOf("error" to e.say()), level = CodeNotice.Level.ERROR)
        }
        _state.update { it.copy(dispatchingId = null, notice = notice) }
    }

    /** Off the list at once; put back from the machine when the dismiss is refused. */
    fun dismiss(f: FindingDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(findings = it.findings.filter { x -> x.id != f.id }) }
        try {
            c.on(c.systemMap, "/api/system-map/findings/${f.id}/dismiss") { dismiss(f.id, buildJsonObject { put("undo", false) }) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            loadFindings(c)
        }
    }

    companion object {
        const val POLL_MS = 4_000L
        const val SNAPSHOT_FAILED = "__snapshot_failed__"

        /** findModuleForTool: a module ending in .<tool>, then with the MCP server prefix dropped, then any containing it. */
        fun findModuleForTool(tool: String, modules: List<String>): String? {
            val candidates = buildList {
                add(tool)
                if ('_' in tool) tool.split('_').let { p -> if (p.size >= 2) add(p.drop(1).joinToString("_")) }
            }
            candidates.forEach { c -> modules.firstOrNull { it.endsWith(".$c") }?.let { return it } }
            candidates.forEach { c -> modules.firstOrNull { it.lowercase().contains(c.lowercase()) }?.let { return it } }
            return null
        }
    }
}

private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull

