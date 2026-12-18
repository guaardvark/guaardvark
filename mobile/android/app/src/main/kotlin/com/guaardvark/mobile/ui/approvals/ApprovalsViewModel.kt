package com.guaardvark.mobile.ui.approvals

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ConnectionDto
import com.guaardvark.mobile.net.DraftTextBody
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.NoteBody
import com.guaardvark.mobile.net.OutreachDraftDto
import com.guaardvark.mobile.net.PublishDto
import com.guaardvark.mobile.net.ReasonBody
import com.guaardvark.mobile.net.RevisionBody
import com.guaardvark.mobile.net.ScanDecisionBody
import com.guaardvark.mobile.net.ScanDto
import com.guaardvark.mobile.net.ToolsChangeBody
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/** One list on the page: its rows, or why it could not load (a refusal is shown as the web UI shows it). */
data class Section<T>(val rows: List<T> = emptyList(), val error: GxError? = null, val loading: Boolean = true)

data class ApprovalsState(
    val machine: SavedMachine? = null,
    val publishes: Section<PublishDto> = Section(),
    val connections: List<ConnectionDto> = emptyList(),
    val outreach: Section<OutreachDraftDto> = Section(),
    val held: Section<ScanDto> = Section(),
    val heldDetail: ScanDto? = null,
    val chatTools: Section<String> = Section(),
    val busy: String? = null,
    /** The last action's result, the web UI's snackbar text. */
    val message: String? = null,
    val messageIsError: Boolean = false,
) {
    fun connectionName(p: PublishDto): String =
        connections.firstOrNull { it.id == p.connectionId }?.let { it.displayName ?: it.handle } ?: p.platform
}

/**
 * pages/ApprovalsPage.jsx and components/approvals/: publishes waiting for
 * approval, outreach drafts, code changes the inbound guard holds, and the
 * chat tools that run without asking.
 */
@HiltViewModel
class ApprovalsViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(ApprovalsState())
    val state: StateFlow<ApprovalsState> = _state.asStateFlow()
    private var loading: kotlinx.coroutines.Job? = null
    val pulls = PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    /** The selected machine's client once a read has found it, for the media on a post. */
    fun clientNow(): GxClient? = _state.value.machine?.let { connections.client(it) }

    /** Pull to refresh: every list on the page, read again. */
    fun pull() = pulls.pull { refresh().join() }

    /** Reads every list; a newer read replaces one still under way. */
    fun refresh(): kotlinx.coroutines.Job {
        loading?.cancel()
        return read().also { loading = it }
    }

    private fun read() = viewModelScope.launch {
        val c = client() ?: return@launch
        val pubs = async { section { c.on(c.approvals, "/api/connections/publishes") { publishes("awaiting_approval") }.publishes } }
        val conns = async { runCatching { c.on(c.approvals, "/api/connections") { connections() }.connections }.getOrDefault(emptyList()) }
        val outreach = async { section { c.on(c.approvals, "/api/social-outreach/queue") { outreachQueue() } } }
        val held = async { section { c.on(c.approvals, "/api/settings/inbound_guard/scans") { scans() }.data?.scans.orEmpty().filter { it.actionable } } }
        val tools = async { section { c.on(c.approvals, "/api/settings/chat_tools_always_approved") { alwaysApproved() }.data?.tools.orEmpty() } }
        _state.update {
            it.copy(publishes = pubs.await(), connections = conns.await(), outreach = outreach.await(), held = held.await(), chatTools = tools.await())
        }
    }

    private suspend fun <T> section(block: suspend () -> List<T>): Section<T> =
        try { Section(block(), null, false) } catch (e: GxError) { Section(emptyList(), e, false) }

    fun clearMessage() = _state.update { it.copy(message = null) }

    private fun act(id: String, done: String, block: suspend (GxClient) -> Any?) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = id) }
        try {
            block(c)
            _state.update { it.copy(message = done, messageIsError = false) }
        } catch (e: GxError) {
            _state.update { it.copy(message = e.message, messageIsError = !(e is GxError.Server && e.status == 409 && e.code != null)) }
        } finally {
            _state.update { it.copy(busy = null) }
            refresh()
        }
    }

    /** Approve with the revision the person was shown; the backend refuses (409 edited_since) if it changed. */
    fun approvePublish(p: PublishDto, done: String) =
        act("publish${p.id}", done) { c -> c.on(c.approvals, "/api/connections/publishes/${p.id}/approve") { approvePublish(p.id, RevisionBody(p.revision)) } }

    fun rejectPublish(p: PublishDto, reason: String, done: String) =
        act("publish${p.id}", done) { c -> c.on(c.approvals, "/api/connections/publishes/${p.id}/reject") { rejectPublish(p.id, ReasonBody(reason)) } }

    fun cancelPublish(p: PublishDto, done: String) =
        act("publish${p.id}", done) { c -> c.on(c.approvals, "/api/connections/publishes/${p.id}/cancel") { cancelPublish(p.id) } }

    /** draft_text only when the person changed it, as OutreachDraftsPanel sends it. */
    fun approveDraft(d: OutreachDraftDto, text: String, done: (String?) -> String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = "draft${d.id}") }
        try {
            val row = c.on(c.approvals, "/api/social-outreach/approve/${d.id}") {
                approveDraft(d.id, DraftTextBody(text.takeIf { it != d.draftText }))
            }
            _state.update { it.copy(message = done(row.next), messageIsError = false) }
        } catch (e: GxError) {
            _state.update { it.copy(message = e.message, messageIsError = true) }
        } finally {
            _state.update { it.copy(busy = null) }
            refresh()
        }
    }

    fun rejectDraft(d: OutreachDraftDto, done: String) =
        act("draft${d.id}", done) { c -> c.on(c.approvals, "/api/social-outreach/reject/${d.id}") { rejectDraft(d.id) } }

    fun openHeld(id: Int) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val d = c.on(c.approvals, "/api/settings/inbound_guard/scans/$id") { scan(id) }.data
            _state.update { it.copy(heldDetail = d) }
        } catch (e: GxError) {
            _state.update { it.copy(message = e.message, messageIsError = true) }
        }
    }

    fun closeHeld() = _state.update { it.copy(heldDetail = null) }

    /** A blocked change is approved only with override_block, as HeldChangesPanel sends it. */
    fun approveHeld(scan: ScanDto, note: String, done: String) = act("scan${scan.id}", done) { c ->
        c.on(c.approvals, "/api/settings/inbound_guard/scans/${scan.id}/approve") {
            approveScan(scan.id, ScanDecisionBody(note, overrideBlock = scan.verdict == "block"))
        }
        _state.update { it.copy(heldDetail = null) }
    }

    fun rejectHeld(scan: ScanDto, note: String, done: String) = act("scan${scan.id}", done) { c ->
        c.on(c.approvals, "/api/settings/inbound_guard/scans/${scan.id}/reject") { rejectScan(scan.id, NoteBody(note)) }
        _state.update { it.copy(heldDetail = null) }
    }

    /** AlwaysApprovedToolsPanel "Ask again": the tool asks before it runs again. */
    fun askAgain(tool: String, done: String) = act("tool$tool", done) { c ->
        c.on(c.approvals, "/api/settings/chat_tools_always_approved") { updateAlwaysApproved(ToolsChangeBody(remove = listOf(tool))) }
    }
}
