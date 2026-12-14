package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ToolDto
import com.guaardvark.mobile.net.ToolForm
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** The test dialog: values as typed, then the response or the refusal. */
data class ToolTestRun(
    val tool: ToolDto,
    val values: Map<String, String>,
    val running: Boolean = false,
    val result: JsonObject? = null,
    val failure: GxError? = null,
)

data class ToolsUiState(
    val machine: SavedMachine? = null,
    val tools: List<ToolDto> = emptyList(),
    val categories: Map<String, List<String>> = emptyMap(),
    val loading: Boolean = true,
    val error: GxError? = null,
    val schemaFormat: String = "xml",
    val schemas: String? = null,
    val notice: Msg? = null,
    val test: ToolTestRun? = null,
)

/**
 * ToolsPage.jsx on the phone: the tool registry with search and sort, each tool's parameters, the
 * categories, the schemas as XML or JSON with Copy All, and the test dialog, which runs a tool
 * for real with the page's warning for tools chat would ask about first. No live feed on the page.
 */
@HiltViewModel
class ToolsViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(ToolsUiState())
    val state: StateFlow<ToolsUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var schemaJob: Job? = null

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { ToolsUiState(machine = m) }
        return c
    }

    private suspend fun load() {
        val c = client() ?: return
        _state.update { it.copy(loading = true) }
        // The categories are a side read: the page carries on without them.
        val cats = viewModelScope.async { runCatching { c.on(c.tools, "/api/tools/categories") { categories() }.categories }.getOrNull() }
        try {
            val r = c.on(c.tools, "/api/tools") { list() }
            if (r.success) _state.update { it.copy(loading = false, error = null, tools = r.tools) }
            else _state.update { it.copy(loading = false, error = GxError.Server(500, r.error, null, null)) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
        }
        cats.await()?.let { m -> _state.update { it.copy(categories = m) } }
        loadSchemas(_state.value.schemaFormat)
    }

    fun start() = viewModelScope.launch { load() }
    fun refresh() = pulls.pull { load() }

    fun setFormat(format: String) {
        _state.update { it.copy(schemaFormat = format, schemas = null) }
        viewModelScope.launch { loadSchemas(format) }
    }

    private fun loadSchemas(format: String) {
        schemaJob?.cancel()
        schemaJob = viewModelScope.launch {
            val c = client() ?: return@launch
            val text = runCatching { c.on(c.tools, "/api/tools/schemas") { schemas(format) }.schemas }.getOrNull()
            if (_state.value.schemaFormat == format) _state.update { it.copy(schemas = text ?: it.schemas) }
        }
    }

    fun notify(m: Msg?) = _state.update { it.copy(notice = m) }

    fun openTest(t: ToolDto?) = _state.update { it.copy(test = t?.let { ToolTestRun(it, ToolForm.initial(it)) }) }

    fun setValue(name: String, v: String) = _state.update { s -> s.copy(test = s.test?.let { it.copy(values = it.values + (name to v)) }) }

    fun execute() = viewModelScope.launch {
        val t = _state.value.test ?: return@launch
        if (ToolForm.missing(t.tool, t.values).isNotEmpty()) return@launch
        val c = client() ?: return@launch
        _state.update { s -> s.copy(test = s.test?.copy(running = true, result = null, failure = null)) }
        try {
            val r = c.on(c.tools, "/api/tools/execute") {
                execute(buildJsonObject { put("tool_name", t.tool.name); put("parameters", ToolForm.body(t.tool, t.values)) })
            }
            val ok = (r["success"] as? kotlinx.serialization.json.JsonPrimitive)?.content == "true" && ToolForm.succeeded(r)
            _state.update { s ->
                s.copy(
                    test = s.test?.copy(running = false, result = r),
                    notice = if (ok) Msg.of("tools.test.succeeded") else ToolForm.error(r)?.let { Msg.raw(it, error = true) } ?: Msg.of("tools.test.executionFailed", error = true),
                )
            }
        } catch (e: GxError) {
            _state.update { s -> s.copy(test = s.test?.copy(running = false, failure = e)) }
        }
    }
}
