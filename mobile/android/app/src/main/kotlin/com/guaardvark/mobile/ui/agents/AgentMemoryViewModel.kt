package com.guaardvark.mobile.ui.agents

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.LessonParam
import com.guaardvark.mobile.net.Memories
import com.guaardvark.mobile.net.MemoryDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** The search, filters and sort a list was fetched with; Load more and reloads reuse them. */
data class MemoryQuery(val search: String = "", val type: String = "", val source: String = "", val status: String = "active", val sort: String = "rank")

/** LessonSummaryModal's draft. */
data class LessonDraft(val id: String, val title: String, val steps: List<String>, val params: List<LessonParam>, val saving: Boolean = false, val error: String? = null)

data class MemoryUiState(
    val machine: SavedMachine? = null,
    val memories: List<MemoryDto> = emptyList(),
    val total: Int? = null,
    val loading: Boolean = true,
    val loadingMore: Boolean = false,
    val error: GxError? = null,
    /** The controls; [applied] is what the list on screen was fetched with. */
    val query: MemoryQuery = MemoryQuery(),
    val applied: MemoryQuery = MemoryQuery(),
    val notice: Msg? = null,
    val actionError: GxError? = null,
    val adding: Boolean = false,
    val addBusy: Boolean = false,
    val editing: MemoryDto? = null,
    val editText: String = "",
    val savingEdit: Boolean = false,
    val lesson: LessonDraft? = null,
    /** A memory's id, or "all". */
    val pendingDelete: String? = null,
    val mergePicker: Boolean = false,
    val mergeTargetId: String? = null,
    val mergeConfirm: Boolean = false,
    val merging: Boolean = false,
) {
    val mergeCandidates: List<MemoryDto> get() = editing?.let { Memories.similar(it, memories) }.orEmpty()
}

/**
 * MemoryManagementSection.jsx on the phone: search, filters and sort, the list with Load more and
 * the total, add, edit (plain text, or the lesson step editor), restore, archive, mark wrong,
 * delete, Merge Duplicate and Clear All, each with the page's confirmation. The page has no live
 * feed; it reloads after each change, and the phone also on a pull.
 */
@HiltViewModel
class AgentMemoryViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(MemoryUiState())
    val state: StateFlow<MemoryUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val (m, c) = currentMachine(store, connections) ?: run { _state.update { it.copy(loading = false) }; return null }
        if (_state.value.machine?.id != m.id) _state.update { MemoryUiState(machine = m) }
        return c
    }

    /** loadRows: always from the top, [rows] at least, so a row kept on screen by a status change does not shift a page. */
    private suspend fun load(q: MemoryQuery, rows: Int, more: Boolean = false) {
        val c = client() ?: return
        _state.update { if (more) it.copy(loadingMore = true) else it.copy(loading = true) }
        try {
            val r = c.on(c.memory, "/api/memory") { list(Memories.query(q.search, q.type, q.source, q.status, q.sort, rows)) }
            if (!r.success) {
                _state.update { it.copy(loading = false, loadingMore = false, error = GxError.Server(500, r.error, null, null)) }
                return
            }
            _state.update { it.copy(loading = false, loadingMore = false, error = null, memories = r.memories, total = r.total ?: r.memories.size, applied = q) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, loadingMore = false, error = e) }
        }
    }

    /** On opening: the controls' values. */
    fun start() = viewModelScope.launch { load(_state.value.query, 0) }

    /** Search or a changed filter puts the controls into effect. */
    fun apply() = viewModelScope.launch { load(_state.value.query, 0) }

    fun setQuery(change: (MemoryQuery) -> MemoryQuery, applyNow: Boolean = false) {
        _state.update { it.copy(query = change(it.query)) }
        if (applyNow) apply()
    }

    fun refresh() = pulls.pull { load(_state.value.applied, _state.value.memories.size) }

    private fun reload(extra: Int = 0) = viewModelScope.launch { load(_state.value.applied, _state.value.memories.size + extra) }

    fun loadMore() = viewModelScope.launch { load(_state.value.applied, _state.value.memories.size + Memories.PAGE_SIZE, more = true) }

    fun dismissNotice() = _state.update { it.copy(notice = null) }
    fun dismissActionError() = _state.update { it.copy(actionError = null) }

    private fun replace(m: MemoryDto) = _state.update { s -> s.copy(memories = s.memories.map { if (it.id == m.id) m else it }) }

    // --- add ---

    fun openAdd(open: Boolean) = _state.update { it.copy(adding = open) }

    fun add(content: String, type: String, tags: String) = viewModelScope.launch {
        if (content.isBlank()) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(addBusy = true, notice = null) }
        try {
            val r = c.on(c.memory, "/api/memory") {
                add(buildJsonObject {
                    put("content", content)
                    put("type", type)
                    put("tags", buildJsonArray { tags.split(',').map { it.trim() }.filter { it.isNotEmpty() }.forEach { add(JsonPrimitive(it)) } })
                    put("source", "manual")
                })
            }
            if (!r.success) {
                _state.update { it.copy(addBusy = false, actionError = GxError.Server(400, r.error, null, null)) }
                return@launch
            }
            if (r.alreadySaved) {
                val saved = r.memory
                val text = saved?.content.orEmpty()
                _state.update {
                    it.copy(
                        adding = false, addBusy = false,
                        notice = Msg.of(
                            "settingsMemory.alreadySaved",
                            "text" to if (text.length > 120) text.take(120) + "…" else text,
                            "type" to (saved?.type ?: "memory"),
                            "time" to shortTime(saved?.createdAt),
                        ),
                    )
                }
                reload()
            } else {
                _state.update { it.copy(adding = false, addBusy = false) }
                reload(1)
            }
        } catch (e: GxError) {
            _state.update { it.copy(addBusy = false, actionError = e) }
        }
    }

    // --- edit ---

    /** openEditForMemory: a lesson_summary whose JSON reads opens the step editor, anything else the text editor. */
    fun openEdit(m: MemoryDto) {
        if (Memories.editsAsLesson(m)) {
            val l = Memories.lesson(m)
            if (l != null) {
                _state.update { it.copy(lesson = LessonDraft(m.id, l.title.ifBlank { "Lesson" }, l.steps, l.parameters)) }
                return
            }
        }
        _state.update { it.copy(editing = m, editText = m.content, mergePicker = false, mergeConfirm = false, mergeTargetId = null) }
    }

    fun closeEdit() = _state.update { it.copy(editing = null, mergePicker = false, mergeConfirm = false, mergeTargetId = null) }

    fun setEditText(t: String) = _state.update { it.copy(editText = t) }

    fun saveEdit() = viewModelScope.launch {
        val target = _state.value.editing ?: return@launch
        val content = _state.value.editText.trim()
        if (content.isEmpty()) return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(savingEdit = true) }
        try {
            val r = c.on(c.memory, "/api/memory/${target.id}") { update(target.id, buildJsonObject { put("content", content) }) }
            if (r.success && r.memory != null) {
                replace(r.memory!!)
                _state.update { it.copy(savingEdit = false, editing = null) }
            } else {
                _state.update { it.copy(savingEdit = false, actionError = GxError.Server(400, r.error, null, null)) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(savingEdit = false, actionError = e) }
        }
    }

    fun setStatus(m: MemoryDto, status: String) = viewModelScope.launch { changeStatus(m, status) }

    private suspend fun changeStatus(m: MemoryDto, status: String): Boolean {
        val c = client() ?: return false
        return try {
            val r = c.on(c.memory, "/api/memory/${m.id}") { update(m.id, buildJsonObject { put("status", status) }) }
            if (r.success && r.memory != null) {
                replace(r.memory!!)
                _state.update { s -> s.copy(editing = s.editing?.let { if (it.id == m.id) r.memory else it }) }
                true
            } else {
                _state.update { it.copy(actionError = GxError.Server(400, r.error, null, null)) }
                false
            }
        } catch (e: GxError) {
            _state.update { it.copy(actionError = e) }
            false
        }
    }

    // --- lesson editor ---

    fun editLesson(change: (LessonDraft) -> LessonDraft) = _state.update { s -> s.copy(lesson = s.lesson?.let(change)) }
    fun closeLesson() = _state.update { it.copy(lesson = null) }

    fun saveLesson(stepRequired: String) = viewModelScope.launch {
        val d = _state.value.lesson ?: return@launch
        val content = Memories.lessonContent(d.title, d.steps, d.params)
        if (content == null) {
            editLesson { it.copy(error = stepRequired) }
            return@launch
        }
        val c = client() ?: return@launch
        editLesson { it.copy(saving = true, error = null) }
        try {
            val r = c.on(c.memory, "/api/memory/${d.id}") { update(d.id, buildJsonObject { put("content", content) }) }
            if (!r.success) {
                editLesson { it.copy(saving = false, error = r.error ?: "") }
                return@launch
            }
            r.memory?.let(::replace) ?: reload()
            _state.update { it.copy(lesson = null) }
        } catch (e: GxError) {
            editLesson { it.copy(saving = false, error = e.message) }
        }
    }

    // --- delete, clear ---

    fun askDelete(id: String?) = _state.update { it.copy(pendingDelete = id, editing = if (id != null) null else it.editing, lesson = if (id != null) null else it.lesson) }

    fun confirmDelete() = viewModelScope.launch {
        val target = _state.value.pendingDelete ?: return@launch
        _state.update { it.copy(pendingDelete = null, actionError = null) }
        val c = client() ?: return@launch
        try {
            if (target == "all") {
                c.on(c.memory, "/api/memory/clear") { clear() }
                _state.update { it.copy(memories = emptyList(), total = 0) }
            } else {
                c.on(c.memory, "/api/memory/$target") { delete(target) }
                _state.update { s -> s.copy(memories = s.memories.filterNot { it.id == target }, total = s.total?.let { maxOf(0, it - 1) }) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(actionError = e) }
        }
    }

    // --- merge ---

    fun openMergePicker(open: Boolean) = _state.update { it.copy(mergePicker = open, mergeTargetId = if (open) null else it.mergeTargetId) }
    fun pickMergeTarget(id: String) = _state.update { it.copy(mergeTargetId = id) }
    fun askMerge(open: Boolean) = _state.update { it.copy(mergeConfirm = open) }

    /** confirmMerge: the target gets this text appended, then this memory is archived. */
    fun confirmMerge() = viewModelScope.launch {
        val s = _state.value
        val source = s.editing ?: return@launch
        val target = s.memories.firstOrNull { it.id == s.mergeTargetId } ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(merging = true) }
        try {
            val r = c.on(c.memory, "/api/memory/${target.id}") {
                update(target.id, buildJsonObject { put("content", Memories.mergedContent(target, source.id, s.editText)) })
            }
            if (!r.success || r.memory == null) {
                _state.update { it.copy(merging = false, actionError = GxError.Server(400, r.error, null, null)) }
                return@launch
            }
            changeStatus(source, "archived")
            replace(r.memory!!)
            _state.update { it.copy(merging = false, editing = null, mergeConfirm = false, mergePicker = false, mergeTargetId = null) }
        } catch (e: GxError) {
            _state.update { it.copy(merging = false, actionError = e) }
        }
    }
}
