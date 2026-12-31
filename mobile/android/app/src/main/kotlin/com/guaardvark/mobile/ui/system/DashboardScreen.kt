package com.guaardvark.mobile.ui.system

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Error
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material.icons.outlined.Language
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProgressJobDto
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import java.text.DateFormat
import java.time.OffsetDateTime
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.Date
import kotlin.math.roundToInt

@Composable
fun DashboardScreen(
    onAddKey: (String) -> Unit,
    /** The System Metrics tab: the native GPU, CPU and memory view. */
    onOpenMetrics: () -> Unit,
    onOpenWeb: (String) -> Unit,
    /** The Self-Improvement tab: the runs log and fixes, native. */
    onOpenSelfImprovement: () -> Unit = { onOpenWeb("/self-improvement") },
    vm: DashboardViewModel = hiltViewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // Live only while shown, as the page's socket and log poll live only while it is mounted.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
    var confirmRestart by remember { mutableStateOf(false) }
    var logsFull by remember { mutableStateOf(false) }
    var selfTestFull by remember { mutableStateOf(false) }
    var jobsOpen by rememberSaveable { mutableStateOf(false) }
    var familyOpen by rememberSaveable { mutableStateOf(false) }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }

    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    // Above the first service card: the summary, a notice, a refusal and the controls.
    val firstCard = 2 + listOfNotNull(state.notice, state.refusal).size

    LazyColumn(
        Modifier.fillMaxSize().testTag("systemDashboard"), state = list,
        contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item { Summary(state) { service -> scope.launch { list.animateScrollToItem(firstCard + service) } } }
        state.notice?.let { n -> item { NoticeLine(n, vm::clearNotice) } }
        state.refusal?.let { r -> item { RefusalNotice(r, addKey) } }

        item {
            Section(tr("devTools.controls.heading")) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    OutlinedButton(onClick = { vm.refreshAll() }) {
                        Icon(Icons.Default.Refresh, null, Modifier.size(18.dp)); Spacer(Modifier.size(6.dp)); Text(tr("devTools.controls.refreshAll"))
                    }
                    OutlinedButton(onClick = { vm.selfTest() }, enabled = !state.selfTestRunning, modifier = Modifier.testTag("selfTest")) {
                        Text(if (state.selfTestRunning) tr("devTools.controls.running") else tr("devTools.controls.selfTest"))
                    }
                    OutlinedButton(onClick = { confirmRestart = true }, modifier = Modifier.testTag("restartServices")) {
                        Text(tr("devTools.controls.restartServices"), color = MaterialTheme.colorScheme.tertiary)
                    }
                }
                state.selfTest?.let { result ->
                    HorizontalDivider()
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(tr("devTools.selfTest.resultsHeading"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                        IconButton(onClick = { selfTestFull = true }) { Icon(Icons.Default.Fullscreen, tr("devTools.selfTest.resultsHeading")) }
                    }
                    Text(result, maxLines = 8, overflow = TextOverflow.Ellipsis, fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }

        // In the order of the summary's chips, which scroll here.
        item { BackendCard(state, vm::refreshAll) }
        item { DatabaseCard(state, vm::refreshAll) }
        item { CeleryCard(state, vm::refreshAll) }
        item { RedisCard(state, vm::refreshAll) }

        item {
            JobsCard(
                state, expanded = jobsOpen, onExpand = { jobsOpen = !jobsOpen },
                onCleanup = vm::cleanupStuck, onIndex = vm::indexEntities, onRefresh = vm::refreshAll,
            )
        }

        item {
            Section(tr("devTools.failedTasks.heading")) {
                if (state.failedTasks.isEmpty()) Text(tr("devTools.failedTasks.none"), color = MaterialTheme.colorScheme.onSurfaceVariant)
                else state.failedTasks.forEach { t -> Text("${t.name.orEmpty()} - ${t.status.orEmpty()}", style = MaterialTheme.typography.bodyMedium) }
            }
        }

        item {
            Section(tr("devTools.logs.heading"), trailing = {
                IconButton(onClick = vm::refreshLogs, enabled = !state.logsLoading) { Icon(Icons.Default.Refresh, tr("devTools.actions.refresh")) }
                IconButton(onClick = { logsFull = true }) { Icon(Icons.Default.Fullscreen, tr("devTools.logs.heading")) }
            }) {
                val e = state.logsError
                if (e != null) {
                    if (e is GxError.Refused) RefusalNotice(e, addKey)
                    else Text(tr("devTools.logs.loadFailed", "error" to errorText(e)), color = MaterialTheme.colorScheme.error)
                } else {
                    LogBox(state.logs.lines().takeLast(14).joinToString("\n").ifEmpty { if (state.logsLoading) tr("devTools.loading") else tr("devTools.logs.empty") }, Modifier.clickable { logsFull = true })
                }
            }
        }

        item { PerformanceCard(state) }

        item {
            FamilyCard(state, familyOpen, onExpand = {
                familyOpen = !familyOpen
                if (familyOpen && state.family == null && state.advisor == null) vm.loadFamily()
            }, onRefresh = vm::loadFamily, onAddKey = addKey)
        }

        item {
            Section(tr("devTools.groups.checks")) {
                LinkRow(tr("devTools.metrics.heading"), onOpenMetrics)
                LinkRow(tr("devTools.selfImprovement.heading"), onOpenSelfImprovement)
                LinkRow(tr("devTools.diagnostics.heading"), { onOpenWeb("/dev-tools") }, web = true)
                LinkRow(tr("devTools.retrievalDebug.heading"), { onOpenWeb("/dev-tools") }, web = true)
            }
        }
    }

    if (confirmRestart) {
        AlertDialog(
            onDismissRequest = { confirmRestart = false },
            title = { Text(tr("devTools.controls.restartServices")) },
            text = { Text(stringResource(R.string.system_restart_confirm, state.machine?.name ?: "")) },
            confirmButton = {
                TextButton(onClick = { confirmRestart = false; vm.restartServices() }, modifier = Modifier.testTag("confirmRestart")) {
                    Text(tr("devTools.controls.restartServices"), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = { confirmRestart = false }) { Text(tr("dialogs.shared.cancel")) } },
        )
    }
    if (logsFull) {
        FullScreenText(tr("devTools.logs.heading"), state.logs.ifEmpty { tr("devTools.logs.empty") }, onRefresh = vm::refreshLogs, onClose = { logsFull = false }, scrollToEnd = true)
    }
    if (selfTestFull) {
        FullScreenText(tr("devTools.selfTest.resultsHeading"), state.selfTest ?: tr("devTools.selfTest.resultsEmpty"), onRefresh = null, onClose = { selfTestFull = false })
    }
}

private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull
private fun JsonObject.num(k: String) = (this[k] as? JsonPrimitive)?.doubleOrNull

@Composable
private fun healthWord(ok: Boolean) = if (ok) tr("devTools.status.healthy") else tr("devTools.status.error")

/** The four services at a glance; a tap goes to that service's card, where its version, queue or error is. */
@Composable
private fun Summary(state: DashboardUiState, onOpen: (Int) -> Unit) {
    val loading = state.backend.loading
    FlowRow(Modifier.fillMaxWidth().testTag("dashSummary"), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        listOf(
            "devTools.summary.backend" to state.backend, "devTools.summary.database" to state.database,
            "devTools.summary.celery" to state.celery, "devTools.summary.redis" to state.redis,
        ).forEachIndexed { i, (key, read) ->
            val ok = read.healthy
            val color = if (read.loading) MaterialTheme.colorScheme.onSurfaceVariant else if (ok) Color(0xFF2E9D5B) else MaterialTheme.colorScheme.error
            AssistChip(
                onClick = { onOpen(i) },
                modifier = Modifier.testTag("$key.chip"),
                label = { Text(if (loading && read.loading) tr(key, "state" to tr("devTools.checking")) else tr(key, "state" to healthWord(ok))) },
                leadingIcon = { Icon(if (ok) Icons.Default.CheckCircle else Icons.Default.Error, null, Modifier.size(18.dp), tint = color) },
            )
        }
    }
}

@Composable
private fun NoticeLine(n: DashNotice, onDismiss: () -> Unit) {
    val text = n.text ?: n.key?.let { tr(it, *n.args.toList().toTypedArray()) } ?: return
    val color = when (n.level) {
        DashNotice.Level.ERROR -> MaterialTheme.colorScheme.error
        DashNotice.Level.WARNING -> MaterialTheme.colorScheme.tertiary
        DashNotice.Level.SUCCESS -> MaterialTheme.colorScheme.primary
        DashNotice.Level.INFO -> MaterialTheme.colorScheme.onSurface
    }
    Card(Modifier.fillMaxWidth().testTag("dashNotice")) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f).padding(vertical = 8.dp), color = color)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

@Composable
private fun Section(title: String, trailing: (@Composable () -> Unit)? = null, content: @Composable () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                trailing?.invoke()
            }
            content()
        }
    }
}

/** A service card's body while it is being read, or the read's failure with Retry. */
@Composable
private fun ReadState(read: ServiceRead, onRetry: () -> Unit, ok: @Composable (JsonObject) -> Unit) {
    when {
        read.healthy -> ok(read.data!!)
        read.error != null || read.down != null -> Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
            Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                val msg = read.error?.let { errorText(it) }
                    ?: if (read.down == DashboardViewModel.SERVICE_DOWN) tr("devTools.errors.serviceDown") else read.down.orEmpty()
                Text(msg, Modifier.weight(1f).padding(vertical = 8.dp), color = MaterialTheme.colorScheme.onErrorContainer)
                TextButton(onClick = onRetry) { Text(tr("devTools.actions.retry")) }
            }
        }
        else -> Row(verticalAlignment = Alignment.CenterVertically) {
            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            Spacer(Modifier.size(8.dp))
            Text(tr("devTools.checking"))
        }
    }
}

@Composable
private fun StatusPill(text: String, icon: ImageVector = Icons.Default.CheckCircle, color: Color = Color(0xFF2E9D5B)) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(icon, null, Modifier.size(18.dp), tint = color)
        Text(text, color = color, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
private fun BackendCard(state: DashboardUiState, onRetry: () -> Unit) = Section(tr("devTools.backend.heading")) {
    ReadState(state.backend, onRetry) { h ->
        StatusPill(h.str("status") ?: "ok")
        h.str("version")?.let { Text(tr("devTools.backend.version", "version" to it)) }
        h.num("uptime_seconds")?.let { Text(tr("devTools.backend.uptime", "seconds" to it.roundToInt())) }
        if (h.str("index_loaded") == "true") Text(tr("devTools.backend.indexLoaded"), color = Color(0xFF2E9D5B))
    }
}

@Composable
private fun DatabaseCard(state: DashboardUiState, onRetry: () -> Unit) = Section(tr("devTools.database.heading")) {
    ReadState(state.database, onRetry) { d ->
        val ok = d.str("status") == "ok"
        if (ok) StatusPill(tr("devTools.database.upToDate"))
        else StatusPill(tr("devTools.database.needsUpdate"), Icons.Default.Warning, MaterialTheme.colorScheme.tertiary)
        Text(tr("devTools.database.current", "revision" to (d.str("db_revision") ?: tr("devTools.database.noRevision"))))
        val heads = (d["heads"] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull } ?: listOfNotNull(d.str("head"))
        Text(tr("devTools.database.heads", "heads" to heads.joinToString(", ")))
        if (d.str("status") == "multiple_heads") Text(tr("devTools.database.multipleHeads"), color = MaterialTheme.colorScheme.error)
    }
}

@Composable
private fun CeleryCard(state: DashboardUiState, onRetry: () -> Unit) = Section(tr("devTools.celery.heading")) {
    ReadState(state.celery, onRetry) { c ->
        StatusPill(c.str("status") ?: "up")
        c.str("result")?.let { Text(tr("devTools.celery.ping", "result" to it), color = Color(0xFF2E9D5B)) }
        state.celeryTasks?.let { (active, queued) ->
            Text(tr("devTools.celery.active", "count" to active))
            Text(tr("devTools.celery.queued", "count" to queued))
        }
    }
}

@Composable
private fun RedisCard(state: DashboardUiState, onRetry: () -> Unit) = Section(tr("devTools.redis.heading")) {
    ReadState(state.redis, onRetry) { r ->
        StatusPill(r.str("status") ?: "up")
        Text(tr("devTools.redis.connected"), color = Color(0xFF2E9D5B))
    }
}

/** An ISO time from the progress files, or null when it does not parse (the page's "Invalid Date"). */
private fun parseTime(raw: String): java.time.Instant? =
    runCatching { OffsetDateTime.parse(raw).toInstant() }.getOrNull()
        ?: runCatching { LocalDateTime.parse(raw.removeSuffix("Z")).atZone(ZoneId.systemDefault()).toInstant() }.getOrNull()

@Composable
private fun JobsCard(
    state: DashboardUiState, expanded: Boolean, onExpand: () -> Unit,
    onCleanup: () -> Unit, onIndex: () -> Unit, onRefresh: () -> Unit,
) {
    val jobs = state.jobs.activeJobs
    val incomplete = jobs.count { !it.isComplete }
    val complete = jobs.count { it.isComplete }
    val stuck = state.jobs.stuckJobs.size
    Section(tr("devTools.jobs.heading")) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            CountChip(tr("devTools.jobs.activeCount", "count" to incomplete), if (incomplete > 5) MaterialTheme.colorScheme.tertiary else Color(0xFF2E9D5B))
            CountChip(tr("devTools.jobs.completedCount", "count" to complete), MaterialTheme.colorScheme.primary)
            if (stuck > 0) CountChip(tr("devTools.jobs.stuckCount", "count" to stuck), MaterialTheme.colorScheme.error)
            if (!state.jobs.systemHealthy) CountChip(tr("devTools.jobs.systemUnhealthy"), MaterialTheme.colorScheme.error)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            OutlinedButton(onClick = onCleanup, enabled = !state.cleaning, modifier = Modifier.testTag("cleanStuck")) {
                if (state.cleaning) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp); Spacer(Modifier.size(6.dp)) }
                Text(
                    when {
                        state.cleaning -> tr("devTools.jobs.cleaning")
                        stuck > 0 -> tr("devTools.jobs.cleanStuckCount", "count" to stuck)
                        else -> tr("devTools.jobs.cleanStuck")
                    },
                    color = if (stuck > 0) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.primary,
                )
            }
            OutlinedButton(onClick = onIndex, enabled = !state.indexing, modifier = Modifier.testTag("indexEntities")) {
                if (state.indexing) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp); Spacer(Modifier.size(6.dp)) }
                Text(if (state.indexing) tr("devTools.jobs.indexing") else tr("devTools.jobs.indexEntities"))
            }
            TextButton(onClick = onRefresh) { Text(tr("devTools.actions.refresh")) }
        }
        if (stuck > 0) Text(tr("devTools.jobs.stuckWarning", "count" to stuck), color = MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodySmall)
        if (!state.jobs.systemHealthy) Text(tr("devTools.jobs.systemIssues"), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
        HorizontalDivider()
        Row(Modifier.fillMaxWidth().clickable(onClick = onExpand).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(tr("devTools.jobs.details", "count" to jobs.size), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
            Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
        }
        if (expanded) {
            if (jobs.isEmpty()) Text(tr("devTools.jobs.noActive"), color = MaterialTheme.colorScheme.onSurfaceVariant)
            jobs.take(10).forEachIndexed { i, job -> JobRow(job, i) }
            if (jobs.size > 10) Text(tr("devTools.jobs.moreJobs", "count" to jobs.size - 10), color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun CountChip(text: String, color: Color) {
    Surface(shape = RoundedCornerShape(50), color = color.copy(alpha = 0.14f)) {
        Text(text, Modifier.padding(horizontal = 10.dp, vertical = 4.dp), color = color, style = MaterialTheme.typography.labelMedium)
    }
}

/** One row of the page's job table, as a two-line list item. */
@Composable
private fun JobRow(job: ProgressJobDto, index: Int) {
    val raw = job.lastUpdate
    val at = raw?.let(::parseTime)
    val hours = at?.let { (System.currentTimeMillis() - it.toEpochMilli()) / 3_600_000.0 } ?: 999.0
    val stale = hours > 1 && !job.isComplete
    Column(
        Modifier.fillMaxWidth()
            .background(if (stale) MaterialTheme.colorScheme.tertiaryContainer.copy(alpha = 0.5f) else Color.Transparent, RoundedCornerShape(8.dp))
            .padding(8.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(job.name ?: "job_${index + 1}", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (stale) Icon(Icons.Default.Warning, tr("devTools.jobs.staleTooltip"), Modifier.size(16.dp), tint = MaterialTheme.colorScheme.tertiary)
            Text("${job.percent.roundToInt()}%", style = MaterialTheme.typography.labelMedium)
        }
        Text(
            listOf(
                job.kind ?: tr("devTools.jobs.unknownType"),
                if (job.isComplete) tr("devTools.jobs.complete") else job.status ?: tr("devTools.jobs.processing"),
                when {
                    at != null -> DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date.from(at)) +
                        if (hours > 1) " " + tr("devTools.jobs.hoursAgo", "hours" to hours.roundToInt()) else ""
                    raw != null -> tr("devTools.jobs.invalidDate")
                    else -> tr("devTools.jobs.noTimestamp")
                },
            ).joinToString(" · "),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(job.text ?: tr("devTools.jobs.noMessage"), style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun PerformanceCard(state: DashboardUiState) = Section(tr("devTools.performance.heading")) {
    val na = tr("devTools.performance.notAvailable")
    Text(tr("devTools.performance.backendUptime", "seconds" to (state.backend.data?.num("uptime_seconds")?.roundToInt() ?: na)))
    Text(tr("devTools.performance.celeryTasks", "tasks" to (state.celeryTasks?.first ?: na)))
    Text(tr("devTools.performance.activeJobs", "count" to state.jobs.activeJobs.count { !it.isComplete }))
    Text(tr("devTools.performance.failedTasks", "count" to state.failedTasks.size))
}

@Composable
private fun FamilyCard(state: DashboardUiState, expanded: Boolean, onExpand: () -> Unit, onRefresh: () -> Unit, onAddKey: () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth().clickable(onClick = onExpand), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("devTools.family.heading"), Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleMedium)
                if (expanded) IconButton(onClick = onRefresh) { Icon(Icons.Default.Refresh, tr("devTools.actions.refresh")) }
                Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
            }
            if (!expanded) return@Column
            val gold = Color(0xFFD4A537)
            Surface(shape = RoundedCornerShape(10.dp), color = gold.copy(alpha = 0.10f)) {
                Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("Uncle Claude", color = gold, style = MaterialTheme.typography.titleSmall)
                    val a = state.advisor
                    Text(
                        "${a?.model ?: tr("devTools.family.notConfigured")} | ${if (a?.available == true) tr("devTools.family.online") else tr("devTools.family.offline")}",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    a?.budgetUsedPercent?.let { LinearProgressIndicator(progress = { (it / 100.0).toFloat().coerceIn(0f, 1f) }, Modifier.fillMaxWidth(), color = gold) }
                }
            }
            val e = state.familyError
            when {
                state.familyLoading -> CircularProgressIndicator(Modifier.size(22.dp))
                e is GxError.Refused -> RefusalNotice(e, onAddKey)
                state.family.isNullOrEmpty() -> Text(
                    tr("devTools.family.noNodes") + ((e as? GxError.Server)?.serverMessage?.let { " ($it)" } ?: ""),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                else -> state.family.forEach { n ->
                    Surface(shape = RoundedCornerShape(10.dp), color = MaterialTheme.colorScheme.surfaceContainerHigh) {
                        Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(n.name, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                                Text(n.status ?: tr("devTools.family.unknownStatus"), style = MaterialTheme.typography.labelMedium,
                                    color = if (n.status == "active") Color(0xFF2E9D5B) else MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            val tags = listOfNotNull(n.model) + n.specialties
                            if (tags.isNotEmpty()) Text(tags.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (n.vramTotal > 0) {
                                Text(tr("devTools.family.vram", "free" to n.vramFree, "total" to n.vramTotal), style = MaterialTheme.typography.bodySmall)
                                LinearProgressIndicator(progress = { (n.vramTotal - n.vramFree).toFloat() / n.vramTotal }, Modifier.fillMaxWidth())
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun LinkRow(label: String, onClick: () -> Unit, web: Boolean = false) {
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(onClick = onClick), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        if (web) {
            Icon(Icons.Outlined.Language, stringResource(R.string.tab_opens_web), Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.size(6.dp))
        }
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null)
    }
}

@Composable
private fun LogBox(text: String, modifier: Modifier = Modifier) {
    Box(
        modifier.fillMaxWidth().background(Color(0xFF111111), RoundedCornerShape(8.dp)).padding(10.dp).horizontalScroll(rememberScrollState()),
    ) {
        Text(text, color = Color(0xFF33FF66), fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 14.sp, softWrap = false)
    }
}

/** The log or the self-test result over the whole screen, selectable, scrolled both ways. */
@Composable
private fun FullScreenText(title: String, text: String, onRefresh: (() -> Unit)?, onClose: () -> Unit, scrollToEnd: Boolean = false) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize(), color = Color(0xFF111111)) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onClose) { Icon(Icons.Default.Close, tr("common.close"), tint = Color.White) }
                    Text(title, Modifier.weight(1f), color = Color.White, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (onRefresh != null) IconButton(onClick = onRefresh) { Icon(Icons.Default.Refresh, tr("devTools.actions.refresh"), tint = Color.White) }
                }
                val vertical = rememberScrollState()
                if (scrollToEnd) androidx.compose.runtime.LaunchedEffect(text, vertical.maxValue) { vertical.scrollTo(vertical.maxValue) }
                SelectionContainer(Modifier.weight(1f).fillMaxWidth().verticalScroll(vertical).horizontalScroll(rememberScrollState()).padding(12.dp)) {
                    Text(text, color = Color(0xFF33FF66), fontFamily = FontFamily.Monospace, fontSize = 11.sp, lineHeight = 14.sp, softWrap = false)
                }
            }
        }
    }
}
