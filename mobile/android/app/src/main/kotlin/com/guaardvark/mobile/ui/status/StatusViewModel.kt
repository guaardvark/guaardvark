package com.guaardvark.mobile.ui.status

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GpuSnapshotDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.KillResultDto
import com.guaardvark.mobile.net.MetricsDto
import com.guaardvark.mobile.net.SystemStatusDto
import com.guaardvark.mobile.net.asText
import dagger.hilt.android.lifecycle.HiltViewModel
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
import kotlinx.serialization.json.JsonObject
import org.json.JSONObject
import javax.inject.Inject

/** One point of the 30 s history graph SystemMetricsModal draws. */
data class MetricPoint(val utl: Double?, val mem: Double?)

/** One service's health, from its REST read or a health_status_change event. */
data class ServiceHealth(val service: String, val status: String, val detail: String? = null)

data class StatusUiState(
    val machine: SavedMachine? = null,
    val metrics: MetricsDto? = null,
    val metricsError: GxError? = null,
    val gpuHistory: List<MetricPoint> = emptyList(),
    val cpuHistory: List<MetricPoint> = emptyList(),
    val gpu: GpuSnapshotDto? = null,
    val health: List<ServiceHealth> = emptyList(),
    val killOpen: Boolean = false,
    val systemStatus: SystemStatusDto? = null,
    val killResult: KillResultDto? = null,
    val killBusy: Boolean = false,
    val killError: String? = null,
    val killRefusal: GxError.Refused? = null,
)

/** MAX_HISTORY_POINTS in SystemMetricsModal: 30 s at 500 ms. */
const val HISTORY_POINTS = 60

/** The web UI's METRICS_POLL_INTERVAL_MS default. */
const val METRICS_POLL_MS = 500L

/**
 * GPU and system status: /api/meta/metrics at the web UI's rate while the screen
 * is shown, the GPU registry from subscribe_gpu (gpu:status), service health from
 * the HealthContext reads and subscribe_health (health_status_change), and the
 * kill switch (components/modals/KillSwitchModal.jsx).
 */
@HiltViewModel
class StatusViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(StatusUiState())
    val state: StateFlow<StatusUiState> = _state.asStateFlow()
    private var poll: Job? = null
    private var live: Job? = null
    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val m = _state.value.machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { m -> _state.update { it.copy(machine = m) } } ?: return null
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        poll?.cancel()
        live?.cancel()
        if (!active) return
        poll = viewModelScope.launch {
            val c = client() ?: return@launch
            loadHealth(c)
            while (true) {
                try {
                    val m = c.on(c.ops, "/api/meta/metrics") { metrics() }
                    _state.update {
                        it.copy(
                            metrics = m, metricsError = null,
                            gpuHistory = (it.gpuHistory + MetricPoint(m.gpuPercent, m.gpuMem)).takeLast(HISTORY_POINTS),
                            cpuHistory = (it.cpuHistory + MetricPoint(m.cpuPercent, m.cpuMem)).takeLast(HISTORY_POINTS),
                        )
                    }
                } catch (e: GxError) {
                    _state.update { it.copy(metricsError = e) }
                }
                delay(METRICS_POLL_MS)
            }
        }
        live = viewModelScope.launch {
            client() ?: return@launch
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            socket.connect()
            socket.emitSticky("subscribe_gpu", "subscribe_gpu")
            socket.emitSticky("subscribe_health", "subscribe_health")
            launch {
                socket.on("gpu:status").collect { arg ->
                    val g = (arg as? JSONObject)?.toString()?.let { runCatching { GxJson.decodeFromString(GpuSnapshotDto.serializer(), it) }.getOrNull() }
                    if (g != null) _state.update { it.copy(gpu = g) }
                }
            }
            launch {
                socket.on("health_status_change").collect { arg ->
                    val o = arg as? JSONObject ?: return@collect
                    val h = ServiceHealth(o.optString("service"), o.optString("status"), o.optJSONObject("details")?.toString())
                    _state.update { s -> s.copy(health = (s.health.filterNot { it.service == h.service } + h).sortedBy { it.service }) }
                }
            }
        }
    }

    /**
     * Pull to refresh: service health and the GPU registry read again. The metrics are already
     * read every half second while the screen shows (and keep trying while the machine does not
     * answer), so a pull does not ask for them a second time.
     */
    fun pull() = pulls.pull { client()?.let { loadHealth(it, gpuFresh = true) } }

    private suspend fun loadHealth(c: GxClient, gpuFresh: Boolean = false) = kotlinx.coroutines.coroutineScope {
        suspend fun read(name: String, block: suspend () -> JsonObject): ServiceHealth = try {
            val o = block()
            ServiceHealth(name, o["status"].asText() ?: "ok", o["error"].asText() ?: o["message"].asText())
        } catch (e: GxError) {
            ServiceHealth(name, "error", e.message)
        }
        val results = listOf(
            async { read("backend") { c.on(c.ops, "/api/health") { health() } } },
            async { read("database") { c.on(c.ops, "/api/health/db") { healthDb() } } },
            async { read("redis") { c.on(c.ops, "/api/health/redis") { healthRedis() } } },
            async { read("celery") { c.on(c.ops, "/api/health/celery") { healthCelery() } } },
        ).map { it.await() }
        _state.update { it.copy(health = results) }
        runCatching { c.call("/api/gpu/memory/status") { gpuMemoryStatus() } }.getOrNull()?.let { g -> _state.update { it.copy(gpu = if (gpuFresh) g else it.gpu ?: g) } }
    }

    fun openKill(open: Boolean) = _state.update { it.copy(killOpen = open, killError = null, killRefusal = null) }

    private fun killAct(block: suspend (GxClient) -> Unit) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(killBusy = true, killError = null, killRefusal = null) }
        try {
            block(c)
        } catch (e: GxError.Refused) {
            _state.update { it.copy(killRefusal = e) }
        } catch (e: GxError) {
            _state.update { it.copy(killError = e.message) }
        } finally {
            _state.update { it.copy(killBusy = false) }
        }
    }

    fun systemStatus(failed: (String) -> String) = killAct { c ->
        val r = c.on(c.ops, "/api/voice/system-status") { systemStatus() }
        if (r.systemStatus == null) _state.update { it.copy(killError = failed(r.error ?: "")) }
        else _state.update { it.copy(systemStatus = r.systemStatus) }
    }

    fun cleanup() = killAct { c ->
        c.on(c.ops, "/api/voice/cleanup-processes") { cleanup() }
        // KillSwitchModal refreshes the status after a cleanup.
        _state.update { it.copy(systemStatus = c.on(c.ops, "x") { systemStatus() }.systemStatus ?: it.systemStatus) }
    }

    /** POST kill-all-processes; reached only after the confirmation and the strong-auth gate. */
    fun killAll() = killAct { c ->
        val r = c.on(c.ops, "/api/voice/kill-all-processes") { killAll() }
        _state.update { it.copy(killResult = r) }
        delay(2_000)
        _state.update { it.copy(systemStatus = runCatching { c.on(c.ops, "x") { systemStatus() }.systemStatus }.getOrNull() ?: it.systemStatus) }
    }
}
