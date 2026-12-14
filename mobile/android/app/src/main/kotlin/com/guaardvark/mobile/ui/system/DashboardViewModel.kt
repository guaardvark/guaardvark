package com.guaardvark.mobile.ui.system

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ActiveJobsDto
import com.guaardvark.mobile.net.AdvisorStatus
import com.guaardvark.mobile.net.FailedTaskDto
import com.guaardvark.mobile.net.FamilyNode
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.RefusalParser
import com.guaardvark.mobile.net.celeryCounts
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.json.JSONObject
import javax.inject.Inject

/** One service read: what it answered, or why not. [down] is a health_status_change with status down. */
data class ServiceRead(val data: JsonObject? = null, val error: GxError? = null, val down: String? = null, val loading: Boolean = true) {
    val healthy: Boolean get() = data != null && error == null && down == null
}

/** A snackbar line: a devTools.* key with arguments, or the machine's words. */
data class DashNotice(val key: String? = null, val args: Map<String, Any?> = emptyMap(), val text: String? = null, val level: Level = Level.INFO) {
    enum class Level { INFO, SUCCESS, WARNING, ERROR }
}

data class DashboardUiState(
    val machine: SavedMachine? = null,
    val backend: ServiceRead = ServiceRead(),
    val database: ServiceRead = ServiceRead(),
    val celery: ServiceRead = ServiceRead(),
    val redis: ServiceRead = ServiceRead(),
    /** Active and queued Celery tasks across workers; null when the read failed. */
    val celeryTasks: Pair<Int, Int>? = null,
    val failedTasks: List<FailedTaskDto> = emptyList(),
    val jobs: ActiveJobsDto = ActiveJobsDto(),
    val logs: String = "",
    val logsError: GxError? = null,
    val logsLoading: Boolean = false,
    val selfTest: String? = null,
    val selfTestRunning: Boolean = false,
    val cleaning: Boolean = false,
    val indexing: Boolean = false,
    val family: List<FamilyNode>? = null,
    val familyError: GxError? = null,
    val advisor: AdvisorStatus? = null,
    val familyLoading: Boolean = false,
    val notice: DashNotice? = null,
    /** An action the machine refused for want of a key: shown with Add key. */
    val refusal: GxError.Refused? = null,
)

/**
 * DevToolsPage.jsx on the phone: the four health reads with health_status_change for Celery,
 * failed tasks, Celery's queue, progress jobs with stuck-job cleanup and entity indexing, the
 * self-test, the service restart, the backend log tail every 5 s, the Family Network and the
 * performance figures. The page refreshes the non-health parts every 5 minutes; so does this.
 */
@HiltViewModel
class DashboardViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(DashboardUiState())
    val state: StateFlow<DashboardUiState> = _state.asStateFlow()
    private var live: Job? = null

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            launch { fetchAll(c) }
            launch {
                while (true) {
                    fetchLogs(c)
                    delay(LOG_POLL_MS)
                }
            }
            launch {
                while (true) {
                    delay(SLOW_POLL_MS)
                    fetchNonHealth(c)
                }
            }
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            socket.connect()
            socket.emitSticky("subscribe_health", "subscribe_health")
            socket.on("health_status_change").collect { arg ->
                val o = arg as? JSONObject ?: return@collect
                if (o.optString("service") != "celery") return@collect
                val details = o.optJSONObject("details")?.toString()?.let { runCatching { GxJson.parseToJsonElement(it) as? JsonObject }.getOrNull() }
                _state.update {
                    if (com.guaardvark.mobile.net.serviceAnswers(o.optString("status"))) it.copy(celery = ServiceRead(details ?: JsonObject(emptyMap()), loading = false))
                    else it.copy(celery = ServiceRead(down = details?.get("error")?.let { e -> (e as? JsonPrimitive)?.content } ?: SERVICE_DOWN, loading = false))
                }
            }
        }
    }

    fun refreshAll() = viewModelScope.launch { client()?.let { fetchAll(it) } }

    private suspend fun read(block: suspend () -> JsonObject): ServiceRead = try {
        ServiceRead(block(), loading = false)
    } catch (e: GxError) {
        ServiceRead(error = e, loading = false)
    }

    private suspend fun fetchAll(c: GxClient) = coroutineScope {
        val b = async { read { c.on(c.ops, "/api/health") { health() } } }
        val d = async { read { c.on(c.ops, "/api/health/db") { healthDb() } } }
        val ce = async { read { c.on(c.ops, "/api/health/celery") { healthCelery() } } }
        val r = async { read { c.on(c.ops, "/api/health/redis") { healthRedis() } } }
        val rest = async { fetchNonHealth(c) }
        _state.update { it.copy(backend = b.await(), database = d.await(), celery = ce.await(), redis = r.await()) }
        rest.await()
    }

    private suspend fun fetchNonHealth(c: GxClient) = coroutineScope {
        val failed = async { runCatching { c.on(c.dashboard, "/api/tasks") { tasks("failed") }.take(5) }.getOrDefault(emptyList()) }
        val celery = async { runCatching { celeryCounts(c.on(c.dashboard, "/api/celery/tasks") { celeryTasks() }) }.getOrNull() }
        val jobs = async { runCatching { c.on(c.dashboard, "/api/meta/active_jobs") { activeJobs() } }.getOrDefault(ActiveJobsDto()) }
        _state.update { it.copy(failedTasks = failed.await(), celeryTasks = celery.await(), jobs = jobs.await()) }
    }

    fun refreshLogs() = viewModelScope.launch { client()?.let { fetchLogs(it) } }

    private suspend fun fetchLogs(c: GxClient) {
        _state.update { it.copy(logsLoading = true) }
        try {
            val text = withContext(Dispatchers.IO) { c.on(c.dashboard, "/api/logs/tail") { logTail(100) }.use { it.string() } }
            _state.update { it.copy(logs = text, logsError = null, logsLoading = false) }
        } catch (e: GxError) {
            _state.update { it.copy(logs = "", logsError = e, logsLoading = false) }
        }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    private fun refused(e: GxError): Boolean {
        if (e !is GxError.Refused) return false
        _state.update { it.copy(refusal = e) }
        return true
    }

    fun clearRefusal() = _state.update { it.copy(refusal = null) }

    fun selfTest() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(selfTestRunning = true, selfTest = null) }
        try {
            val body = buildJsonObject { put("mode", "basic"); put("include_legacy", true) }
            val r = c.on(c.dashboard, "/api/meta/selftest") { selfTest(body) }
            val shown: JsonElement = r["results"] ?: r
            _state.update { it.copy(selfTest = PRETTY.encodeToString(JsonElement.serializer(), shown), notice = DashNotice("devTools.selfTest.complete", level = DashNotice.Level.SUCCESS)) }
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = DashNotice("devTools.selfTest.failed", mapOf("error" to message(e)), level = DashNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(selfTestRunning = false) }
        }
    }

    fun cleanupStuck() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(cleaning = true, notice = DashNotice("devTools.cleanup.running")) }
        try {
            val r = c.on(c.dashboard, "/api/meta/cleanup_stuck_jobs") { cleanupStuck() }
            if (r.error != null) throw GxError.Server(200, r.error)
            _state.update {
                it.copy(notice = DashNotice(
                    "devTools.cleanup.result", mapOf("message" to r.message, "cleaned" to r.cleanedCount, "found" to r.stuckJobsFound),
                    level = if (r.cleanedCount > 0) DashNotice.Level.SUCCESS else DashNotice.Level.INFO,
                ))
            }
            fetchAll(c)
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = DashNotice("devTools.cleanup.failed", mapOf("error" to message(e)), level = DashNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(cleaning = false) }
        }
    }

    fun indexEntities() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(indexing = true, notice = DashNotice("devTools.entityIndexing.running")) }
        try {
            val r = c.on(c.dashboard, "/api/entity-indexing/index-all") { indexEntities() }
            val n = r.results
            val notice = if (r.success && n != null) {
                val args = mapOf("total" to n.clients + n.projects + n.websites + n.tasks, "clients" to n.clients, "projects" to n.projects, "websites" to n.websites, "tasks" to n.tasks, "errors" to n.errors)
                if (n.errors > 0) DashNotice("devTools.entityIndexing.completedWithErrors", args, level = DashNotice.Level.WARNING)
                else DashNotice("devTools.entityIndexing.completed", args, level = DashNotice.Level.SUCCESS)
            } else {
                DashNotice(key = if (r.error == null) "devTools.entityIndexing.failed" else null, text = r.error, level = DashNotice.Level.ERROR)
            }
            _state.update { it.copy(notice = notice) }
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = DashNotice("devTools.entityIndexing.failedWithError", mapOf("error" to message(e)), level = DashNotice.Level.ERROR)) }
        } finally {
            _state.update { it.copy(indexing = false) }
        }
    }

    /** Reached only after the confirmation. Reads the answer's status and closes the stream at once. */
    fun restartServices() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(notice = DashNotice("devTools.restart.starting")) }
        try {
            val r = withContext(Dispatchers.IO) {
                c.dashboard.restartServices().also { resp -> runCatching { resp.body()?.close() } }
            }
            if (!r.isSuccessful) {
                val body = withContext(Dispatchers.IO) { r.errorBody()?.string() }
                throw RefusalParser.parse(r.code(), body, "/api/reboot")
            }
            _state.update { it.copy(notice = DashNotice("devTools.restart.restarting", level = DashNotice.Level.WARNING)) }
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = DashNotice("devTools.restart.failed", mapOf("error" to message(e)), level = DashNotice.Level.ERROR)) }
        } catch (t: Throwable) {
            if (t is kotlinx.coroutines.CancellationException) throw t
            val e = GxError.from(t)
            _state.update { it.copy(notice = DashNotice("devTools.restart.failed", mapOf("error" to message(e)), level = DashNotice.Level.ERROR)) }
        }
    }

    fun loadFamily() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(familyLoading = true) }
        coroutineScope {
            val nodes = async {
                try {
                    FamilyNode.list(c.on(c.dashboard, "/api/interconnector/nodes") { familyNodes() }) to null
                } catch (e: GxError) {
                    emptyList<FamilyNode>() to e
                }
            }
            val advisor = async { runCatching { AdvisorStatus.of(c.on(c.dashboard, "/api/claude/status") { advisorStatus() }) }.getOrNull() }
            val (list, err) = nodes.await()
            _state.update { it.copy(family = list, familyError = err, advisor = advisor.await(), familyLoading = false) }
        }
    }

    private fun message(e: GxError): String = when (e) {
        is GxError.Refused -> e.serverMessage
        is GxError.Server -> e.serverMessage ?: "HTTP ${e.status}"
        else -> e.message ?: e.javaClass.simpleName
    }

    companion object {
        /** The page's log refresh. */
        const val LOG_POLL_MS = 5_000L
        /** The page's refresh of tasks, the queue and progress jobs. */
        const val SLOW_POLL_MS = 300_000L
        const val SERVICE_DOWN = "service_down"
        private val PRETTY = Json { prettyPrint = true }
    }
}
