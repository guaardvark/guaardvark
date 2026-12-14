package com.guaardvark.mobile.ui.plugins

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GpuSnapshotDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.PluginActionDto
import com.guaardvark.mobile.net.PluginDto
import com.guaardvark.mobile.net.PluginsDto
import com.guaardvark.mobile.net.VramDto
import com.guaardvark.mobile.net.gpuConflict
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import javax.inject.Inject

/** A line the Plugins page shows in its snackbar: a web UI key with arguments, or the machine's words. */
data class PluginNotice(val key: String? = null, val text: String? = null, val args: Map<String, Any?> = emptyMap(), val error: Boolean = false)

data class PluginsUiState(
    val machine: SavedMachine? = null,
    val plugins: List<PluginDto> = emptyList(),
    val loading: Boolean = true,
    val vram: VramDto? = null,
    val error: GxError? = null,
    /** The plugin whose start or stop is in flight. */
    val busy: String? = null,
    val notice: PluginNotice? = null,
    /** After ComfyUI went off with Ollama enabled but down (PluginsPage.jsx: showRestartOllama). */
    val offerOllama: Boolean = false,
)

/**
 * PluginsPage.jsx on the phone: the list (GET /api/plugins, then plugins:status pushes), the
 * VRAM budget (GET /api/gpu/memory/status, then gpu:status), and the card switch: on starts the
 * plugin (enabling it first when disabled), off disables it, which stops it and keeps it off.
 */
@HiltViewModel
class PluginsViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(PluginsUiState())
    val state: StateFlow<PluginsUiState> = _state.asStateFlow()
    private var live: Job? = null
    private var tick: Job? = null

    private suspend fun client(): GxClient? {
        val m = _state.value.machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { m -> _state.update { it.copy(machine = m) } } ?: return null
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            launch { load(c) }
            launch {
                runCatching { c.call("/api/gpu/memory/status") { gpuMemoryStatus() } }.getOrNull()?.vram
                    ?.let { v -> _state.update { it.copy(vram = v) } }
            }
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            socket.connect()
            socket.emitSticky("subscribe_plugins", "subscribe_plugins")
            socket.emitSticky("subscribe_gpu", "subscribe_gpu")
            launch {
                socket.on("plugins:status").collect { arg ->
                    val p = decode(arg, PluginsDto.serializer()) ?: return@collect
                    if (_state.value.busy == null) setPlugins(p.plugins)
                }
            }
            launch {
                socket.on("gpu:status").collect { arg ->
                    decode(arg, GpuSnapshotDto.serializer())?.vram?.let { v -> _state.update { it.copy(vram = v) } }
                }
            }
        }
    }

    private fun <T> decode(arg: Any?, s: kotlinx.serialization.KSerializer<T>): T? =
        (arg as? JSONObject)?.toString()?.let { runCatching { GxJson.decodeFromString(s, it) }.getOrNull() }

    private suspend fun load(c: GxClient): List<PluginDto>? = try {
        val list = c.on(c.plugins, "/api/plugins") { list() }.data?.plugins.orEmpty()
        setPlugins(list)
        _state.update { it.copy(loading = false, error = null) }
        list
    } catch (e: GxError) {
        _state.update { it.copy(loading = false, error = e) }
        null
    }

    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    /** Pull to refresh, and the page's Refresh: the plugin list and the VRAM budget read again. */
    fun refresh() = pulls.pull {
        val c = client() ?: return@pull
        kotlinx.coroutines.coroutineScope {
            launch { load(c) }
            launch {
                runCatching { c.call("/api/gpu/memory/status") { gpuMemoryStatus() } }.getOrNull()?.vram
                    ?.let { v -> _state.update { it.copy(vram = v) } }
            }
        }
    }

    private fun setPlugins(list: List<PluginDto>) {
        _state.update { it.copy(plugins = list) }
        if (list.any { it.cooldownRemaining > 0 } && tick?.isActive != true) {
            // The page counts cooldowns down locally once a second instead of asking again.
            tick = viewModelScope.launch {
                while (_state.value.plugins.any { it.cooldownRemaining > 0 }) {
                    delay(1000)
                    _state.update { s -> s.copy(plugins = s.plugins.map { it.copy(cooldownRemaining = (it.cooldownRemaining - 1).coerceAtLeast(0.0)) }) }
                }
            }
        }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    fun dismissOllama() = _state.update { it.copy(offerOllama = false) }

    /** The switch: on starts, off disables (PluginCard's onChange). */
    fun toggle(p: PluginDto) = if (p.enabled) act(p.id, Action.DISABLE) else act(p.id, Action.START)

    fun startOllama() = viewModelScope.launch {
        _state.update { it.copy(offerOllama = false) }
        act(OLLAMA, Action.START, ollamaPrompt = true).join()
    }

    enum class Action(val wire: String) { START("start"), STOP("stop"), DISABLE("disable") }

    private fun act(id: String, action: Action, ollamaPrompt: Boolean = false) = viewModelScope.launch {
        val c = client() ?: return@launch
        val plugins = _state.value.plugins
        val target = plugins.firstOrNull { it.id == id }
        if (action == Action.START) {
            gpuConflict(plugins, id)?.let { other ->
                _state.update { it.copy(notice = PluginNotice("plugins.page.gpuConflict", args = mapOf("other" to other.label, "requested" to (target?.label ?: id)))) }
            }
        }
        val shown = if (action == Action.START) "starting" else "stopping"
        _state.update { s -> s.copy(busy = id, plugins = s.plugins.map { if (it.id == id) it.copy(status = shown) else it }) }
        try {
            val r = when (action) {
                Action.START -> {
                    if (target?.enabled == false) c.on(c.plugins, "/api/plugins/$id/enable") { enable(id) }
                    c.on(c.plugins, "/api/plugins/$id/start") { start(id) }
                }
                Action.STOP -> c.on(c.plugins, "/api/plugins/$id/stop") { stop(id) }
                Action.DISABLE -> c.on(c.plugins, "/api/plugins/$id/disable") { disable(id) }
            }
            val data = r.data ?: PluginActionDto()
            if (data.gated) {
                val cd = data.cooldownRemaining?.let { kotlin.math.ceil(it).toInt() }
                val msg = data.error
                _state.update { s ->
                    s.copy(
                        notice = if (cd != null) PluginNotice("plugins.page.gatedWait", args = mapOf("message" to msg, "seconds" to cd))
                        else PluginNotice(key = if (msg == null) "plugins.page.coolingDown" else null, text = msg),
                    )
                }
            } else {
                val okKey = if (ollamaPrompt) "plugins.page.ollamaStarted" else "plugins.page.actionSucceeded.${action.wire}"
                _state.update { it.copy(notice = PluginNotice(key = if (r.message == null || ollamaPrompt) okKey else null, text = r.message.takeUnless { ollamaPrompt })) }
            }
        } catch (e: GxError) {
            val failKey = if (ollamaPrompt) "plugins.page.ollamaStartFailed" else "plugins.page.actionFailed.${action.wire}"
            _state.update {
                it.copy(
                    error = e as? GxError.Refused ?: it.error,
                    notice = PluginNotice(key = if ((e as? GxError.Server)?.serverMessage == null) failKey else null, text = (e as? GxError.Server)?.serverMessage, error = true),
                )
            }
        } finally {
            _state.update { it.copy(busy = null) }
            val list = load(c)
            if (!ollamaPrompt && id == "comfyui" && (action == Action.STOP || action == Action.DISABLE)) {
                val ollama = list?.firstOrNull { it.id == OLLAMA }
                if (ollama != null && ollama.enabled && ollama.status != "running") _state.update { it.copy(offerOllama = true) }
            }
        }
    }

    companion object {
        const val OLLAMA = "ollama"
    }
}
