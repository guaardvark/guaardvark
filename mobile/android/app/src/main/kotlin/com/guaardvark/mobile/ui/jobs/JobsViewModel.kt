package com.guaardvark.mobile.ui.jobs

import android.content.Context
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.AwayRetry
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.DismissedJobs
import com.guaardvark.mobile.data.GenerationQueue
import com.guaardvark.mobile.data.QueuedGenerationEntity
import com.guaardvark.mobile.data.Lists
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.applyProgress
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.jobs.parseProgressEvent
import com.guaardvark.mobile.jobs.upsertJob
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.ProgressEventDto
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.asText
import com.guaardvark.mobile.notify.machineTimeMs
import com.guaardvark.mobile.notify.LongJobService
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONObject
import javax.inject.Inject

/** Which kinds the list shows: the web UI's Jobs page, its Activity page, or every kind. */
enum class JobsScope(val kinds: List<String>?) { JOBS(JobKinds.JOBS_PAGE), ACTIVITY(JobKinds.ACTIVITY_PAGE), ALL(null) }

data class JobsUiState(
    val machine: SavedMachine? = null,
    val scope: JobsScope = JobsScope.ALL,
    val history: Boolean = false,
    val active: List<JobDto> = emptyList(),
    val historyRows: List<JobDto> = emptyList(),
    /** job_progress processes, the progress footer's feed. */
    val running: Map<String, ProgressEventDto> = emptyMap(),
    val statuses: Set<String> = emptySet(),
    val search: String = "",
    val selected: JobDto? = null,
    val loading: Boolean = false,
    val error: GxError? = null,
    /** The last action's answer (cancel refused with its reason, retry started). */
    val message: String? = null,
    /** Set while the list on screen is the saved copy because the machine did not answer. */
    val savedAt: Long? = null,
    /** Generations made while the machine was away (GenerationQueue), newest first. */
    val queued: List<QueuedGenerationEntity> = emptyList(),
    /** Ids of jobs dismissed on this phone ([DismissedJobs]); the lists leave them out. */
    val dismissed: Set<String> = emptySet(),
    /** The ids the last Dismiss hid, while its Undo is offered. */
    val undoable: List<String>? = null,
)

/** The jobs list (components/jobs/JobsList.jsx) with live updates from jobs:all and global_progress. */
@HiltViewModel
class JobsViewModel @Inject constructor(
    savedState: SavedStateHandle,
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val saved: SavedLists,
    away: AwayRetry,
    private val queue: GenerationQueue,
    private val dismissedJobs: DismissedJobs,
) : ViewModel() {
    private val _state = MutableStateFlow(JobsUiState(scope = when (savedState.get<String>("scope")) {
        "jobs" -> JobsScope.JOBS
        "activity" -> JobsScope.ACTIVITY
        else -> JobsScope.ALL
    }))
    val state: StateFlow<JobsUiState> = _state.asStateFlow()
    private var live: Job? = null
    private var loading: Job? = null
    private var poll: Job? = null
    private var reconcile: Job? = null
    val pulls = PullRefresh(viewModelScope)
    /** Ids already read back once after their first event; a feed the list does not keep is not re-read on every event. */
    private val reconciled = HashSet<String>()
    /** When each progress line was last heard, to tell a line the machine has closed from one newer than its answer. */
    private val progressHeardAt = java.util.concurrent.ConcurrentHashMap<String, Long>()

    init {
        viewModelScope.launch { start() }
        away.retryWhileAway(viewModelScope, { _state.value.savedAt != null }) { refresh().join() }
    }

    private suspend fun machine(): SavedMachine? =
        combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()

    private suspend fun start() {
        val m = machine() ?: return
        _state.update { it.copy(machine = m) }
        viewModelScope.launch { queue.observe(m.id).collect { q -> _state.update { it.copy(queued = q) } } }
        viewModelScope.launch { dismissedJobs.ids(m.id).collect { d -> _state.update { it.copy(dismissed = d) } } }
        showSaved()
        refresh()
        val socket = connections.socket(m)
        live = viewModelScope.launch {
            socket.connect()
            // UnifiedProgressContext joins both rooms: the canonical jobs:* feed and the legacy progress feed.
            socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
            socket.emitSticky("global_progress", "subscribe", JSONObject().put("job_id", "global_progress"))
            launch {
                socket.on("job:event").collect { arg ->
                    val j = (arg as? JSONObject)?.toString()?.let(::parseJobEvent) ?: return@collect
                    val kinds = _state.value.scope.kinds
                    if (kinds != null && j.kind !in kinds) return@collect
                    val before = _state.value.active.firstOrNull { it.id == j.id }
                    _state.update { s ->
                        val rows = upsertJob(s.active, j)
                        s.copy(active = rows, selected = s.selected?.let { sel -> if (sel.id == j.id) rows.first { it.id == j.id } else sel })
                    }
                    // A job the list has not seen, or one that just ended, is read back from the machine
                    // so the row matches what /api/jobs serves (history, duration, other rows it touched).
                    val ended = before != null && (j.status in JobKinds.TERMINAL) != (before.status in JobKinds.TERMINAL)
                    if (ended || (before == null && reconciled.add(j.id))) reconcileSoon()
                }
            }
            // Events sent while the socket was down are lost; a reconnect reads the list again.
            launch {
                socket.state.drop(1).map { it is SocketState.Connected }.distinctUntilChanged().filter { it }.collect { refresh() }
            }
            launch {
                socket.on("job_progress").collect { arg ->
                    val p = (arg as? JSONObject)?.toString()?.let(::parseProgressEvent) ?: return@collect
                    progressHeardAt[p.jobId] = System.currentTimeMillis()
                    _state.update { s -> s.copy(running = applyProgress(s.running, p)) }
                }
            }
        }
    }

    private fun client(): GxClient? = _state.value.machine?.let { connections.client(it) }

    private fun listName(s: JobsUiState) = Lists.jobs(s.scope.name, s.history)

    /** Shows the saved copy of the current list at once, before the network answers. */
    private suspend fun showSaved() {
        val s = _state.value
        val m = s.machine ?: return
        val rows = saved.load(m.id, listName(s), JobDto.serializer())?.items ?: return
        _state.update { if (it.history) it.copy(historyRows = rows) else it.copy(active = rows) }
    }

    /** Reads the list again soon, once for a burst of events. */
    private fun reconcileSoon() {
        reconcile?.cancel()
        reconcile = viewModelScope.launch { delay(RECONCILE_DELAY_MS); refresh() }
    }

    /** The screen is on show: read the list now, and keep reading it while any job on it is open. */
    fun onResume() {
        refresh()
        poll?.cancel()
        poll = viewModelScope.launch {
            // Not every kind sends job:event (image batches, music videos and tasks do not), so an
            // open row is only known to have ended when the list is read again.
            while (true) {
                delay(POLL_MS)
                val s = _state.value
                val rows = if (s.history) s.historyRows else s.active
                if (s.savedAt == null && s.error == null && rows.any { it.status !in JobKinds.TERMINAL }) refresh().join()
            }
        }
    }

    fun onPause() {
        poll?.cancel()
        poll = null
    }

    /**
     * Pull to refresh: the list and tab shown, read now. A timed or event read in flight gives
     * way to it; one that replaces the pull's read while it runs is waited for too.
     */
    fun pull() = pulls.pull {
        refresh().join()
        loading?.join()
    }

    /** Reads the current list from the machine; a newer read replaces one still in flight. */
    fun refresh(): Job {
        loading?.cancel()
        return load().also { loading = it }
    }

    private fun load() = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val c = client() ?: return@launch
        val s = _state.value
        _state.update { it.copy(loading = true, error = null) }
        val askedAt = System.currentTimeMillis()
        val result = saved.refresh(m.id, listName(s), JobDto.serializer()) {
            if (s.history) {
                // The history route takes one kind; JobsList asks per kind and merges.
                val kinds = s.scope.kinds
                val rows = if (kinds == null) c.on(c.ops, "/api/jobs/history") { history() }.history
                else kinds.flatMap { k -> c.on(c.ops, "/api/jobs/history") { history(k) }.history }
                rows.sortedByDescending { r -> machineTimeMs(r.finishedAt) ?: 0L }
            } else {
                c.on(c.ops, "/api/jobs/") { jobs(kind = s.scope.kinds?.joinToString(",")) }.jobs
            }
        }
        // The scope or tab changed while this read was out: its rows belong to the other list.
        if (_state.value.scope != s.scope || _state.value.history != s.history) return@launch
        result.onSuccess { rows ->
            _state.update { st ->
                // An open detail shows the row just read, so its status and progress are current too.
                val selected = st.selected?.let { sel -> rows.firstOrNull { it.id == sel.id } ?: sel }
                if (s.history) st.copy(historyRows = rows, loading = false, savedAt = null, selected = selected)
                else st.copy(active = rows, loading = false, savedAt = null, selected = selected, running = keepOpenLines(st.running, rows, s.scope, askedAt))
            }
        }.onFailure { t ->
            val e = t as GxError
            val shown = if (s.history) _state.value.historyRows else _state.value.active
            if (e.isAway() && shown.isNotEmpty()) {
                val at = saved.load(m.id, listName(s), JobDto.serializer())?.savedAt
                _state.update { it.copy(loading = false, savedAt = at) }
            } else {
                _state.update { it.copy(error = e, loading = false) }
            }
        }
    }

    /**
     * The progress lines the machine still lists. A line whose end was sent while the socket was
     * down would otherwise stay on the strip for good. Every kind's list carries the progress map
     * (as unified and video_render rows), so with [JobsScope.ALL] a line it no longer lists open has
     * ended, unless it was heard after the list was asked for.
     */
    private fun keepOpenLines(running: Map<String, ProgressEventDto>, rows: List<JobDto>, scope: JobsScope, askedAt: Long): Map<String, ProgressEventDto> {
        if (scope != JobsScope.ALL || running.isEmpty()) return running
        val open = rows.filter { it.status !in JobKinds.TERMINAL }.mapTo(HashSet()) { it.id }
        val kept = running.filter { (id, p) ->
            p.processType == "outreach" || (progressHeardAt[id] ?: 0L) >= askedAt || "unified:$id" in open || "video_render:$id" in open
        }
        (running.keys - kept.keys).forEach { progressHeardAt.remove(it) }
        return kept
    }

    fun setScope(scope: JobsScope) = viewModelScope.launch { _state.update { it.copy(scope = scope) }; showSaved(); refresh() }
    fun setHistory(history: Boolean) = viewModelScope.launch { _state.update { it.copy(history = history) }; showSaved(); refresh() }

    fun toggleStatus(status: String) = _state.update { it.copy(statuses = if (status in it.statuses) it.statuses - status else it.statuses + status) }
    fun setSearch(q: String) = _state.update { it.copy(search = q) }
    fun select(job: JobDto?) = _state.update { it.copy(selected = job) }
    fun clearMessage() = _state.update { it.copy(message = null, error = null) }

    /** POST /api/jobs/<id>/cancel; a refusal from auth_guard (mutation-protected) keeps its text. */
    fun cancel(job: JobDto, refusedText: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val r = c.on(c.ops, "/api/jobs/${job.id}/cancel") { cancel(job.id) }
            if (r.cancelled) {
                val done = job.copy(status = "cancelled", cancellable = false)
                _state.update { s -> s.copy(active = upsertJob(s.active, done), selected = if (s.selected?.id == job.id) done else s.selected) }
            } else {
                _state.update { it.copy(message = r.reason ?: refusedText) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    /** The web UI's "Retry batch" for a failed or cancelled video batch. */
    fun retry(job: JobDto, done: (String) -> String) = viewModelScope.launch {
        val c = client() ?: return@launch
        val batch = job.nativeId.asText() ?: return@launch
        try {
            val r = c.on(c.ops, "/api/batch-video/retry/$batch") { retryVideoBatch(batch) }
            _state.update { it.copy(message = done(r.data?.get("batch_id").asText() ?: "")) }
            refresh()
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    /** Hides [jobs] from the lists on this phone; only finished jobs are hidden. Undo is offered until the next Dismiss. */
    fun dismiss(jobs: List<JobDto>) = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val ids = jobs.filter { it.status in JobKinds.TERMINAL }.map { it.id }
        if (ids.isEmpty()) return@launch
        dismissedJobs.dismiss(m.id, ids)
        _state.update { it.copy(undoable = ids, selected = it.selected?.takeUnless { sel -> sel.id in ids }) }
    }

    fun undoDismiss() = viewModelScope.launch {
        val m = _state.value.machine ?: return@launch
        val ids = _state.value.undoable ?: return@launch
        dismissedJobs.restore(m.id, ids)
        _state.update { it.copy(undoable = null) }
    }

    fun clearUndo() = _state.update { it.copy(undoable = null) }

    fun cancelQueued(id: String) = viewModelScope.launch { queue.cancel(id) }
    fun sendQueuedAgain(id: String) = viewModelScope.launch { queue.sendAgain(id) }
    fun dismissQueued(id: String) = viewModelScope.launch { queue.dismiss(id) }

    /** Starts the opt-in foreground service that follows this job until it ends. */
    fun follow(job: JobDto) {
        val m = _state.value.machine ?: return
        LongJobService.follow(context, m, job)
    }

    private companion object {
        /** How often the list is read while a job on it is open. */
        const val POLL_MS = 10_000L
        const val RECONCILE_DELAY_MS = 1_500L
    }
}
