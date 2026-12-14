package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.AgentDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** AgentEditDialog's form: text as typed, compared with the agent's own values on Save. */
data class AgentForm(val model: String = "", val maxIterations: String = "", val systemPrompt: String = "") {
    companion object {
        fun of(a: AgentDto?) = AgentForm(a?.model.orEmpty(), a?.maxIterations?.toString().orEmpty(), a?.systemPrompt.orEmpty())
    }
}

/** The Test dialog: what was typed and what came back (the response, or the failure's words). */
data class AgentTestRun(
    val agent: AgentDto,
    val message: String = "",
    val context: String = "{}",
    val running: Boolean = false,
    val result: JsonObject? = null,
    val failure: GxError? = null,
    /** agents.test.invalidContext */
    val badContext: Boolean = false,
)

data class AgentsUiState(
    val machine: SavedMachine? = null,
    val agents: List<AgentDto> = emptyList(),
    val loading: Boolean = true,
    val error: GxError? = null,
    val notice: Msg? = null,
    val actionError: GxError? = null,
    val editingId: String? = null,
    val detail: AgentDto? = null,
    val form: AgentForm = AgentForm(),
    val models: List<String> = emptyList(),
    val saving: Boolean = false,
    val resetTarget: AgentDto? = null,
    val resetting: Boolean = false,
    val test: AgentTestRun? = null,
) {
    val editing: AgentDto? get() = agents.firstOrNull { it.id == editingId }
}

/**
 * AgentsPage.jsx on the phone: the agents by group with their state, the editor (on/off, model,
 * iteration limit, instructions, the tools), reset to default with its confirmation, enable and
 * disable, copy id, and the Test dialog (a real run, or the orchestrator's plan). The page has no
 * live feed; it reloads on Refresh, and the phone also on a pull.
 */
@HiltViewModel
class AgentsViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(AgentsUiState())
    val state: StateFlow<AgentsUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var detailJob: Job? = null

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { AgentsUiState(machine = m) }
        return c
    }

    private suspend fun load() {
        val c = client() ?: return
        _state.update { it.copy(loading = true) }
        try {
            val r = c.on(c.agents, "/api/agents") { list() }
            if (r.success) _state.update { it.copy(loading = false, error = null, agents = r.agents) }
            else _state.update { it.copy(loading = false, error = GxError.Server(500, r.error, null, null)) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    fun start() = viewModelScope.launch { load() }
    fun refresh() = pulls.pull { load() }

    fun dismissNotice() = _state.update { it.copy(notice = null) }
    fun notify(m: Msg) = _state.update { it.copy(notice = m) }
    fun dismissActionError() = _state.update { it.copy(actionError = null) }

    /** replaceAgent: the list keeps its shape, without tools_detail. */
    private fun replace(a: AgentDto) = _state.update { s -> s.copy(agents = s.agents.map { if (it.id == a.id) a.copy(toolsDetail = null) else it }) }

    fun toggle(a: AgentDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val r = c.on(c.agents, "/api/agents/${a.id}/toggle") { toggle(a.id) }
            if (!r.success) {
                _state.update { it.copy(notice = Msg.raw(r.error ?: "", error = true).takeIf { r.error != null } ?: Msg.of("agents.page.toggleFailed", error = true)) }
                return@launch
            }
            val on = r.agent?.enabled ?: r.enabled ?: !a.enabled
            r.agent?.let(::replace) ?: _state.update { s -> s.copy(agents = s.agents.map { if (it.id == a.id) it.copy(enabled = on) else it }) }
            _state.update { s ->
                s.copy(
                    detail = s.detail?.let { if (it.id == a.id) it.copy(enabled = on) else it },
                    notice = Msg.of(if (on) "agents.page.enabled" else "agents.page.disabled", "name" to a.name),
                )
            }
        } catch (e: GxError) {
            _state.update { it.copy(actionError = e) }
        }
    }

    // --- editor ---

    fun openEdit(a: AgentDto) {
        _state.update { it.copy(editingId = a.id, detail = null, form = AgentForm.of(null)) }
        detailJob?.cancel()
        detailJob = viewModelScope.launch {
            val c = client() ?: return@launch
            launch {
                val names = runCatching { c.on(c.chat, "/api/model/list") { models() }.data?.models.orEmpty().map { it.name } }.getOrDefault(emptyList())
                _state.update { it.copy(models = names) }
            }
            try {
                val r = c.on(c.agents, "/api/agents/${a.id}") { get(a.id) }
                val d = r.agent
                if (r.success && d != null) _state.update { if (it.editingId == a.id) it.copy(detail = d, form = AgentForm.of(d)) else it }
                else _state.update { it.copy(notice = r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("agents.edit.loadFailed", error = true)) }
            } catch (e: GxError) {
                _state.update { it.copy(actionError = e) }
            }
        }
    }

    fun closeEdit() {
        detailJob?.cancel()
        _state.update { it.copy(editingId = null, detail = null) }
    }

    fun setForm(change: (AgentForm) -> AgentForm) = _state.update { it.copy(form = change(it.form)) }

    /** The fields changed from what the machine sent, only those the agent lets change. */
    fun changes(s: AgentsUiState = _state.value): JsonObject? {
        val d = s.detail ?: return null
        val base = AgentForm.of(d)
        val f = s.form
        return buildJsonObject {
            if ("model" in d.editable && f.model != base.model) put("model", if (f.model.isEmpty()) JsonNull else JsonPrimitive(f.model))
            if ("max_iterations" in d.editable && f.maxIterations != base.maxIterations) f.maxIterations.toIntOrNull()?.let { put("max_iterations", it) }
            if ("system_prompt" in d.editable && f.systemPrompt != base.systemPrompt) put("system_prompt", f.systemPrompt)
        }
    }

    fun save() = viewModelScope.launch {
        val s = _state.value
        val id = s.editingId ?: return@launch
        val body = changes(s) ?: return@launch
        if (body.isEmpty()) { closeEdit(); return@launch }
        val c = client() ?: return@launch
        _state.update { it.copy(saving = true) }
        try {
            val r = c.on(c.agents, "/api/agents/$id") { update(id, body) }
            val a = r.agent
            if (r.success && a != null) {
                replace(a)
                _state.update { it.copy(saving = false, editingId = null, detail = null, notice = Msg.of("agents.page.updated")) }
            } else {
                _state.update { it.copy(saving = false, notice = r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("agents.edit.saveFailed", error = true)) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(saving = false, actionError = e) }
        }
    }

    fun askReset(a: AgentDto?) = _state.update { it.copy(resetTarget = a) }

    fun confirmReset() = viewModelScope.launch {
        val target = _state.value.resetTarget ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(resetting = true) }
        try {
            val r = c.on(c.agents, "/api/agents/${target.id}/reset") { reset(target.id) }
            val a = r.agent
            if (r.success && a != null) {
                replace(a)
                _state.update { s ->
                    s.copy(
                        resetting = false, resetTarget = null,
                        detail = if (s.editingId == a.id) a else s.detail,
                        form = if (s.editingId == a.id) AgentForm.of(a) else s.form,
                        notice = Msg.of("agents.reset.done", "name" to a.name.ifBlank { target.name }),
                    )
                }
            } else {
                _state.update { it.copy(resetting = false, notice = r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("agents.reset.failed", error = true)) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(resetting = false, actionError = e) }
        }
    }

    // --- test ---

    fun openTest(a: AgentDto?) = _state.update { it.copy(test = a?.let { AgentTestRun(it) }) }

    fun editTest(change: (AgentTestRun) -> AgentTestRun) = _state.update { s -> s.copy(test = s.test?.let(change)) }

    /** runTest: the orchestrator makes a plan; any other agent really runs. */
    fun runTest() = viewModelScope.launch {
        val t = _state.value.test ?: return@launch
        val context = if (t.context.isBlank()) JsonObject(emptyMap()) else runCatching { com.guaardvark.mobile.net.GxJson.parseToJsonElement(t.context).jsonObject }.getOrNull()
        if (context == null) {
            editTest { it.copy(badContext = true, result = null, failure = null) }
            return@launch
        }
        val c = client() ?: return@launch
        editTest { it.copy(running = true, result = null, failure = null, badContext = false) }
        try {
            val r = if (t.agent.isOrchestrator) {
                c.on(c.agents, "/api/orchestrator/plan") { plan(buildJsonObject { put("request", t.message); put("context", context) }) }
            } else {
                c.on(c.agents, "/api/agents/execute") { execute(buildJsonObject { put("agent_id", t.agent.id); put("message", t.message); put("context", context) }) }
            }
            editTest { it.copy(running = false, result = r) }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(actionError = e) }
            editTest { it.copy(running = false, failure = e) }
        }
    }
}
