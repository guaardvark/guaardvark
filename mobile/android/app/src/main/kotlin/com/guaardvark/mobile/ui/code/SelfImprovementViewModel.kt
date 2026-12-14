package com.guaardvark.mobile.ui.code

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.FixCountsDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.PendingFixDto
import com.guaardvark.mobile.net.SelfEditDto
import com.guaardvark.mobile.net.SiRunDto
import com.guaardvark.mobile.net.SiStatusDto
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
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
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import org.json.JSONObject
import javax.inject.Inject

/** One self_improvement_progress event, as ScanProgressModal reads it. */
data class ScanEvent(
    val runId: Long?,
    val stage: String?,
    val status: String?,
    val detail: String?,
    val progress: Double?,
    val currentFix: Int?,
    val totalFixes: Int?,
    val trigger: String?,
)

/** The self-check in flight: ScanProgressModal's state. */
data class ScanState(
    val open: Boolean = false,
    val startedAt: Long = 0,
    val dispatched: Boolean = false,
    val taskId: String? = null,
    val run: SiRunDto? = null,
    val live: ScanEvent? = null,
    val socketLive: Boolean = false,
    val fixes: List<PendingFixDto> = emptyList(),
    val error: String? = null,
    val errorKey: String? = null,
    val cancelRequested: Boolean = false,
    val finished: Boolean = false,
) {
    /** scanProgressState.scanUiPhase. */
    val phase: String
        get() {
            val status = (live?.status ?: run?.status).orEmpty().lowercase()
            val stage = live?.stage.orEmpty().lowercase()
            return when {
                status == "cancelled" || stage == "cancelled" -> "cancelled"
                status == "success" || stage == "complete" || status == "completed" -> "completed"
                status == "failed" || stage == "error" -> "failed"
                status == "blocked_by_guardian" -> "blocked"
                cancelRequested -> "cancelling"
                else -> "running"
            }
        }
    val terminal: Boolean get() = phase in setOf("cancelled", "completed", "failed", "blocked")
    val running: Boolean get() = !terminal && (live != null || run?.status == "running" || dispatched)
    val shownStatus: String?
        get() = when (phase) {
            "cancelled" -> "cancelled"
            "cancelling" -> "cancelling"
            else -> live?.status ?: run?.status ?: if (dispatched) "running" else null
        }

    /** The breadcrumb's step: the live stage when there is one, else inferred from the run row. */
    val step: String
        get() = live?.stage?.let { STAGE_TO_PHASE[it] } ?: run.let { r ->
            when {
                r == null -> "dispatch"
                r.status != "running" -> "done"
                r.changes.isNotEmpty() -> "verify"
                r.testResultsBefore != null -> "analyze"
                else -> "baseline"
            }
        }

    companion object {
        val PHASES = listOf("dispatch", "baseline", "analyze", "propose", "verify", "done")
        val STAGE_TO_PHASE = mapOf(
            "starting" to "dispatch", "testing" to "baseline", "analyzed" to "analyze", "fixing" to "propose",
            "verifying" to "verify", "complete" to "done", "error" to "done", "cancelled" to "done",
        )
    }
}

/** FixesModal's state. */
data class FixesState(
    val open: Boolean = false,
    val loading: Boolean = false,
    val fixes: List<PendingFixDto> = emptyList(),
    val counts: FixCountsDto? = null,
    val error: String? = null,
    val filter: String = "all",
    val selectedId: Int? = null,
    val busy: Boolean = false,
    /** Key and args of the progress line, with done and total. */
    val progress: Triple<CodeNotice, Int, Int>? = null,
    val lastResult: CodeNotice? = null,
) {
    val proposed get() = fixes.filter { it.status == "proposed" || it.status == "triaged" }
    val approved get() = fixes.filter { it.status == "approved" }
    val applicable get() = approved.filter { it.freshnessState == "current" }
    val waiting get() = proposed + approved
    val outOfDate get() = waiting.filter { it.freshnessState == "out_of_date" }
    val finished get() = fixes.filter { it.status == "applied" || it.status == "rejected" }
    val rejectAllCount get() = maxOf(counts?.waiting ?: 0, waiting.size)
    val outOfDateCount get() = maxOf(counts?.outOfDate ?: 0, outOfDate.size)
    val finishedCount get() = maxOf(counts?.finished ?: 0, finished.size)
    val selected get() = fixes.firstOrNull { it.id == selectedId }
}

data class SelfEditView(val edit: SelfEditDto, val status: String?, val busy: Boolean = false, val conflicts: List<String>? = null, val message: CodeNotice? = null)

data class SelfImprovementUiState(
    val machine: SavedMachine? = null,
    val status: SiStatusDto? = null,
    val statusError: GxError? = null,
    val waiting: Int? = null,
    val edits: List<SelfEditView>? = null,
    val editsError: GxError? = null,
    val held: Int = 0,
    val runs: List<SiRunDto>? = null,
    val runsLoading: Boolean = false,
    val runsFilter: String = "all",
    val codeKeeps: List<PendingFixDto> = emptyList(),
    val scan: ScanState = ScanState(),
    val scanInBackground: Boolean = false,
    val scanCancelled: Boolean = false,
    val fixes: FixesState = FixesState(),
    val notice: CodeNotice? = null,
    val refusal: GxError.Refused? = null,
) {
    val shownRuns: List<SiRunDto>?
        get() = runs?.let { all ->
            when (runsFilter) {
                "all" -> all
                "success", "failed" -> all.filter { it.status == runsFilter }
                else -> all.filter { it.trigger == runsFilter }
            }
        }
}

/**
 * SelfImprovementPage.jsx on the phone: the switches and the self-check (ScanProgressModal, live
 * on self_improvement_progress with a 4 s poll behind it), pending fixes (FixesModal), the changes
 * Guaardvark made to itself with Revert, held code changes, recent runs and the code keeps.
 */
@HiltViewModel
class SelfImprovementViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(SelfImprovementUiState())
    val state: StateFlow<SelfImprovementUiState> = _state.asStateFlow()
    val pull = PullRefresh(viewModelScope)
    private var live: Job? = null
    private var scanJob: Job? = null
    private var scanTimeout: Job? = null

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch { client()?.let { loadAll(it) } }
    }

    fun refresh() = pull.pull { client()?.let { loadAll(it) } }

    private suspend fun loadAll(c: GxClient) = coroutineScope {
        launch { loadStatus(c) }
        launch { loadEdits(c) }
        launch { loadHeld(c) }
        launch { loadRuns(c) }
        launch { loadCodeKeeps(c) }
    }

    private suspend fun loadStatus(c: GxClient) = coroutineScope {
        val s = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/status") { status() }.data }.fold({ it to null }, { null to (it as? GxError ?: GxError.from(it)) }) }
        val w = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/count") { countFixes() }.data?.waiting ?: 0 }.getOrNull() }
        val (status, err) = s.await()
        _state.update { it.copy(status = status ?: it.status, statusError = err, waiting = w.await() ?: it.waiting) }
    }

    private suspend fun loadEdits(c: GxClient) {
        try {
            val edits = c.on(c.selfImprovement, "/api/self-edits") { selfEdits(50) }.edits
            _state.update { st ->
                val old = st.edits.orEmpty().associateBy { it.edit.id }
                st.copy(edits = edits.map { e -> old[e.id]?.copy(edit = e) ?: SelfEditView(e, e.status) }, editsError = null)
            }
        } catch (e: GxError) {
            _state.update { it.copy(editsError = e) }
        }
    }

    /** usePendingApprovals' held list: code the inbound guard holds, open scans only. */
    private suspend fun loadHeld(c: GxClient) {
        val n = runCatching { c.on(c.approvals, "/api/settings/inbound_guard/scans") { scans() }.data?.scans?.size ?: 0 }.getOrDefault(0)
        _state.update { it.copy(held = n) }
    }

    private suspend fun loadRuns(c: GxClient) {
        _state.update { it.copy(runsLoading = true) }
        val runs = runCatching { c.on(c.selfImprovement, "/api/self-improvement/runs") { runs(50, 0) }.data?.runs.orEmpty() }.getOrNull()
        _state.update { it.copy(runs = runs ?: it.runs ?: emptyList(), runsLoading = false) }
    }

    fun reloadRuns() = viewModelScope.launch { client()?.let { loadRuns(it) } }

    fun setRunsFilter(f: String) = _state.update { it.copy(runsFilter = f) }

    private suspend fun loadCodeKeeps(c: GxClient) {
        val keeps = runCatching { c.on(c.autoresearch, "/api/autoresearch/status") { status() }.codeKeeps }.getOrDefault(emptyList())
        _state.update { it.copy(codeKeeps = keeps) }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }
    fun clearRefusal() = _state.update { it.copy(refusal = null) }

    private fun refused(e: GxError): Boolean {
        if (e !is GxError.Refused) return false
        _state.update { it.copy(refusal = e) }
        return true
    }

    fun toggleEnabled() = viewModelScope.launch {
        val c = client() ?: return@launch
        val now = _state.value.status ?: return@launch
        try {
            c.on(c.selfImprovement, "/api/self-improvement/toggle") { toggle(buildJsonObject { put("enabled", !now.enabled) }) }
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = CodeNotice(text = e.say(), level = CodeNotice.Level.ERROR)) }
        }
        loadStatus(c)
    }

    fun toggleLock() = viewModelScope.launch {
        val c = client() ?: return@launch
        val now = _state.value.status ?: return@launch
        try {
            c.on(c.selfImprovement, "/api/self-improvement/lock-codebase") { lockCodebase(buildJsonObject { put("locked", !now.codebaseLocked) }) }
        } catch (e: GxError) {
            if (!refused(e)) _state.update { it.copy(notice = CodeNotice(text = e.say(), level = CodeNotice.Level.ERROR)) }
        }
        loadStatus(c)
    }

    // ---- The self-check ----

    fun startScan() {
        scanJob?.cancel()
        scanTimeout?.cancel()
        _state.update { it.copy(scan = ScanState(open = true, startedAt = System.currentTimeMillis()), scanInBackground = false, scanCancelled = false) }
        scanJob = viewModelScope.launch {
            val c = client() ?: return@launch
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            // The socket first, so the earliest events are not missed.
            launch {
                runCatching { socket.connect() }
                socket.state.collect { s -> _state.update { it.copy(scan = it.scan.copy(socketLive = s is com.guaardvark.mobile.net.SocketState.Connected)) } }
            }
            launch {
                socket.on("self_improvement_progress").collect { arg ->
                    val o = arg as? JSONObject ?: return@collect
                    val ev = ScanEvent(
                        runId = if (o.has("run_id") && !o.isNull("run_id")) o.optLong("run_id") else null,
                        stage = o.optString("stage").ifBlank { null },
                        status = o.optString("status").ifBlank { null },
                        detail = o.optString("detail").ifBlank { null },
                        progress = if (o.has("progress") && !o.isNull("progress")) o.optDouble("progress") else null,
                        currentFix = if (o.has("current_fix") && !o.isNull("current_fix")) o.optInt("current_fix") else null,
                        totalFixes = if (o.has("total_fixes") && !o.isNull("total_fixes")) o.optInt("total_fixes") else null,
                        trigger = o.optString("trigger").ifBlank { null },
                    )
                    val sc = _state.value.scan
                    val pinned = sc.live?.runId ?: sc.run?.id
                    if (ev.runId != null && pinned != null && pinned != ev.runId) return@collect
                    _state.update { it.copy(scan = it.scan.copy(live = ev)) }
                    if (ev.stage in setOf("complete", "error", "cancelled")) {
                        delay(400)
                        poll(c)
                        finishScan()
                    }
                }
            }
            val dispatched = try {
                c.on(c.selfImprovement, "/api/self-improvement/trigger") { trigger() }.data
            } catch (e: GxError) {
                if (!refused(e)) _state.update { it.copy(scan = it.scan.copy(error = e.say(), errorKey = "settingsSections.scanProgress.dispatchFailed")) }
                null
            } ?: run { finishScan(); return@launch }
            _state.update { it.copy(scan = it.scan.copy(dispatched = true, taskId = (dispatched["task_id"] as? JsonPrimitive)?.contentOrNull)) }
            scanTimeout = launch {
                delay(SCAN_TIMEOUT_MS)
                val sc = _state.value.scan
                if (sc.run == null || sc.run.status == "running") {
                    _state.update { it.copy(scan = it.scan.copy(errorKey = "settingsSections.scanProgress.timedOut")) }
                    finishScan()
                }
            }
            delay(500)
            while (!_state.value.scan.finished) {
                poll(c)
                if (_state.value.scan.finished) break
                delay(SCAN_POLL_MS)
            }
        }
    }

    /** ScanProgressModal's poll: the newest run (only one that started after the scan was opened), the fixes and the status. */
    private suspend fun poll(c: GxClient) = coroutineScope {
        val runs = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/runs") { runs(1, 0) }.data?.runs?.firstOrNull() }.getOrNull() }
        val fixes = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/pending-fixes") { fixes(20) }.data.orEmpty() }.getOrNull() }
        val status = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/status") { status() }.data }.getOrNull() }
        val latest = runs.await()
        val st = status.await()
        val sc = _state.value.scan
        if (latest != null && (parseServerTime(latest.timestamp) ?: 0) >= sc.startedAt - 5000) {
            val reported = st?.status ?: st?.lastRun?.takeIf { it.id == latest.id }?.status
            val row = if (reported != null && reported != latest.status) latest.copy(status = reported) else latest
            _state.update { it.copy(scan = it.scan.copy(run = row)) }
            if (_state.value.scan.terminal) finishScan()
        }
        fixes.await()?.let { f -> _state.update { it.copy(scan = it.scan.copy(fixes = f)) } }
    }

    /** The scan ended: refresh the page and, when it proposed anything, open the fixes as the web page does. */
    private fun finishScan() {
        if (_state.value.scan.finished) return
        _state.update { it.copy(scan = it.scan.copy(finished = true)) }
        scanTimeout?.cancel()
        val sc = _state.value.scan
        viewModelScope.launch {
            client()?.let { loadStatus(it); loadRuns(it) }
            if (sc.phase == "cancelled") {
                _state.update { it.copy(scanCancelled = true, scanInBackground = false) }
                return@launch
            }
            _state.update { it.copy(scanInBackground = false) }
            val proposed = sc.run?.changes?.isNotEmpty() == true || sc.run?.status == "success"
            if (proposed && sc.open) {
                _state.update { it.copy(scan = it.scan.copy(open = false)) }
                openFixes()
            }
        }
        scanJob?.cancel()
    }

    /** Close while running leaves the scan going on the machine, as the web page's X does. */
    fun closeScan() {
        val sc = _state.value.scan
        if (sc.phase == "cancelling") return
        if (sc.running) {
            scanJob?.cancel()
            scanTimeout?.cancel()
            _state.update { it.copy(scan = it.scan.copy(open = false), scanInBackground = true) }
        } else {
            _state.update { it.copy(scan = it.scan.copy(open = false)) }
        }
    }

    fun cancelScan() = viewModelScope.launch {
        val c = client() ?: return@launch
        val sc = _state.value.scan
        _state.update { it.copy(scan = it.scan.copy(cancelRequested = true)) }
        // resolveScanId: the run's scan_id or id; the task id is not a scan id the route takes.
        val id = sc.run?.scanId ?: sc.run?.id ?: sc.live?.runId
        if (id == null) return@launch
        try {
            val r = c.on(c.selfImprovement, "/api/self-improvement/scans/$id/cancel") { cancelScan(id) }.data
            val reported = (r?.get("status") as? JsonPrimitive)?.contentOrNull
            if (reported != null && reported != "cancelled" && reported != "running") {
                _state.update { it.copy(scan = it.scan.copy(run = (it.scan.run ?: SiRunDto(id)).copy(status = reported))) }
            }
        } catch (e: GxError) {
            _state.update { it.copy(scan = it.scan.copy(cancelRequested = false, error = e.say(), errorKey = "settingsSections.scanProgress.cancelFailed")) }
        }
    }

    // ---- Pending fixes ----

    fun openFixes() {
        _state.update { it.copy(fixes = FixesState(open = true)) }
        viewModelScope.launch { client()?.let { loadFixes(it) } }
    }

    fun closeFixes() {
        _state.update { it.copy(fixes = FixesState()) }
        viewModelScope.launch { client()?.let { loadStatus(it); loadCodeKeeps(it) } }
    }

    fun reloadFixes() = viewModelScope.launch { client()?.let { loadFixes(it) } }

    private suspend fun loadFixes(c: GxClient) = coroutineScope {
        _state.update { it.copy(fixes = it.fixes.copy(loading = true, error = null)) }
        val counts = async { runCatching { c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/count") { countFixes(1) }.data }.getOrNull() }
        try {
            val list = c.on(c.selfImprovement, "/api/self-improvement/pending-fixes") { fixes(100) }.data.orEmpty()
            _state.update { it.copy(fixes = it.fixes.copy(fixes = list, counts = counts.await(), loading = false)) }
        } catch (e: GxError) {
            counts.cancel()
            if (!refused(e)) _state.update { it.copy(fixes = it.fixes.copy(error = e.say(), loading = false)) } else _state.update { it.copy(fixes = it.fixes.copy(loading = false)) }
        }
    }

    fun setFixFilter(f: String) = _state.update { it.copy(fixes = it.fixes.copy(filter = f)) }
    fun selectFix(id: Int?) = _state.update { it.copy(fixes = it.fixes.copy(selectedId = id)) }
    fun clearFixResult() = _state.update { it.copy(fixes = it.fixes.copy(lastResult = null)) }

    /** FixesModal.runAction: one action over one or many fixes in turn, with progress. */
    fun runFixAction(kind: String, targets: List<PendingFixDto>) = viewModelScope.launch {
        val c = client() ?: return@launch
        if (targets.isEmpty()) return@launch
        _state.update { it.copy(fixes = it.fixes.copy(busy = true, lastResult = null)) }
        val failures = mutableListOf<String>()
        var changedSince: Int? = null
        var refusal: GxError.Refused? = null
        targets.forEachIndexed { i, fix ->
            _state.update {
                it.copy(fixes = it.fixes.copy(progress = Triple(CodeNotice("settingsAccess.fixes.actions.$kind.progress", mapOf("id" to fix.id, "path" to fix.filePath.orEmpty())), i, targets.size)))
            }
            try {
                val body = buildJsonObject { put("reviewer", "user"); put("notes", "") }
                when (kind) {
                    "approve" -> c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/approve") { approveFix(fix.id, body) }
                    "reject" -> c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/reject") { rejectFix(fix.id, body) }
                    else -> c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/apply") {
                        applyFix(fix.id, buildJsonObject { put("accept_changed_file", fix.freshnessState == "file_changed") })
                    }
                }
            } catch (e: GxError) {
                if (e is GxError.Refused) refusal = e
                if (kind == "apply" && targets.size == 1 && e is GxError.Server && e.code == "FIX_FILE_CHANGED") changedSince = fix.id
                else failures += "#${fix.id}: ${e.say()}"
            }
        }
        _state.update { it.copy(fixes = it.fixes.copy(progress = null)) }
        loadFixes(c)
        val ok = targets.size - failures.size - (if (changedSince != null) 1 else 0)
        val result = when {
            changedSince != null -> CodeNotice("settingsAccess.fixes.applyFileChangedSince", mapOf("id" to changedSince), level = CodeNotice.Level.ERROR)
            targets.size == 1 && failures.isNotEmpty() -> CodeNotice(text = failures.first(), level = CodeNotice.Level.ERROR)
            targets.size == 1 -> CodeNotice("settingsAccess.fixes.actions.$kind.one", mapOf("id" to targets.first().id), level = CodeNotice.Level.SUCCESS)
            failures.isNotEmpty() -> CodeNotice(
                "settingsAccess.fixes.withFailures",
                mapOf("summary" to ManyKey("settingsAccess.fixes.actions.$kind.many", ok, targets.size), "failures" to failures.joinToString("; ")),
                level = if (ok > 0) CodeNotice.Level.WARNING else CodeNotice.Level.ERROR,
            )
            else -> CodeNotice("settingsAccess.fixes.actions.$kind.many", mapOf("ok" to ok, "total" to targets.size), level = CodeNotice.Level.SUCCESS)
        }
        _state.update { it.copy(fixes = it.fixes.copy(busy = false, lastResult = result), refusal = refusal ?: it.refusal) }
    }

    /** Reject all, Reject out of date and Clear: one request each, the server picks the fixes. */
    fun runBulk(kind: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(fixes = it.fixes.copy(busy = true, lastResult = null)) }
        val result = try {
            if (kind == "clear") {
                val r = c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/clear") { clearFinished() }.data
                CodeNotice("settingsAccess.fixes.cleared", mapOf("count" to r.int("cleared")), level = CodeNotice.Level.SUCCESS)
            } else {
                val body = buildJsonObject { if (kind == "rejectOutOfDate") put("only", "out_of_date"); put("reviewer", "user"); put("notes", "") }
                val r = c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/reject-all") { rejectAll(body) }.data
                CodeNotice("settingsAccess.fixes.rejectedAll", mapOf("count" to r.int("rejected")), level = CodeNotice.Level.SUCCESS)
            }
        } catch (e: GxError) {
            refused(e)
            CodeNotice(if (kind == "clear") "settingsAccess.fixes.clearFailed" else "settingsAccess.fixes.rejectAllFailed", mapOf("error" to e.say()), level = CodeNotice.Level.ERROR)
        }
        loadFixes(c)
        _state.update { it.copy(fixes = it.fixes.copy(busy = false, lastResult = result)) }
    }

    /** A code keep: approve or reject the staged fix, as the page's handleCodeKeep. */
    fun decideCodeKeep(fix: PendingFixDto, approve: Boolean, approvedKey: String = "selfImprovement.codeKeeps.approved") = viewModelScope.launch {
        val c = client() ?: return@launch
        val body = buildJsonObject { put("reviewer", "user"); put("notes", "") }
        val notice = try {
            if (approve) {
                c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/approve") { approveFix(fix.id, body) }
                CodeNotice(approvedKey, level = CodeNotice.Level.SUCCESS)
            } else {
                c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/reject") { rejectFix(fix.id, body) }
                CodeNotice("selfImprovement.codeKeeps.rejected")
            }
        } catch (e: GxError) {
            refused(e)
            CodeNotice(if (approve) "selfImprovement.codeKeeps.approveFailed" else "selfImprovement.codeKeeps.rejectFailed", mapOf("error" to e.say()), level = CodeNotice.Level.ERROR)
        }
        _state.update { it.copy(notice = notice) }
        loadCodeKeeps(c)
    }

    // ---- Self-edits ----

    /** SelfEditNotice.revert: the group when there is one; force after the person saw the conflicts. */
    fun revertEdit(id: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        val view = _state.value.edits?.firstOrNull { it.edit.id == id } ?: return@launch
        val force = view.conflicts != null
        fun upd(f: (SelfEditView) -> SelfEditView) = _state.update { st -> st.copy(edits = st.edits?.map { if (it.edit.id == id) f(it) else it }) }
        upd { it.copy(busy = true, message = null) }
        try {
            val target = view.edit.group ?: view.edit.id
            val r = c.on(c.selfImprovement, "/api/self-edits/$target/revert") { revertSelfEdit(target, buildJsonObject { put("force", force) }) }
            val restart = (r["restart_needed"] as? JsonPrimitive)?.contentOrNull == "true"
            upd { it.copy(busy = false, status = "reverted", conflicts = null, message = if (restart) CodeNotice("chat.selfEdit.revertedRestart") else null) }
            loadEdits(c)
        } catch (e: GxError) {
            val conflicts = ((e as? GxError.Server)?.takeIf { it.status == 409 }?.body?.get("conflicts") as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
            if (conflicts != null) upd { it.copy(busy = false, conflicts = conflicts) }
            else {
                refused(e)
                upd { it.copy(busy = false, message = CodeNotice(text = e.say())) }
            }
        }
    }

    companion object {
        const val SCAN_POLL_MS = 4_000L
        /** The web page gives up on a scan whose run row never appears after three minutes. */
        const val SCAN_TIMEOUT_MS = 180_000L
    }
}

private fun JsonObject?.int(k: String): Int = (this?.get(k) as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()?.toInt() ?: 0
