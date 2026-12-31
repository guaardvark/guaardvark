package com.guaardvark.mobile.ui.code

import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.outlined.Language
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.PendingFixDto
import com.guaardvark.mobile.net.SiRunDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.StrongAuthResult
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.common.rememberStrongAuth
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** Where the Code screens lead: the web UI for what stays there, the key, other native screens. */
data class CodeNav(
    val openWeb: (String) -> Unit,
    val addKey: () -> Unit,
    val openSystemMap: () -> Unit = {},
    val openApprovals: () -> Unit = {},
    val openSelfImprovement: () -> Unit = {},
    /** A new chat with [prefill] in the composer, in plan mode when asked. */
    val openChat: (prefill: String, plan: Boolean) -> Unit = { _, _ -> },
)

@Composable
fun SelfImprovementScreen(nav: CodeNav, vm: SelfImprovementViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pull.refreshing.collectAsStateWithLifecycle()
    LiveWhileShown(vm::setActive)
    var openRun by rememberSaveable { mutableStateOf<Long?>(null) }
    val status = state.status

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("selfImprovement"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            item {
                Text(tr("selfImprovement.page.intro"), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    AssistChip(onClick = nav.openSystemMap, label = { Text(tr("selfImprovement.page.systemMap")) })
                    AssistChip(
                        onClick = { nav.openWeb("/settings") },
                        label = { Text(tr("selfImprovement.page.uncleClaudeSettings")) },
                        trailingIcon = { Icon(Icons.Outlined.Language, stringResource(R.string.tab_opens_web), Modifier.size(14.dp)) },
                    )
                }
            }
            state.notice?.let { n -> item { NoticeCard(n, vm::clearNotice) } }
            state.refusal?.let { r -> item { RefusalNotice(r, nav.addKey) } }
            state.statusError?.takeIf { status == null }?.let { e ->
                item { if (e is com.guaardvark.mobile.net.GxError.Refused) RefusalNotice(e, nav.addKey) else NoticeCard(CodeNotice(text = errorText(e), level = CodeNotice.Level.ERROR)) { vm.refresh() } }
            }

            item { ControlsCard(state, vm) }

            item {
                CodeSection(tr("selfImprovement.controls.pendingFixes"), help = tr("selfImprovement.controls.pendingFixesHelp")) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        val w = state.waiting
                        Pill(if (w == null) "…" else tr("selfImprovement.controls.waiting", "count" to w), if ((w ?: 0) > 0) Tone.WARNING else Tone.NEUTRAL)
                        Spacer(Modifier.weight(1f))
                        FilledTonalButton(onClick = vm::openFixes, modifier = Modifier.testTag("reviewFixes")) { Text(tr("selfImprovement.controls.reviewFixes")) }
                    }
                }
            }

            item {
                CodeSection(tr("selfImprovement.selfEdits.title")) {
                    val edits = state.edits
                    when {
                        state.editsError != null && edits == null -> Text(errorText(state.editsError!!), color = MaterialTheme.colorScheme.error)
                        edits == null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                        edits.isEmpty() -> EmptyLine(tr("selfImprovement.selfEdits.none"))
                        else -> edits.forEach { v -> SelfEditRow(v) { vm.revertEdit(v.edit.id) } }
                    }
                }
            }

            if (state.held > 0) {
                item {
                    CodeSection(tr("approvals.tabs.codeCount", "count" to state.held)) {
                        LinkLine(tr("navigation.items.approvals"), nav.openApprovals)
                    }
                }
            }

            item {
                CodeSection(tr("selfImprovement.page.recentRuns"), trailing = {
                    IconButton(onClick = { vm.reloadRuns() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                }) {
                    val strip = rememberLazyListState()
                    LazyRow(Modifier.edgeFade(strip), state = strip, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        items(listOf("all", "scheduled", "reactive", "directed", "success", "failed")) { f ->
                            FilterChip(state.runsFilter == f, { vm.setRunsFilter(f) }, label = { Text(tr("selfImprovement.runs.filter.$f")) })
                        }
                    }
                    val runs = state.shownRuns
                    when {
                        runs == null || (state.runsLoading && runs.isEmpty()) -> CircularProgressIndicator(Modifier.size(24.dp))
                        runs.isEmpty() -> EmptyLine(tr("selfImprovement.runs.empty"))
                        else -> runs.forEach { r -> RunRow(r, openRun == r.id) { openRun = if (openRun == r.id) null else r.id } }
                    }
                }
            }

            item {
                if (state.codeKeeps.isNotEmpty()) CodeKeepsCard(state.codeKeeps) { fix, approve -> vm.decideCodeKeep(fix, approve) }
                else EmptyLine(tr("selfImprovement.page.noCodeKeeps"))
            }
        }
    }

    if (state.scan.open) ScanSheet(state.scan, onClose = vm::closeScan, onCancel = { vm.cancelScan() })
    if (state.fixes.open) FixesPanel(state.fixes, vm)
}

@Composable
private fun ControlsCard(state: SelfImprovementUiState, vm: SelfImprovementViewModel) {
    val s = state.status
    CodeSection(tr("selfImprovement.controls.title"), help = tr("selfImprovement.controls.help")) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            FilterChip(
                selected = s?.enabled == true, onClick = { vm.toggleEnabled() }, enabled = s != null,
                label = { Text(tr("selfImprovement.controls.enabledChip")) }, modifier = Modifier.testTag("siEnabled"),
            )
            FilterChip(
                selected = s?.codebaseLocked == true, onClick = { vm.toggleLock() }, enabled = s != null,
                label = { Text(if (s?.codebaseLocked == true) tr("selfImprovement.controls.lockedChip") else trOr("selfImprovement.controls.unlockedChip", tr("selfImprovement.controls.lockedChip"))) },
                modifier = Modifier.testTag("siLock"),
            )
        }
        Text(
            if (s?.codebaseLocked == true) tr("selfImprovement.controls.lockedOnTooltip") else tr("selfImprovement.controls.lockedOffTooltip"),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        val canRun = s?.enabled == true && !s.codebaseLocked
        Button(onClick = { vm.startScan() }, enabled = canRun && !state.scan.open, modifier = Modifier.testTag("runSelfCheck")) {
            Icon(Icons.Default.PlayArrow, null, Modifier.size(18.dp)); Spacer(Modifier.size(6.dp)); Text(tr("selfImprovement.controls.runSelfCheck"))
        }
        Text(
            when {
                s == null -> ""
                !s.enabled -> tr("selfImprovement.controls.turnOnFirst")
                s.codebaseLocked -> tr("selfImprovement.controls.unlockFirst")
                else -> tr("selfImprovement.controls.runTooltip")
            },
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        val last = s?.lastRun
        val hint = when {
            last != null -> tr("selfImprovement.controls.lastRun", "date" to serverTime(last.timestamp), "status" to runStatusLabel(last.status), "count" to s.successfulRuns)
            s != null -> tr("selfImprovement.controls.noRuns")
            else -> tr("selfImprovement.controls.readingStatus")
        } + if (s?.codebaseLocked == true) " " + tr("selfImprovement.controls.lockedNote") else ""
        Text(hint, style = MaterialTheme.typography.bodySmall)
        if (state.scanCancelled) Pill(tr("selfImprovement.controls.cancelled"))
        else if (state.scanInBackground) Pill(tr("selfImprovement.controls.scanInBackground"), Tone.INFO)
    }
}

@Composable
fun runStatusLabel(status: String?): String = status?.let { trOr("selfImprovement.runStatus.$it", it) } ?: "—"

@Composable
private fun RunRow(run: SiRunDto, open: Boolean, onToggle: () -> Unit) {
    Column(Modifier.fillMaxWidth().clickable(onClick = onToggle).padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Pill(runStatusLabel(run.status), when (run.status) { "success" -> Tone.SUCCESS; "failed" -> Tone.ERROR; else -> Tone.WARNING })
            Text(run.trigger?.let { trOr("selfImprovement.trigger.$it", it) } ?: "—", style = MaterialTheme.typography.bodyMedium)
            Spacer(Modifier.weight(1f))
            if (run.uncleReviewed) Pill(tr("selfImprovement.runs.reviewed"), Tone.WARNING)
            Text(if (open) tr("common.collapse") else tr("selfImprovement.runs.expand"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
        }
        Text(
            serverTime(run.timestamp) + (run.durationSeconds?.takeIf { it > 0 }?.let { " · " + tr("selfImprovement.runs.durationSeconds", "seconds" to "%.1f".format(it)) } ?: ""),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (open) {
            run.errorMessage?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            run.uncleFeedback?.let {
                Text(tr("selfImprovement.runs.uncleFeedback") + ":", style = MaterialTheme.typography.labelMedium)
                Text(it, style = MaterialTheme.typography.bodySmall)
            }
            if (run.changes.isNotEmpty()) {
                Text(tr("selfImprovement.runs.changesMade") + ":", style = MaterialTheme.typography.labelMedium)
                run.changes.take(10).forEach { Text("• $it", style = MaterialTheme.typography.bodySmall) }
            }
            // The run record as the machine keeps it, for a bug report; read as words above.
            if (run.changesMade != null || run.testResultsBefore != null) {
                var raw by remember(run.id) { mutableStateOf(false) }
                Text(
                    (if (raw) "▾ " else "▸ ") + stringResource(R.string.tool_technical_details),
                    style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.clickable { raw = !raw }.padding(vertical = 6.dp).testTag("runTechnical"),
                )
                if (raw) {
                    run.changesMade?.let { Text(tr("selfImprovement.runs.changesMade") + ":", style = MaterialTheme.typography.labelMedium); MonoBlock(pretty(it), maxHeight = 200.dp) }
                    run.testResultsBefore?.let { Text(tr("selfImprovement.runs.testResults") + ":", style = MaterialTheme.typography.labelMedium); MonoBlock(pretty(it), maxHeight = 150.dp) }
                }
            }
        }
        HorizontalDivider()
    }
}

private val PRETTY = kotlinx.serialization.json.Json { prettyPrint = true }

fun pretty(e: kotlinx.serialization.json.JsonElement?): String = when (e) {
    null -> ""
    is JsonPrimitive -> e.contentOrNull.orEmpty()
    else -> PRETTY.encodeToString(kotlinx.serialization.json.JsonElement.serializer(), e)
}

@Composable
private fun SelfEditRow(v: SelfEditView, onRevert: () -> Unit) {
    val e = v.edit
    val files = e.files.joinToString(", ") { it.path }
    val line = when (v.status) {
        "applied" -> when {
            e.restartNeeded -> tr("chat.selfEdit.appliedRestart", "files" to files)
            e.reloadNeeded -> tr("chat.selfEdit.appliedReload", "files" to files)
            else -> tr("chat.selfEdit.appliedLive", "files" to files)
        }
        "live" -> tr("chat.selfEdit.live", "files" to files)
        "failed_checks" -> tr("chat.selfEdit.undone", "files" to files, "error" to e.error.orEmpty())
        "auto_reverted" -> tr("chat.selfEdit.autoReverted", "files" to files)
        "reverted" -> tr("chat.selfEdit.reverted", "files" to files)
        else -> files
    }
    Column(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(tr("selfImprovement.selfEdits.when", "when" to serverTime(e.createdAt), "id" to e.id), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(line, style = MaterialTheme.typography.bodyMedium)
        if (e.checks.isNotEmpty()) {
            val ok = tr("chat.selfEdit.checkOk")
            Text(
                e.checks.joinToString(" · ") { c -> "${c.check}: " + if (c.ok) ok else c.detail.orEmpty() },
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        v.conflicts?.let { Text(tr("chat.selfEdit.conflicts", "files" to it.joinToString(", ")), color = MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodySmall) }
        v.message?.let { m -> Text(m.text ?: m.key?.let { tr(it) }.orEmpty(), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        if (v.status in setOf("applied", "live")) {
            OutlinedButton(onClick = onRevert, enabled = !v.busy) {
                if (v.busy) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp); Spacer(Modifier.size(6.dp)) }
                Text(if (v.conflicts != null) tr("chat.selfEdit.revertAnyway") else tr("chat.selfEdit.revert"))
            }
        }
        HorizontalDivider()
    }
}

@Composable
fun CodeKeepsCard(keeps: List<PendingFixDto>, onDecide: (PendingFixDto, Boolean) -> Unit) {
    CodeSection(tr("selfImprovement.codeKeeps.title"), help = tr("selfImprovement.codeKeeps.intro")) {
        keeps.forEach { fix ->
            Column(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(fix.fixDescription.orEmpty(), style = MaterialTheme.typography.bodyMedium)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Pill(fix.status?.let { trOr("selfImprovement.fixStatus.$it", it) } ?: "—")
                    Text(serverTime(fix.createdAt), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Spacer(Modifier.weight(1f))
                    if (fix.status == "proposed") {
                        TextButton(onClick = { onDecide(fix, true) }) { Text(tr("selfImprovement.codeKeeps.approve")) }
                        TextButton(onClick = { onDecide(fix, false) }) { Text(tr("selfImprovement.codeKeeps.reject"), color = MaterialTheme.colorScheme.tertiary) }
                    }
                }
                HorizontalDivider()
            }
        }
    }
}

@Composable
fun LinkLine(label: String, onClick: () -> Unit, web: Boolean = false) {
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp).clickable(onClick = onClick), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        if (web) {
            Icon(Icons.Outlined.Language, stringResource(R.string.tab_opens_web), Modifier.size(16.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Spacer(Modifier.size(6.dp))
        }
        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null)
    }
}

// ---- ScanProgressModal ----

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ScanSheet(scan: ScanState, onClose: () -> Unit, onCancel: () -> Unit) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val cancelling = scan.phase == "cancelling"
    ModalBottomSheet(onDismissRequest = { if (!cancelling) onClose() }, sheetState = sheet) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).padding(bottom = 24.dp).testTag("scanSheet"),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(tr("settingsSections.scanProgress.title"), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                if (cancelling) Pill(tr("settingsSections.scanProgress.cancelling"), Tone.INFO)
                if (scan.phase == "cancelled") Pill(tr("settingsSections.scanProgress.cancelled"))
                Pill(if (scan.socketLive) tr("settingsSections.scanProgress.live") else tr("settingsSections.scanProgress.polling"), if (scan.socketLive) Tone.SUCCESS else Tone.NEUTRAL, outlined = true)
            }
            val elapsed = scan.run?.durationSeconds ?: if (scan.startedAt > 0) elapsedNow(scan.startedAt, !scan.terminal) else null
            elapsed?.let {
                Text(
                    if (it < 60) tr("settingsSections.scanProgress.elapsedSeconds", "seconds" to "%.0f".format(it))
                    else tr("settingsSections.scanProgress.elapsedMinutes", "minutes" to (it / 60).toInt(), "seconds" to (it % 60).toInt()),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (scan.running) {
                val p = scan.live?.progress
                if (p != null) LinearProgressIndicator(progress = { (p * 100).coerceIn(0.0, 100.0).toFloat() / 100f }, modifier = Modifier.fillMaxWidth())
                else LinearProgressIndicator(Modifier.fillMaxWidth())
            }
            if (scan.errorKey != null || scan.error != null) {
                Text(
                    scan.errorKey?.let { k -> if (k.endsWith("Failed") && scan.error != null) scan.error else tr(k) } ?: scan.error.orEmpty(),
                    color = MaterialTheme.colorScheme.error,
                )
            }
            scan.live?.detail?.let { Text("› $it", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            val stepIdx = ScanState.PHASES.indexOf(scan.step)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                ScanState.PHASES.forEachIndexed { i, p ->
                    val reached = i <= stepIdx
                    val active = i == stepIdx && scan.running
                    Pill(tr("settingsSections.scanProgress.phases.$p"), if (active) Tone.PRIMARY else if (reached) Tone.SUCCESS else Tone.NEUTRAL, outlined = !reached)
                }
            }
            HorizontalDivider()
            FlowRow(horizontalArrangement = Arrangement.spacedBy(20.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Fact(tr("settingsSections.scanProgress.trigger"), scan.run?.trigger ?: scan.live?.trigger ?: if (scan.dispatched) tr("settingsSections.scanProgress.dispatching") else "—")
                Fact(tr("settingsSections.scanProgress.runId"), (scan.run?.id ?: scan.live?.runId)?.let { "#$it" } ?: "—")
                Fact(tr("settingsSections.scanProgress.status"), (scan.shownStatus ?: tr("settingsSections.scanProgress.pending")).uppercase())
                if (scan.live?.currentFix != null && scan.live.totalFixes != null) Fact(tr("settingsSections.scanProgress.fix"), "${scan.live.currentFix} / ${scan.live.totalFixes}")
            }
            scan.run?.baseline?.let { b ->
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(tr("settingsSections.scanProgress.testBaseline"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Text(
                        if (b.returnCode == 0) tr("settingsSections.scanProgress.allPassing") else tr("settingsSections.scanProgress.failingTests", "count" to b.totalFailures),
                        fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall,
                    )
                    b.failures.take(5).forEach { Text("• $it", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                    if (b.failures.size > 5) Text(tr("settingsSections.scanProgress.more", "count" to b.failures.size - 5), style = MaterialTheme.typography.bodySmall)
                }
            }
            val runFixes = scan.run?.let { r -> scan.fixes.filter { it.runId == r.id } }.orEmpty()
            Text(tr("settingsSections.scanProgress.fixesSoFar", "count" to runFixes.size), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (runFixes.isEmpty()) {
                Text(if (scan.running) tr("settingsSections.scanProgress.waiting") else tr("settingsSections.scanProgress.noFixes"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                runFixes.take(8).forEach { f ->
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Pill(f.severity.orEmpty().uppercase())
                        Text(f.filePath.orEmpty(), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                if (runFixes.size > 8) Text(tr("settingsSections.scanProgress.more", "count" to runFixes.size - 8), style = MaterialTheme.typography.bodySmall)
            }
            val changes = scan.run?.changes.orEmpty()
            if (changes.isNotEmpty()) {
                Text(tr("settingsSections.scanProgress.changesLogged", "count" to changes.size), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                changes.take(5).forEach { Text("• $it", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall) }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                if (scan.running && !cancelling) TextButton(onClick = onCancel, modifier = Modifier.testTag("cancelScan")) { Text(tr("settingsSections.scanProgress.cancel")) }
                TextButton(onClick = onClose, enabled = !cancelling) {
                    Text(if (cancelling) tr("settingsSections.scanProgress.cancellingEllipsis") else tr("settingsSections.scanProgress.close"))
                }
            }
        }
    }
}

@Composable
private fun Fact(label: String, value: String) {
    Column {
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}

/** Seconds since [start], ticking every half second while [ticking]. */
@Composable
private fun elapsedNow(start: Long, ticking: Boolean): Double {
    var now by remember { androidx.compose.runtime.mutableLongStateOf(System.currentTimeMillis()) }
    if (ticking) androidx.compose.runtime.LaunchedEffect(start) {
        while (true) { kotlinx.coroutines.delay(500); now = System.currentTimeMillis() }
    }
    return (now - start) / 1000.0
}

// ---- FixesModal ----

private val SEVERITY_TONE = mapOf("critical" to Tone.ERROR, "high" to Tone.ERROR, "medium" to Tone.WARNING, "low" to Tone.INFO)
private val STATUS_TONE = mapOf("triaged" to Tone.INFO, "approved" to Tone.PRIMARY, "applied" to Tone.SUCCESS, "rejected" to Tone.ERROR)
private val FRESHNESS_TONE = mapOf("file_changed" to Tone.WARNING, "out_of_date" to Tone.ERROR, "manual" to Tone.NEUTRAL)

private fun shortPath(p: String?): String {
    if (p.isNullOrEmpty()) return ""
    val parts = p.split('/')
    return if (parts.size > 2) "…/" + parts.takeLast(2).joinToString("/") else p
}

@Composable
private fun FixesPanel(f: FixesState, vm: SelfImprovementViewModel) {
    var confirmApply by remember { mutableStateOf<List<PendingFixDto>?>(null) }
    var confirmBulk by remember { mutableStateOf<String?>(null) }
    var authMessage by remember { mutableStateOf<String?>(null) }
    val strongAuth = rememberStrongAuth()
    val authTitle = stringResource(R.string.strong_auth_title)
    val unavailable = stringResource(R.string.strong_auth_unavailable)
    val failed = stringResource(R.string.strong_auth_failed)
    val selected = f.selected

    FullScreenPanel(
        title = if (selected != null) tr("settingsAccess.fixes.selectedFix", "id" to selected.id) else tr("settingsAccess.fixes.title"),
        subtitle = if (selected == null) tr("settingsAccess.fixes.total", "count" to f.fixes.size) else null,
        back = selected != null,
        onClose = { if (selected != null) vm.selectFix(null) else vm.closeFixes() },
        actions = {
            if (selected == null) IconButton(onClick = { vm.reloadFixes() }, enabled = !f.loading) { Icon(Icons.Default.Refresh, tr("settingsAccess.fixes.refresh")) }
        },
    ) {
        f.progress?.let { (label, done, total) ->
            Column(Modifier.padding(horizontal = 16.dp, vertical = 4.dp)) {
                Text(tr("settingsAccess.fixes.progress", "label" to tr(label.key!!, *label.args.toList().toTypedArray()), "done" to done + 1, "total" to total), style = MaterialTheme.typography.bodySmall)
                if (total > 1) LinearProgressIndicator(progress = { done.toFloat() / total }, modifier = Modifier.fillMaxWidth()) else LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        }
        if (f.progress == null) f.lastResult?.let { Box(Modifier.padding(horizontal = 12.dp, vertical = 4.dp)) { NoticeCard(it, vm::clearFixResult) } }
        authMessage?.let { Box(Modifier.padding(horizontal = 12.dp, vertical = 4.dp)) { NoticeCard(CodeNotice(text = it, level = CodeNotice.Level.WARNING)) { authMessage = null } } }

        if (selected != null) {
            FixDetail(selected, Modifier.weight(1f))
            HorizontalDivider()
            FlowRow(Modifier.fillMaxWidth().padding(12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                val fresh = selected.freshnessState
                when (selected.status) {
                    "proposed", "triaged" -> {
                        TextButton(onClick = { vm.runFixAction("reject", listOf(selected)) }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.reject"), color = MaterialTheme.colorScheme.error) }
                        Button(onClick = { vm.runFixAction("approve", listOf(selected)) }, enabled = !f.busy, modifier = Modifier.testTag("approveFix")) { Text(tr("settingsAccess.fixes.approve")) }
                    }
                    "approved" -> {
                        TextButton(onClick = { vm.runFixAction("reject", listOf(selected)) }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.reject"), color = MaterialTheme.colorScheme.error) }
                        val cannot = fresh == "out_of_date" || fresh == "manual"
                        Button(onClick = { confirmApply = listOf(selected) }, enabled = !f.busy && !cannot, modifier = Modifier.testTag("applyFix")) {
                            Text(if (cannot) tr("settingsAccess.fixes.cannotApply") else tr("settingsAccess.fixes.applyToFilesystem"))
                        }
                    }
                }
            }
        } else {
            val strip = rememberLazyListState()
            LazyRow(Modifier.padding(horizontal = 12.dp, vertical = 6.dp).edgeFade(strip), state = strip, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items(listOf("all", "proposed", "triaged", "approved", "applied", "rejected")) { s ->
                    val count = if (s == "all") f.fixes.size else f.fixes.count { it.status == s }
                    if (s != "triaged" || count > 0 || f.filter == s) {
                        FilterChip(f.filter == s, { vm.setFixFilter(s) }, label = { Text(tr("settingsAccess.fixes.filterChip", "status" to tr("settingsAccess.fixes.filters.$s"), "count" to count)) })
                    }
                }
            }
            val shown = if (f.filter == "all") f.fixes else f.fixes.filter { it.status == f.filter }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when {
                    f.loading && f.fixes.isEmpty() -> CircularProgressIndicator(Modifier.align(Alignment.Center))
                    f.error != null -> Text(f.error, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error)
                    shown.isEmpty() -> Text(
                        if (f.fixes.isEmpty()) tr("settingsAccess.fixes.noFixesYet") else tr("settingsAccess.fixes.noneWithStatus.${f.filter}"),
                        Modifier.align(Alignment.Center).padding(24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    else -> LazyColumn(Modifier.fillMaxSize()) {
                        items(shown, key = { it.id }) { fix -> FixRow(fix) { vm.selectFix(fix.id) } }
                    }
                }
            }
            HorizontalDivider()
            // The bulk actions, as the dialog's footer offers them.
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (f.rejectAllCount > 0) TextButton(onClick = { confirmBulk = "rejectAll" }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.rejectAll", "count" to f.rejectAllCount), color = MaterialTheme.colorScheme.error) }
                if (f.outOfDateCount in 1 until f.rejectAllCount) TextButton(onClick = { confirmBulk = "rejectOutOfDate" }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.rejectOutOfDate", "count" to f.outOfDateCount), color = MaterialTheme.colorScheme.error) }
                if (f.proposed.size > 1) TextButton(onClick = { vm.runFixAction("approve", f.proposed) }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.approveAll", "count" to f.proposed.size)) }
                if (f.approved.size > 1) TextButton(onClick = { confirmApply = f.applicable }, enabled = !f.busy && f.applicable.isNotEmpty()) { Text(tr("settingsAccess.fixes.applyAllCount", "count" to f.applicable.size)) }
                if (f.finishedCount > 0) TextButton(onClick = { confirmBulk = "clear" }, enabled = !f.busy) { Text(tr("settingsAccess.fixes.clearAll", "count" to f.finishedCount)) }
            }
            val held = f.approved.size - f.applicable.size
            if (f.approved.size > 1 && held > 0) {
                Text(
                    tr(if (f.applicable.isNotEmpty()) "settingsAccess.fixes.applySkips" else "settingsAccess.fixes.applyNoneFit", "count" to held),
                    Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }

    confirmApply?.let { targets ->
        val changed = targets.size == 1 && targets.first().freshnessState == "file_changed"
        val held = f.approved.size - f.applicable.size
        ConfirmActionDialog(
            title = when {
                changed -> tr("settingsAccess.fixes.applyChangedTitle")
                targets.size > 1 -> tr("settingsAccess.fixes.applyManyTitle", "count" to targets.size)
                else -> tr("settingsAccess.fixes.applyOneTitle")
            },
            description = tr("settingsAccess.fixes.applyDescription"),
            extra = when {
                changed -> tr("settingsAccess.fixes.applyChangedWarning")
                targets.size > 1 && held > 0 -> tr("settingsAccess.fixes.applySkips", "count" to held)
                else -> null
            },
            facts = targets.take(8).map { "#${it.id}" to it.filePath.orEmpty() },
            keeps = tr("settingsAccess.fixes.applyKeeps"),
            reversible = true,
            confirmLabel = if (targets.size > 1) tr("settingsAccess.fixes.applyAll") else tr("settingsAccess.fixes.apply"),
            onDismiss = { confirmApply = null },
            onConfirm = {
                confirmApply = null
                // Applying writes the machine's own code: the phone's owner confirms it is them first, as for a held code change.
                strongAuth.request(authTitle, targets.joinToString(", ") { "#${it.id}" }) { r ->
                    when (r) {
                        StrongAuthResult.PASSED -> vm.runFixAction("apply", targets)
                        StrongAuthResult.FAILED -> authMessage = failed
                        StrongAuthResult.UNAVAILABLE -> authMessage = unavailable
                    }
                }
            },
        )
    }

    confirmBulk?.let { kind ->
        when (kind) {
            "clear" -> ConfirmActionDialog(
                title = tr("settingsAccess.fixes.clearTitle", "count" to f.finishedCount),
                description = tr("settingsAccess.fixes.clearDescription"),
                extra = (f.finishedCount - f.finished.size).takeIf { it > 0 }?.let { tr("settingsAccess.fixes.bulkNotShown", "count" to it) },
                keeps = tr("settingsAccess.fixes.clearKeeps"),
                confirmLabel = tr("settingsAccess.fixes.clearConfirm"),
                onDismiss = { confirmBulk = null },
                onConfirm = { confirmBulk = null; vm.runBulk("clear") },
            )
            else -> {
                val ood = kind == "rejectOutOfDate"
                val list = if (ood) f.outOfDate else f.waiting
                val total = if (ood) f.outOfDateCount else f.rejectAllCount
                ConfirmActionDialog(
                    title = if (ood) tr("settingsAccess.fixes.rejectOutOfDateTitle", "count" to total) else tr("settingsAccess.fixes.rejectAllTitle", "count" to total),
                    description = if (ood) tr("settingsAccess.fixes.rejectOutOfDateDescription") else tr("settingsAccess.fixes.rejectAllDescription"),
                    extra = (total - list.size).takeIf { it > 0 }?.let { tr("settingsAccess.fixes.bulkNotShown", "count" to it) },
                    facts = list.take(8).map { "#${it.id}" to it.filePath.orEmpty() },
                    keeps = tr("settingsAccess.fixes.rejectAllKeeps"),
                    confirmLabel = tr("settingsAccess.fixes.rejectAllConfirm"), red = true,
                    onDismiss = { confirmBulk = null },
                    onConfirm = { confirmBulk = null; vm.runBulk(kind) },
                )
            }
        }
    }
}

@Composable
private fun FixRow(fix: PendingFixDto, onClick: () -> Unit) {
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Pill(severityName(fix.severity).uppercase(), SEVERITY_TONE[fix.severity] ?: Tone.NEUTRAL)
            Text(shortPath(fix.filePath), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Pill(statusName(fix.status), STATUS_TONE[fix.status] ?: Tone.NEUTRAL)
            FRESHNESS_TONE[fix.freshnessState]?.let { Pill(tr("settingsAccess.fixes.freshness.${fix.freshnessState}"), it, outlined = true) }
            Text(relativeAge(fix.createdAt), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
    HorizontalDivider()
}

@Composable
private fun severityName(s: String?) = s?.let { trOr("settingsAccess.fixes.severityNames.$it", it) }.orEmpty()

@Composable
private fun statusName(s: String?) = s?.let { trOr("settingsAccess.fixes.filters.$it", it) }.orEmpty()

@Composable
private fun FixDetail(fix: PendingFixDto, modifier: Modifier) {
    Column(modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Column {
            Text(tr("settingsAccess.fixes.file"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(fix.filePath.orEmpty(), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodyMedium)
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Pill(tr("settingsAccess.fixes.severity", "severity" to severityName(fix.severity)), SEVERITY_TONE[fix.severity] ?: Tone.NEUTRAL)
            Pill(tr("settingsAccess.fixes.status", "status" to statusName(fix.status)), STATUS_TONE[fix.status] ?: Tone.NEUTRAL)
            fix.runId?.let { Pill(tr("settingsAccess.fixes.run", "id" to it), outlined = true) }
            fix.inboundVerdict?.let { v -> Pill(tr("settingsAccess.fixes.inboundVerdict", "verdict" to v), when (v) { "block" -> Tone.ERROR; "hold" -> Tone.WARNING; else -> Tone.SUCCESS }, outlined = true) }
        }
        val fresh = fix.freshnessState
        if (fresh in FRESHNESS_TONE) {
            val f = fix.freshness
            val detail = f?.reason?.let { trOr("settingsAccess.fixes.freshnessDetail.$it", f.detail.orEmpty()) } ?: f?.detail.orEmpty()
            val modified = f?.fileModifiedAt?.let { " " + tr("settingsAccess.fixes.fileModified", "when" to relativeAge(it), "written" to relativeAge(fix.createdAt)) }.orEmpty()
            Text(detail + modified, color = if (fresh == "out_of_date") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.tertiary, style = MaterialTheme.typography.bodySmall)
        }
        val findings = (fix.inbound?.get("findings") as? JsonArray).orEmpty()
        if (findings.isNotEmpty()) {
            Text(
                tr("settingsAccess.fixes.inboundFound") + if (fix.inboundVerdict == "block") " " + tr("settingsAccess.fixes.inboundBlocked") else "",
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            findings.forEach { e ->
                val o = e as? JsonObject ?: return@forEach
                fun s(k: String) = (o[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
                Text("${s("severity")} ${s("rule")} — ${s("why")}", style = MaterialTheme.typography.bodySmall)
                if (s("excerpt").isNotEmpty()) Text("${s("path")}:${s("line")}  ${s("excerpt")}", fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        Column {
            Text(tr("settingsAccess.fixes.whatBroke"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Text(fix.fixDescription ?: tr("settingsAccess.fixes.noDescription"), style = MaterialTheme.typography.bodyMedium)
        }
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(tr("settingsAccess.fixes.proposedDiff"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            DiffBlock(fix.proposedDiff ?: tr("settingsAccess.fixes.diffUnavailable"))
        }
        fix.reviewedBy?.let { by ->
            Column {
                Text(
                    tr("settingsAccess.fixes.reviewedBy", "name" to by) + (fix.reviewedAt?.let { " • " + relativeAge(it) } ?: ""),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                fix.reviewNotes?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            }
        }
        fix.appliedAt?.let { Text(tr("settingsAccess.fixes.applied", "when" to relativeAge(it)), color = MaterialTheme.colorScheme.primary) }
    }
}
