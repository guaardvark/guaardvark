package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProjectDto
import com.guaardvark.mobile.net.RuleDto
import com.guaardvark.mobile.net.RuleForm
import com.guaardvark.mobile.net.RuleItem
import com.guaardvark.mobile.net.Rules
import com.guaardvark.mobile.net.rulesPage
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** RuleActionModal: a new rule (rule null) or an existing one. */
data class RuleEditor(
    val rule: RuleDto?,
    val form: RuleForm,
    val saving: Boolean = false,
    val models: List<String>? = null,
    /** dialogs.ruleAction.noModelsListed or modelListFailed, with the error. */
    val modelNotice: Msg? = null,
)

/** LinkingModal for one rule's projects. */
data class RuleLinks(
    val rule: RuleDto,
    val projects: List<ProjectDto>? = null,
    val linked: Set<Int> = emptySet(),
    val saving: Boolean = false,
    val error: GxError? = null,
)

data class RulesUiState(
    val machine: SavedMachine? = null,
    val items: List<RuleItem> = emptyList(),
    val total: Int? = null,
    val pages: Int = 1,
    val learnedOnly: Boolean = false,
    val loading: Boolean = true,
    val loadingMore: Boolean = false,
    val error: GxError? = null,
    val notice: Msg? = null,
    val editor: RuleEditor? = null,
    val confirmDelete: RuleDto? = null,
    val links: RuleLinks? = null,
)

/**
 * RulesPage.jsx on the phone: All or Learned, the rules a page at a time with the total and Load
 * more, sort, the editor (name, active, the type it will store, command, content, description,
 * target models), activate and deactivate, duplicate, delete with the page's confirmation, copy
 * id, and linking a rule to projects. No live feed on the page.
 */
@HiltViewModel
class RulesViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(RulesUiState())
    val state: StateFlow<RulesUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { RulesUiState(machine = m) }
        return c
    }

    /** loadRules: every page shown so far again, so the rows already scrolled to stay. */
    private suspend fun load(pages: Int = _state.value.pages) {
        val c = client() ?: return
        _state.update { it.copy(loading = true) }
        try {
            val items = mutableListOf<RuleItem>()
            var total = 0
            for (page in 1..maxOf(1, pages)) {
                val r = c.rulesPage(_state.value.learnedOnly, page)
                items += r.items
                total = r.total
                if (items.size >= total || r.items.isEmpty()) break
            }
            _state.update {
                it.copy(loading = false, error = null, items = items, total = total, pages = maxOf(1, (items.size + Rules.PAGE_SIZE - 1) / Rules.PAGE_SIZE))
            }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
        }
    }

    fun start() = viewModelScope.launch { load(1) }
    fun refresh() = pulls.pull { load() }

    fun setLearned(on: Boolean) {
        if (_state.value.learnedOnly == on) return
        _state.update { it.copy(learnedOnly = on, items = emptyList(), total = null, pages = 1) }
        viewModelScope.launch { load(1) }
    }

    fun loadMore() = viewModelScope.launch {
        val c = client() ?: return@launch
        val s = _state.value
        _state.update { it.copy(loadingMore = true) }
        try {
            val r = c.rulesPage(s.learnedOnly, s.pages + 1)
            _state.update { st ->
                val seen = st.items.map { it.rule.id }.toSet()
                st.copy(loadingMore = false, items = st.items + r.items.filter { it.rule.id !in seen }, total = r.total, pages = st.pages + 1)
            }
        } catch (e: GxError) {
            _state.update { it.copy(loadingMore = false, notice = Msg.raw(e.message ?: "", error = true)) }
        }
    }

    fun notify(m: Msg?) = _state.update { it.copy(notice = m) }

    private fun fail(e: GxError, fallbackKey: String) = _state.update {
        it.copy(notice = e.message?.takeIf { m -> m.isNotBlank() }?.let { m -> Msg.raw(m, error = true) } ?: Msg.of(fallbackKey, error = true))
    }

    // --- active, duplicate, delete ---

    /** Optimistic, as the page is: the switch moves at once and moves back on a failure. */
    fun toggle(item: RuleItem) = viewModelScope.launch {
        val on = !item.rule.isActive
        setActive(item.rule.id, on)
        val c = client() ?: return@launch
        try {
            c.on(c.rules, "/api/rules/${item.rule.id}") { update(item.rule.id, Rules.toggled(item.raw, on)) }
            _state.update { it.copy(notice = Msg.of(if (on) "rules.page.activated" else "rules.page.deactivated")) }
        } catch (e: GxError) {
            setActive(item.rule.id, !on)
            fail(e, "rules.page.errors.updateStatusFailed")
        }
    }

    private fun setActive(id: Int, on: Boolean) = _state.update { s ->
        s.copy(items = s.items.map { if (it.rule.id == id) RuleItem(it.rule.copy(isActive = on), Rules.toggled(it.raw, on)) else it })
    }

    fun duplicate(item: RuleItem) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            c.on(c.rules, "/api/rules") { create(Rules.duplicate(item.raw, item.rule, (0 until 10000).random())) }
            _state.update { it.copy(notice = Msg.of("rules.page.duplicated")) }
            load()
        } catch (e: GxError) {
            fail(e, "rules.page.errors.duplicateFailed")
        }
    }

    fun askDelete(r: RuleDto?) = _state.update { it.copy(confirmDelete = r) }

    fun confirmDelete() = viewModelScope.launch {
        val r = _state.value.confirmDelete ?: return@launch
        _state.update { it.copy(confirmDelete = null) }
        val c = client() ?: return@launch
        try {
            c.on(c.rules, "/api/rules/${r.id}") { delete(r.id) }
            _state.update { s -> s.copy(notice = Msg.of("rules.page.deleted"), editor = s.editor?.takeIf { it.rule?.id != r.id }) }
            load()
        } catch (e: GxError) {
            fail(e, "rules.page.errors.deleteFailed")
        }
    }

    // --- editor ---

    fun openEditor(r: RuleDto?) {
        _state.update { it.copy(editor = RuleEditor(r, RuleForm.of(r))) }
        viewModelScope.launch {
            val c = client() ?: return@launch
            try {
                val names = c.on(c.chat, "/api/model/list") { models() }.data?.models.orEmpty().map { it.name }.distinct()
                _state.update { s ->
                    s.copy(editor = s.editor?.copy(models = names, modelNotice = if (names.isEmpty()) Msg.of("dialogs.ruleAction.noModelsListed") else null))
                }
            } catch (e: GxError) {
                _state.update { s -> s.copy(editor = s.editor?.copy(models = emptyList(), modelNotice = Msg.of("dialogs.ruleAction.modelListFailed", "error" to (e.message ?: "")))) }
            }
        }
    }

    fun closeEditor() = _state.update { s -> if (s.editor?.saving == true) s else s.copy(editor = null) }

    fun edit(change: (RuleForm) -> RuleForm) = _state.update { s -> s.copy(editor = s.editor?.let { it.copy(form = change(it.form)) }) }

    fun save() = viewModelScope.launch {
        val ed = _state.value.editor ?: return@launch
        val c = client() ?: return@launch
        val body = Rules.body(ed.form, ed.rule)
        _state.update { s -> s.copy(editor = s.editor?.copy(saving = true)) }
        try {
            val id = ed.rule?.id
            if (id != null) c.on(c.rules, "/api/rules/$id") { update(id, body) }
            else c.on(c.rules, "/api/rules") { create(body) }
            _state.update { it.copy(editor = null, notice = Msg.of(if (id != null) "rules.page.updated" else "rules.page.created")) }
            load()
        } catch (e: GxError) {
            _state.update { s -> s.copy(editor = s.editor?.copy(saving = false)) }
            fail(e, "rules.page.errors.saveFailed")
        }
    }

    // --- links ---

    fun openLinks(r: RuleDto) {
        _state.update { it.copy(links = RuleLinks(r), editor = null) }
        viewModelScope.launch {
            val c = client() ?: return@launch
            try {
                val projects = c.on(c.library, "/api/projects") { projects() }
                val linked = runCatching { c.on(c.rules, "/api/entity-links/rule/${r.id}/links") { links(r.id) }.links["projects"].orEmpty().map { it.id }.toSet() }
                    .getOrDefault(emptySet())
                _state.update { s -> s.copy(links = s.links?.takeIf { it.rule.id == r.id }?.copy(projects = projects, linked = linked)) }
            } catch (e: GxError) {
                _state.update { s -> s.copy(links = s.links?.copy(projects = emptyList(), error = e)) }
            }
        }
    }

    fun closeLinks() = _state.update { s -> if (s.links?.saving == true) s else s.copy(links = null) }

    fun toggleLink(id: Int) = _state.update { s -> s.copy(links = s.links?.let { l -> l.copy(linked = if (id in l.linked) l.linked - id else l.linked + id) }) }

    fun saveLinks() = viewModelScope.launch {
        val l = _state.value.links ?: return@launch
        val c = client() ?: return@launch
        _state.update { s -> s.copy(links = s.links?.copy(saving = true, error = null)) }
        try {
            c.on(c.rules, "/api/entity-links/rule/${l.rule.id}/links/projects") {
                setProjects(l.rule.id, buildJsonObject { put("linked_ids", JsonArray(l.linked.sorted().map(::JsonPrimitive))) })
            }
            _state.update { it.copy(links = null, notice = Msg.of("rules.page.linksUpdated")) }
            load()
        } catch (e: GxError) {
            _state.update { s -> s.copy(links = s.links?.copy(saving = false, error = e)) }
        }
    }
}
