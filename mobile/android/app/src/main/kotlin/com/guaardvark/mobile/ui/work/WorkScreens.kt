package com.guaardvark.mobile.ui.work

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.SwarmDto
import com.guaardvark.mobile.net.SwarmIdBody
import com.guaardvark.mobile.net.TrainingJobDto
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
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
import javax.inject.Inject

/** A one-line result of a stop: a web UI key with arguments, or the machine's words. */
data class WorkNotice(val key: String? = null, val text: String? = null, val args: Map<String, Any?> = emptyMap(), val error: Boolean = false)

data class WorkUiState(
    val swarms: List<SwarmDto> = emptyList(),
    val training: List<TrainingJobDto> = emptyList(),
    val loaded: Boolean = false,
    val error: GxError? = null,
    val busy: String? = null,
    val notice: WorkNotice? = null,
)

/**
 * Swarm and training progress while one of the two screens is shown: the swarm list every
 * 10 s and on each swarm:event (SwarmPage.jsx POLL_INTERVAL, subscribe_swarm), training jobs
 * every 5 s (TrainingPage.jsx's jobs tab).
 */
@HiltViewModel
class WorkViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(WorkUiState())
    val state: StateFlow<WorkUiState> = _state.asStateFlow()
    private var machine: SavedMachine? = null
    private var live: Job? = null

    private suspend fun client(): GxClient? {
        val m = machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { machine = it } ?: return null
        return connections.client(m)
    }

    private var poll: Job? = null
    private var shown: WorkKind? = null
    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    fun setActive(kind: WorkKind?) {
        live?.cancel()
        poll?.cancel()
        shown = kind
        kind ?: return
        live = viewModelScope.launch {
            val c = client() ?: return@launch
            if (kind == WorkKind.SWARM) {
                val socket = connections.socket(machine!!)
                socket.connect()
                socket.emitSticky("subscribe_swarm", "subscribe_swarm")
                launch { socket.on("swarm:event").collect { loadSwarms(c) } }
            }
        }
        poll = timed(kind, readFirst = true)
    }

    private fun timed(kind: WorkKind, readFirst: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        if (!readFirst) delay(kind.periodMs)
        while (true) {
            read(kind, c)
            delay(kind.periodMs)
        }
    }

    private suspend fun read(kind: WorkKind, c: GxClient) = if (kind == WorkKind.SWARM) loadSwarms(c) else loadTraining(c)

    /** Pull to refresh: the list read now; the timed read starts its count again after it. */
    fun pull(kind: WorkKind) = pulls.pull {
        val c = client() ?: return@pull
        poll?.cancel()
        try {
            read(kind, c)
        } finally {
            if (shown == kind) {
                poll?.cancel()
                poll = timed(kind, readFirst = false)
            }
        }
    }

    private suspend fun loadSwarms(c: GxClient) = try {
        val s = c.on(c.work, "/api/swarm/status") { swarms() }.data?.swarms.orEmpty()
        _state.update { it.copy(swarms = s, loaded = true, error = null) }
    } catch (e: GxError) {
        _state.update { it.copy(loaded = true, error = e) }
    }

    private suspend fun loadTraining(c: GxClient) = try {
        val j = c.on(c.work, "/api/training/jobs") { trainingJobs() }.data.orEmpty()
        _state.update { it.copy(training = j, loaded = true, error = null) }
    } catch (e: GxError) {
        _state.update { it.copy(loaded = true, error = e) }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    /** SwarmPage.jsx:handleCancel. */
    fun cancelSwarm(id: String) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = id) }
        try {
            val r = c.on(c.work, "/api/swarm/cancel") { cancelSwarm(SwarmIdBody(id)) }
            _state.update { it.copy(notice = WorkNotice(text = r.message, key = "swarm.messages.cancelled".takeIf { r.message == null })) }
        } catch (e: GxError) {
            _state.update { it.copy(notice = WorkNotice(text = (e as? GxError.Server)?.serverMessage ?: e.message, error = true), error = e as? GxError.Refused) }
        } finally {
            _state.update { it.copy(busy = null) }
            loadSwarms(c)
        }
    }

    /** TrainingPage.jsx:handleCancelJob. */
    fun cancelTraining(id: Int) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busy = id.toString()) }
        try {
            c.on(c.work, "/api/training/jobs/$id/cancel") { cancelTraining(id) }
            _state.update { it.copy(notice = WorkNotice(key = "training.jobs.cancelled")) }
        } catch (e: GxError) {
            val why = (e as? GxError.Server)?.serverMessage ?: e.message ?: ""
            _state.update { it.copy(notice = WorkNotice(key = "training.jobs.cancelFailed", args = mapOf("error" to why), error = true), error = e as? GxError.Refused) }
        } finally {
            _state.update { it.copy(busy = null) }
            loadTraining(c)
        }
    }

    fun machineId(): String? = machine?.id
}

/** [periodMs] is each page's own poll: SwarmPage.jsx POLL_INTERVAL, TrainingPage.jsx's jobs tab. */
enum class WorkKind(val periodMs: Long) { SWARM(10_000L), TRAINING(5_000L) }

data class WorkActions(
    val cancelSwarm: (String) -> Unit = {},
    val cancelTraining: (Int) -> Unit = {},
    val clearNotice: () -> Unit = {},
    val openWeb: (String) -> Unit = {},
    val addKey: () -> Unit = {},
)

@Composable
fun WorkScreen(kind: WorkKind, openWeb: (String) -> Unit, onAddKey: () -> Unit, vm: WorkViewModel = hiltViewModel()) {
    val owner = LocalLifecycleOwner.current
    DisposableEffect(owner, kind) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(kind)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(null)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(kind)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(null) }
    }
    val state by vm.state.collectAsStateWithLifecycle()
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val actions = WorkActions(
        cancelSwarm = { vm.cancelSwarm(it) }, cancelTraining = { vm.cancelTraining(it) }, clearNotice = vm::clearNotice,
        openWeb = openWeb, addKey = onAddKey,
    )
    com.guaardvark.mobile.ui.common.RefreshBox(pulling, { vm.pull(kind) }, Modifier.fillMaxSize()) {
        if (kind == WorkKind.SWARM) SwarmContent(state, actions) else TrainingContent(state, actions)
    }
}

@Composable
private fun Header(title: String, web: String, actions: WorkActions, state: WorkUiState) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
        // Launching and editing stay in the web UI's forms.
        TextButton(onClick = { actions.openWeb(web) }) { Text(stringResource(R.string.open_in_web_ui)) }
    }
    state.notice?.let { n ->
        Card(Modifier.fillMaxWidth().testTag("workNotice")) {
            Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(n.text ?: n.key?.let { tr(it, *n.args.toList().toTypedArray()) } ?: "", Modifier.weight(1f),
                    color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                TextButton(onClick = actions.clearNotice) { Text(tr("common.dismiss")) }
            }
        }
    }
    state.error?.let { e -> if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error) }
}

/** SwarmPage.jsx's swarm cards: status, progress, tasks, and Cancel while running. */
@Composable
fun SwarmContent(state: WorkUiState, actions: WorkActions) {
    LazyColumn(Modifier.fillMaxSize().testTag("swarms"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Header(tr("swarm.title"), "/swarm", actions, state) }
        if (state.loaded && state.swarms.isEmpty() && state.error == null) item {
            Column {
                Text(tr("swarm.empty.title"), style = MaterialTheme.typography.titleSmall)
                Text(tr("swarm.empty.description"), style = MaterialTheme.typography.bodySmall)
            }
        }
        items(state.swarms, key = { it.swarmId }) { s ->
            Card(Modifier.fillMaxWidth().testTag("swarm-${s.swarmId}")) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(s.swarmId, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                        Text(
                            when { s.status == "failed" -> tr("swarm.swarmStatus.failed"); s.running -> tr("swarm.swarmStatus.running"); else -> tr("swarm.swarmStatus.completed") },
                            color = if (s.status == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
                        )
                    }
                    if (s.flightMode) Text(tr("swarm.flightMode"), style = MaterialTheme.typography.labelSmall)
                    s.error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    val total = s.tasks.size
                    Text(tr("swarm.card.progress", "done" to s.doneCount, "total" to total) + " · " +
                        (if (s.runningCount > 0) tr("swarm.card.activeAgents", "count" to s.runningCount) else stringResource(R.string.swarm_free)), style = MaterialTheme.typography.bodySmall)
                    if (total > 0) LinearProgressIndicator({ s.doneCount.toFloat() / total }, Modifier.fillMaxWidth())
                    s.tasks.forEach { t ->
                        Text("${t.title ?: t.id} · ${taskStatus(t.status)}" + (t.elapsed?.let { " · $it" } ?: ""), style = MaterialTheme.typography.bodySmall)
                    }
                    if (s.running) {
                        OutlinedButton(onClick = { actions.cancelSwarm(s.swarmId) }, enabled = state.busy == null, modifier = Modifier.testTag("cancelSwarm")) {
                            Text(tr("swarm.actions.cancel"))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun taskStatus(wire: String): String {
    val key = when (wire) { "needs_review" -> "needsReview"; "no_changes" -> "noChanges"; "timed_out" -> "timedOut"; else -> wire }
    return tr("swarm.taskStatus.$key").takeUnless { it.startsWith("swarm.") } ?: wire
}

/** TrainingPage.jsx's jobs tab: status, progress with its stage, and Cancel while running. */
@Composable
fun TrainingContent(state: WorkUiState, actions: WorkActions) {
    LazyColumn(Modifier.fillMaxSize().testTag("trainingJobs"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Header(tr("training.jobs.title"), "/training", actions, state) }
        if (state.loaded && state.training.isEmpty() && state.error == null) item { Text(tr("training.jobs.empty")) }
        items(state.training, key = { it.id }) { j ->
            Card(Modifier.fillMaxWidth().testTag("training-${j.id}")) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(j.name ?: "#${j.id}", Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                        Text(j.status, color = if (j.status.startsWith("failed")) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
                    }
                    j.baseModel?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                    if (j.status == "running") {
                        val p = (j.progress ?: 0.0)
                        LinearProgressIndicator({ (p / 100).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth())
                        Text(tr("training.jobs.progress", "progress" to p, "stage" to (j.pipelineStage ?: tr("training.jobs.processing"))), style = MaterialTheme.typography.bodySmall)
                        OutlinedButton(onClick = { actions.cancelTraining(j.id) }, enabled = state.busy == null, modifier = Modifier.testTag("cancelTraining")) {
                            Text(tr("training.common.cancel"))
                        }
                    }
                    j.errorMessage?.let { Text(tr("training.jobs.error", "error" to it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}
