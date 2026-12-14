package com.guaardvark.mobile.ui.code

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.ArExperimentDto
import com.guaardvark.mobile.net.ArPromotionDto
import com.guaardvark.mobile.net.ArRunDto
import com.guaardvark.mobile.net.ArStatusDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.PendingFixDto
import com.guaardvark.mobile.ui.common.PullRefresh
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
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
import javax.inject.Inject

data class AutoresearchUiState(
    val machine: SavedMachine? = null,
    val loading: Boolean = true,
    val runs: List<ArRunDto> = emptyList(),
    val promotions: List<ArPromotionDto> = emptyList(),
    val metrics: List<ArExperimentDto> = emptyList(),
    val status: ArStatusDto? = null,
    val statusError: GxError? = null,
    val settings: Map<String, String> = emptyMap(),
    val savedKeys: Set<String> = emptySet(),
    val mode: String = "unified",
    val budgetHours: String = "6",
    val starting: Boolean = false,
    val stopping: Boolean = false,
    val resetting: Boolean = false,
    val regenerating: Boolean = false,
    val selectedRun: ArRunDto? = null,
    val runLoading: Boolean = false,
    val savingLedger: Boolean = false,
    val notice: CodeNotice? = null,
    val refusal: GxError.Refused? = null,
) {
    val codeKeeps: List<PendingFixDto> get() = status?.codeKeeps.orEmpty()

    /** A run under way: one listed as running or pending, else the status' active run. */
    val activeRun: ArRunDto? get() = runs.firstOrNull { it.status == "running" || it.status == "pending" } ?: status?.activeRun
}

/**
 * AutoresearchPage.jsx on the phone: the overnight run (mode, budget, start, stop, eval pairs, live
 * progress), the settings that save one field at a time, runs with their report and ledger,
 * promotions with activate and revert, the experiment ledger, and the code keeps. Live on
 * autoresearch:experiment_complete and autoresearch:run_complete, with the page's 30 s poll behind it.
 */
@HiltViewModel
class AutoresearchViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
    @param:ApplicationContext private val context: Context,
) : ViewModel() {
    private val _state = MutableStateFlow(AutoresearchUiState())
    val state: StateFlow<AutoresearchUiState> = _state.asStateFlow()
    val pull = PullRefresh(viewModelScope)
    private var live: Job? = null
    private val savedTimers = mutableMapOf<String, Job>()

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?: return null.also { _state.update { it.copy(loading = false) } }
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun setActive(active: Boolean) {
        live?.cancel()
        if (!active) return
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            launch { fetchAll(c) }
            launch {
                while (true) {
                    delay(POLL_MS)
                    launch { fetchRuns(c) }
                    fetchStatus(c)
                }
            }
            val m = _state.value.machine ?: return@launch
            val socket = connections.socket(m)
            runCatching { socket.connect() }
            launch {
                socket.on("autoresearch:experiment_complete").collect {
                    launch { fetchMetrics(c) }; launch { fetchRuns(c) }; fetchStatus(c)
                }
            }
            socket.on("autoresearch:run_complete").collect {
                launch { fetchRuns(c) }; launch { fetchPromotions(c) }; launch { fetchMetrics(c) }; fetchStatus(c)
            }
        }
    }

    fun refresh() = pull.pull { client()?.let { fetchAll(it) } }

    private suspend fun fetchAll(c: GxClient) {
        coroutineScope {
            launch { fetchRuns(c) }
            launch { fetchPromotions(c) }
            launch { fetchMetrics(c) }
            launch { fetchStatus(c) }
            launch { fetchSettings(c) }
        }
        _state.update { it.copy(loading = false) }
    }

    private suspend fun fetchRuns(c: GxClient) {
        runCatching { c.on(c.autoresearch, "/api/autoresearch/runs") { runs() }.runs }.getOrNull()?.let { r -> _state.update { it.copy(runs = r) } }
    }

    private suspend fun fetchPromotions(c: GxClient) {
        runCatching { c.on(c.autoresearch, "/api/autoresearch/promotions") { promotions() }.promotions }.getOrNull()?.let { p -> _state.update { it.copy(promotions = p) } }
    }

    private suspend fun fetchMetrics(c: GxClient) {
        runCatching { c.on(c.autoresearch, "/api/autoresearch/metrics") { metrics(50) }.experiments }.getOrNull()?.let { m -> _state.update { it.copy(metrics = m) } }
    }

    private suspend fun fetchStatus(c: GxClient) {
        try {
            val s = c.on(c.autoresearch, "/api/autoresearch/status") { status() }
            _state.update { it.copy(status = s, statusError = null) }
        } catch (e: GxError) {
            _state.update { it.copy(statusError = e) }
        }
    }

    private suspend fun fetchSettings(c: GxClient) {
        runCatching { c.on(c.autoresearch, "/api/autoresearch/settings") { settings() } }.getOrNull()?.let { o ->
            _state.update { it.copy(settings = o.mapValues { (_, v) -> (v as? JsonPrimitive)?.contentOrNull.orEmpty() }) }
        }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }
    fun clearRefusal() = _state.update { it.copy(refusal = null) }
    fun setMode(m: String) = _state.update { it.copy(mode = m) }
    fun setBudget(h: String) = _state.update { it.copy(budgetHours = h.filter(Char::isDigit).take(2)) }

    private fun fail(key: String, e: GxError, extra: Map<String, Any?> = emptyMap()) {
        if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
        _state.update { it.copy(notice = CodeNotice(key, extra + ("error" to e.say()), level = CodeNotice.Level.ERROR)) }
    }

    fun stop() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(stopping = true) }
        try {
            c.on(c.autoresearch, "/api/autoresearch/stop") { stop() }
            _state.update { it.copy(notice = CodeNotice("autoresearch.run.stopRequested")) }
            launch { fetchRuns(c) }
            fetchStatus(c)
        } catch (e: GxError) {
            fail("autoresearch.run.stopFailed", e)
        } finally {
            _state.update { it.copy(stopping = false) }
        }
    }

    /** handleResearchTonight: 422 is a refusal before anything was queued, 409 a run already going. */
    fun researchTonight() = viewModelScope.launch {
        val c = client() ?: return@launch
        val st = _state.value
        _state.update { it.copy(starting = true) }
        try {
            val r = c.on(c.autoresearch, "/api/autoresearch/runs") {
                createRun(buildJsonObject { put("mode", st.mode); put("budget_hours", st.budgetHours.toIntOrNull()?.takeIf { it > 0 } ?: 6) })
            }
            val warnings = (r["warnings"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
            _state.update {
                it.copy(notice = if (warnings.isNotEmpty()) CodeNotice("autoresearch.run.startedWithWarning", mapOf("warning" to Reasons(warnings.joinToString("; "))), level = CodeNotice.Level.WARNING)
                else CodeNotice("autoresearch.run.started", level = CodeNotice.Level.SUCCESS))
            }
            launch { fetchRuns(c) }
            fetchStatus(c)
        } catch (e: GxError) {
            val status = (e as? GxError.Server)?.status
            when {
                status == 422 -> {
                    _state.update { it.copy(notice = CodeNotice("autoresearch.run.notRun", mapOf("reason" to Reasons(e.say())), level = CodeNotice.Level.WARNING)) }
                    launch { fetchRuns(c) }
                    fetchStatus(c)
                }
                status == 409 -> _state.update { it.copy(notice = CodeNotice("autoresearch.run.alreadyRunning", level = CodeNotice.Level.WARNING)) }
                else -> fail("autoresearch.run.startFailed", e)
            }
        } finally {
            _state.update { it.copy(starting = false) }
        }
    }

    fun regeneratePairs() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(regenerating = true) }
        try {
            val r = c.on(c.autoresearch, "/api/autoresearch/eval-pairs/regenerate") { regenerateEvalPairs() }
            val n = (r["count"] as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()?.toInt() ?: 0
            _state.update { it.copy(notice = CodeNotice("autoresearch.evalPairs.regenerated", mapOf("count" to n), level = CodeNotice.Level.SUCCESS)) }
            fetchStatus(c)
        } catch (e: GxError) {
            fail("autoresearch.evalPairs.regenerateFailed", e)
        } finally {
            _state.update { it.copy(regenerating = false) }
        }
    }

    /** saveSetting: on failure the stored value stands, so a refused save never looks like it took. */
    fun saveSetting(key: String, value: String, name: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        if ((_state.value.settings[key] ?: "") == value) return@launch
        try {
            c.on(c.autoresearch, "/api/autoresearch/settings") { updateSettings(buildJsonObject { put(key, value) }) }
            _state.update { it.copy(settings = it.settings + (key to value), savedKeys = it.savedKeys + key) }
            savedTimers.remove(key)?.cancel()
            savedTimers[key] = launch {
                delay(SAVED_SHOWN_MS)
                _state.update { it.copy(savedKeys = it.savedKeys - key) }
            }
        } catch (e: GxError) {
            // A new map makes the fields read the stored value again.
            _state.update { it.copy(settings = it.settings.toMap()) }
            fail("autoresearch.settings.saveFailed", e, mapOf("setting" to name))
        }
    }

    fun resetConfig() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(resetting = true) }
        try {
            c.on(c.autoresearch, "/api/autoresearch/config/reset") { resetConfig() }
            fetchAll(c)
            _state.update { it.copy(notice = CodeNotice("autoresearch.settings.resetDone", level = CodeNotice.Level.SUCCESS)) }
        } catch (e: GxError) {
            fail("autoresearch.settings.resetFailed", e)
        } finally {
            _state.update { it.copy(resetting = false) }
        }
    }

    fun selectRun(id: String?) = viewModelScope.launch {
        if (id == null) { _state.update { it.copy(selectedRun = null) }; return@launch }
        val c = client() ?: return@launch
        _state.update { it.copy(runLoading = true, selectedRun = it.runs.firstOrNull { r -> r.id == id }) }
        try {
            val r = c.on(c.autoresearch, "/api/autoresearch/runs/$id") { run(id) }
            _state.update { it.copy(selectedRun = r) }
        } catch (e: GxError) {
            _state.update { it.copy(selectedRun = null) }
            fail("autoresearch.runs.loadFailed", e)
        } finally {
            _state.update { it.copy(runLoading = false) }
        }
    }

    /** The run's ledger, saved to Download/Guaardvark as the page's link downloads it. */
    fun saveLedger(run: ArRunDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val name = "${run.runTag ?: run.id}-ledger.tsv"
        _state.update { it.copy(savingLedger = true) }
        try {
            saveToPhone(context, c, "/api/autoresearch/runs/${run.id}/ledger", name, "document", null)
            _state.update { it.copy(notice = CodeNotice(res = R.string.saved_to, resArgs = listOf(name, SaveFolder.DOWNLOADS.shown), level = CodeNotice.Level.SUCCESS)) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val err = e as? GxError ?: GxError.from(e)
            _state.update { it.copy(notice = CodeNotice(text = err.say(), level = CodeNotice.Level.ERROR), refusal = err as? GxError.Refused ?: it.refusal) }
        } finally {
            _state.update { it.copy(savingLedger = false) }
        }
    }

    fun activatePromotion(p: ArPromotionDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = (p.id as? JsonPrimitive)?.contentOrNull ?: return@launch
        try {
            c.on(c.autoresearch, "/api/autoresearch/promotions/$id/activate") { activatePromotion(id) }
            _state.update { it.copy(notice = CodeNotice("autoresearch.promotions.activated", level = CodeNotice.Level.SUCCESS)) }
            fetchPromotions(c)
        } catch (e: GxError) {
            fail("autoresearch.promotions.activateFailed", e)
        }
    }

    fun revertPromotion() = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val r = c.on(c.autoresearch, "/api/autoresearch/promotions/revert") { revertPromotion() }
            val nothing = (r["status"] as? JsonPrimitive)?.contentOrNull == "nothing_active"
            _state.update { it.copy(notice = if (nothing) CodeNotice("autoresearch.promotions.nothingToRevert") else CodeNotice("autoresearch.promotions.reverted", level = CodeNotice.Level.SUCCESS)) }
            fetchPromotions(c)
        } catch (e: GxError) {
            fail("autoresearch.promotions.revertFailed", e)
        }
    }

    /** The page's handleCodeKeep, with this page's own approved line. */
    fun decideCodeKeep(fix: PendingFixDto, approve: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        val body = buildJsonObject { put("reviewer", "user"); put("notes", "") }
        val notice = try {
            if (approve) {
                c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/approve") { approveFix(fix.id, body) }
                CodeNotice("autoresearch.codeKeepApproved", level = CodeNotice.Level.SUCCESS)
            } else {
                c.on(c.selfImprovement, "/api/self-improvement/pending-fixes/${fix.id}/reject") { rejectFix(fix.id, body) }
                CodeNotice("selfImprovement.codeKeeps.rejected")
            }
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(refusal = e) }
            CodeNotice(if (approve) "selfImprovement.codeKeeps.approveFailed" else "selfImprovement.codeKeeps.rejectFailed", mapOf("error" to e.say()), level = CodeNotice.Level.ERROR)
        }
        _state.update { it.copy(notice = notice) }
        fetchStatus(c)
    }

    companion object {
        /** The page's poll of runs and status, as the dashboard card polls. */
        const val POLL_MS = 30_000L
        const val SAVED_SHOWN_MS = 2_500L
    }
}

/** A halt reason or warnings to be put in plain words (describeReasons) when shown. */
data class Reasons(val raw: String)
