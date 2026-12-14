package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.McpAuditEntryDto
import com.guaardvark.mobile.net.McpForm
import com.guaardvark.mobile.net.McpServerDetailDto
import com.guaardvark.mobile.net.McpServerDto
import com.guaardvark.mobile.net.McpStatusDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

data class McpDialog(val form: McpForm, val isEdit: Boolean, val saving: Boolean = false, val error: GxError? = null)

data class McpUiState(
    val machine: SavedMachine? = null,
    val status: McpStatusDto? = null,
    val servers: List<McpServerDto> = emptyList(),
    val configErrors: List<String> = emptyList(),
    val loading: Boolean = true,
    /** A refusal replaces the page and stops the polling, as the web page does. */
    val refused: GxError.Refused? = null,
    val message: Msg? = null,
    val busy: Set<String> = emptySet(),
    val expanded: String? = null,
    val detail: McpServerDetailDto? = null,
    val detailError: GxError? = null,
    val showAudit: Boolean = false,
    val audit: List<McpAuditEntryDto> = emptyList(),
    val dialog: McpDialog? = null,
    val removing: McpServerDto? = null,
)

/**
 * MCPServersSection.jsx on the phone: the status pills, the servers with status and tools, each
 * server's tools with their policy, its last error and stderr, connect and disconnect, add and edit
 * (the whole definition), remove with its confirmation, reload config, and the recent MCP calls.
 * The page re-reads every 15 s; so does this while it is on screen.
 */
@HiltViewModel
class McpViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(McpUiState())
    val state: StateFlow<McpUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { McpUiState(machine = m) }
        return c
    }

    /** refresh: status and servers together. */
    suspend fun load() {
        val c = client() ?: return
        try {
            val st = viewModelScope.async { c.on(c.mcp, "/api/automation/mcp/status") { status() } }
            val list = viewModelScope.async { c.on(c.mcp, "/api/automation/mcp/servers") { servers() } }
            val l = list.await()
            _state.update { it.copy(loading = false, status = st.await(), servers = l.servers, configErrors = l.configErrors, refused = null) }
        } catch (e: GxError) {
            _state.update {
                if (e is GxError.Refused) it.copy(loading = false, refused = e)
                else it.copy(loading = false, message = Msg.of("settingsAccess.mcp.loadFailed", "error" to (e.message ?: ""), error = true))
            }
        }
    }

    /** One timed read; skipped while refused, as the page stops polling until the browser signs in. */
    suspend fun poll() {
        if (_state.value.refused == null) load()
        _state.value.expanded?.let { if (_state.value.refused == null) loadDetail(it, quiet = true) }
    }

    fun refresh() = pulls.pull {
        _state.update { it.copy(refused = null) }
        load()
        _state.value.expanded?.let { loadDetail(it, quiet = true) }
        if (_state.value.showAudit) loadAudit()
    }

    fun dismissMessage() = _state.update { it.copy(message = null) }

    private fun withBusy(name: String, ok: Msg?, call: suspend (GxClient) -> Any?) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = it.busy + name, message = null) }
        try {
            call(c)
            if (ok != null) _state.update { it.copy(message = ok) }
        } catch (e: GxError) {
            _state.update { it.copy(message = Msg.raw(e.message ?: "", error = true), refused = (e as? GxError.Refused) ?: it.refused) }
        } finally {
            _state.update { it.copy(busy = it.busy - name) }
            load()
            _state.value.expanded?.let { loadDetail(it, quiet = true) }
        }
    }

    fun connect(s: McpServerDto) = withBusy(s.name, Msg.of("settingsAccess.mcp.connectedTo", "name" to s.name)) { c ->
        c.on(c.mcp, "/api/automation/mcp/connect") { connect(buildJsonObject { put("server", s.name) }) }
    }

    fun disconnect(s: McpServerDto) = withBusy(s.name, null) { c ->
        c.on(c.mcp, "/api/automation/mcp/disconnect") { disconnect(buildJsonObject { put("server", s.name) }) }
    }

    fun reload() = withBusy("_reload", Msg.of("settingsAccess.mcp.reloaded")) { c ->
        c.on(c.mcp, "/api/automation/mcp/reload-config") { reload() }
    }

    fun askRemove(s: McpServerDto?) = _state.update { it.copy(removing = s) }

    fun confirmRemove() {
        val s = _state.value.removing ?: return
        _state.update { it.copy(removing = null, expanded = if (it.expanded == s.name) null else it.expanded) }
        withBusy(s.name, Msg.of("settingsAccess.mcp.removed", "name" to s.name)) { c ->
            c.on(c.mcp, "/api/automation/mcp/servers/${s.name}") { delete(s.name) }
        }
    }

    // --- tools of one server ---

    fun toggleExpanded(name: String) {
        val open = _state.value.expanded != name
        _state.update { it.copy(expanded = if (open) name else null, detail = null, detailError = null) }
        if (open) viewModelScope.launch { loadDetail(name, quiet = false) }
    }

    private suspend fun loadDetail(name: String, quiet: Boolean) {
        val c = client() ?: return
        try {
            val d = c.on(c.mcp, "/api/automation/mcp/servers/$name") { server(name) }.server
            if (_state.value.expanded == name) _state.update { it.copy(detail = d, detailError = null) }
        } catch (e: GxError) {
            if (!quiet && _state.value.expanded == name) _state.update { it.copy(detailError = e) }
        }
    }

    // --- recent activity ---

    fun toggleAudit() {
        val show = !_state.value.showAudit
        _state.update { it.copy(showAudit = show) }
        if (show) viewModelScope.launch { loadAudit() }
    }

    private suspend fun loadAudit() {
        val c = client() ?: return
        val entries = runCatching { c.on(c.mcp, "/api/automation/mcp/audit-log") { audit(25) }.entries }.getOrDefault(emptyList())
        _state.update { it.copy(audit = entries) }
    }

    // --- the dialog ---

    fun openAdd() = _state.update { it.copy(dialog = McpDialog(McpForm(), isEdit = false)) }

    fun openEdit(name: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val d = c.on(c.mcp, "/api/automation/mcp/servers/$name") { server(name) }.server
            _state.update { it.copy(dialog = McpDialog(McpForm.of(name, d?.definition ?: kotlinx.serialization.json.JsonObject(emptyMap())), isEdit = true)) }
        } catch (e: GxError) {
            _state.update { it.copy(message = Msg.raw(e.message ?: "", error = true), refused = (e as? GxError.Refused) ?: it.refused) }
        }
    }

    fun closeDialog() = _state.update { it.copy(dialog = null) }

    fun edit(change: (McpForm) -> McpForm) = _state.update { s -> s.copy(dialog = s.dialog?.let { it.copy(form = change(it.form)) }) }

    fun save() = viewModelScope.launch {
        val d = _state.value.dialog ?: return@launch
        val name = d.form.name.trim()
        if (name.isEmpty() || d.form.command.isBlank()) return@launch
        val c = client() ?: return@launch
        _state.update { s -> s.copy(dialog = s.dialog?.copy(saving = true, error = null)) }
        try {
            c.on(c.mcp, "/api/automation/mcp/servers/$name") { save(name, d.form.definition()) }
            _state.update { it.copy(dialog = null, message = Msg.of("settingsAccess.mcp.saved", "name" to name)) }
            load()
        } catch (e: GxError) {
            _state.update { s -> s.copy(dialog = s.dialog?.copy(saving = false, error = e)) }
        }
    }
}
