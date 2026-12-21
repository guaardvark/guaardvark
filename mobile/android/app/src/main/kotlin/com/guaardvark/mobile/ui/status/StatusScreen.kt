package com.guaardvark.mobile.ui.status

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.StrongAuthResult
import com.guaardvark.mobile.ui.common.rememberStrongAuth
import java.util.Locale

data class StatusActions(
    val openKill: (Boolean) -> Unit = {},
    val systemStatus: () -> Unit = {},
    val cleanup: () -> Unit = {},
    /** Called after the confirmation; the screen puts the strong-auth gate in front of it. */
    val killAll: () -> Unit = {},
    val addKey: () -> Unit = {},
    val refresh: () -> Unit = {},
)

@Composable
fun StatusScreen(onAddKey: (String) -> Unit, vm: StatusViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // Metrics are polled only while the screen is resumed.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
    val strongAuth = rememberStrongAuth()
    var authMessage by remember { mutableStateOf<String?>(null) }
    val title = stringResource(R.string.strong_auth_title)
    val unavailable = stringResource(R.string.strong_auth_unavailable)
    val failed = stringResource(R.string.strong_auth_failed)
    val statusFailed = tr("backups.killSwitch.statusFailed", "error" to "{e}")
    val confirmTitle = tr("backups.killSwitch.confirmTitle")
    StatusContent(state, StatusActions(
        openKill = vm::openKill,
        systemStatus = { vm.systemStatus { e -> statusFailed.replace("{e}", e) } },
        cleanup = { vm.cleanup() },
        killAll = {
            strongAuth.request(title, confirmTitle) { r ->
                when (r) {
                    StrongAuthResult.PASSED -> vm.killAll()
                    StrongAuthResult.FAILED -> authMessage = failed
                    StrongAuthResult.UNAVAILABLE -> authMessage = unavailable
                }
            }
        },
        addKey = { state.machine?.let { onAddKey(it.id) } },
        refresh = { vm.pull() },
    ), refreshing)
    authMessage?.let { m ->
        AlertDialog(onDismissRequest = { authMessage = null }, text = { Text(m) },
            confirmButton = { TextButton(onClick = { authMessage = null }) { Text(stringResource(android.R.string.ok)) } })
    }
}

/** SystemMetricsModal's telemetry, the GPU registry, service health and the kill switch; stateless. */
@Composable
fun StatusContent(state: StatusUiState, actions: StatusActions, refreshing: Boolean = false) {
    com.guaardvark.mobile.ui.common.RefreshBox(refreshing, actions.refresh, Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        val m = state.metrics
        if (m == null) {
            if (state.metricsError == null) LinearProgressIndicator(Modifier.fillMaxWidth().testTag("metricsLoading"))
            state.metricsError?.let { Text(tr("dialogs.systemMetrics.fetchFailedWithError", "error" to (it.message ?: "")), color = MaterialTheme.colorScheme.error) }
        } else {
            if (m.gpuToolsAvailable == false) {
                Text(tr("dialogs.systemMetrics.noGpuTool"), style = MaterialTheme.typography.labelMedium, modifier = Modifier.testTag("noGpuTool"))
            } else {
                Telemetry(tr("dialogs.systemMetrics.gpuTelemetry"), m.gpuMemUsedGb, m.gpuMemTotalGb, m.gpuMem, m.gpuPercent, m.gpuTemp, state.gpuHistory, "GPU")
            }
            Telemetry(tr("dialogs.systemMetrics.cpuTelemetry"), m.cpuMemUsedGb, m.cpuMemTotalGb, m.cpuMem, m.cpuPercent, m.cpuTemp, state.cpuHistory, "CPU")
        }
        state.gpu?.let { g ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(g.vram?.gpuName ?: "GPU", style = MaterialTheme.typography.titleSmall)
                    // The telemetry card above already gives memory in use; a second reading taken at another moment only disagrees with it.
                    if (m?.gpuMemUsedGb == null || m.gpuToolsAvailable == false) {
                        g.vram?.takeIf { it.queried }?.let { v ->
                            Text(stringResource(R.string.gpu_in_use, (v.usedMb ?: 0.0) / 1024, (v.totalMb ?: 0.0) / 1024), style = MaterialTheme.typography.bodySmall)
                        } ?: Text(stringResource(R.string.gpu_unknown), style = MaterialTheme.typography.bodySmall)
                    }
                    g.qualityTier?.let { Text(stringResource(R.string.gpu_tier, it), style = MaterialTheme.typography.bodySmall) }
                    Text(stringResource(R.string.gpu_models_loaded, g.models.size), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
        if (state.health.isNotEmpty()) {
            Card(Modifier.fillMaxWidth().testTag("health")) {
                Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(stringResource(R.string.health_title), style = MaterialTheme.typography.titleSmall)
                    state.health.forEach { h ->
                        val ok = com.guaardvark.mobile.net.serviceAnswers(h.status)
                        Text("${if (ok) "●" else "○"} ${h.service}: ${h.status}" + (h.detail?.let { " · $it" } ?: ""),
                            color = if (ok) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
        Button(onClick = { actions.openKill(true) }, colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
            modifier = Modifier.testTag("openKill")) { Text(tr("backups.killSwitch.title")) }
    }
    }
    if (state.killOpen) KillSwitchDialog(state, actions)
}

@Composable
private fun Telemetry(title: String, usedGb: Double?, totalGb: Double?, mem: Double?, utl: Double?, temp: Double?, history: List<MetricPoint>, device: String) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = MaterialTheme.typography.labelLarge, modifier = Modifier.weight(1f))
                // One decimal for both, as Settings writes it: a 15.9 GB card cut to "15GB" reads as a different card.
                if (usedGb != null) Text(totalGb?.let { "%.1f / %.1f GB".format(usedGb, it) } ?: "%.1f GB".format(usedGb), style = MaterialTheme.typography.labelSmall)
            }
            Bar(tr("dialogs.systemMetrics.memory"), mem, false)
            Bar(tr("dialogs.systemMetrics.utilization"), utl, false)
            Bar(tr("dialogs.systemMetrics.temperature"), temp, true)
            if (history.size >= 2) {
                Text(tr("dialogs.systemMetrics.history", "device" to device), style = MaterialTheme.typography.labelSmall)
                val utlColor = MaterialTheme.colorScheme.primary
                val memColor = MaterialTheme.colorScheme.tertiary
                Canvas(Modifier.fillMaxWidth().height(44.dp)) {
                    fun line(values: List<Double?>, color: Color) {
                        val stepX = size.width / (HISTORY_POINTS - 1)
                        values.zipWithNext().forEachIndexed { i, (a, b) ->
                            val y1 = size.height - ((a ?: 0.0).coerceIn(0.0, 100.0) / 100.0 * size.height).toFloat()
                            val y2 = size.height - ((b ?: 0.0).coerceIn(0.0, 100.0) / 100.0 * size.height).toFloat()
                            drawLine(color, Offset(i * stepX, y1), Offset((i + 1) * stepX, y2), strokeWidth = 3f)
                        }
                    }
                    line(history.map { it.utl }, utlColor)
                    line(history.map { it.mem }, memColor)
                }
            }
        }
    }
}

/** SystemMetricsBar's bar colours: <=50 green, <=80 amber, above red; temperatures against 90 °C. */
@Composable
private fun Bar(label: String, value: Double?, isTemp: Boolean) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.labelSmall, modifier = Modifier.width(40.dp))
        val norm = value?.let { if (isTemp) it / 90 * 100 else it }
        val color = when {
            norm == null -> Color(0xFF6B7280)
            norm <= 50 -> Color(0xFF10B981)
            norm <= 80 -> Color(0xFFF59E0B)
            else -> Color(0xFFEF4444)
        }
        LinearProgressIndicator({ ((norm ?: 0.0) / 100).toFloat().coerceIn(0f, 1f) }, Modifier.weight(1f), color = color)
        Text(value?.let { "${it.toInt()}${if (isTemp) "°C" else "%"}" } ?: tr("dialogs.systemMetrics.notAvailable"),
            style = MaterialTheme.typography.labelSmall, modifier = Modifier.width(48.dp).padding(start = 6.dp))
    }
}

/** KillSwitchModal: status, cleanup, and kill all behind ConfirmActionDialog's wording. */
@Composable
private fun KillSwitchDialog(state: StatusUiState, actions: StatusActions) {
    var confirming by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = { if (!state.killBusy) actions.openKill(false) },
        title = { Text(tr("backups.killSwitch.title")) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()).testTag("killSwitch"), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(tr("backups.killSwitch.systemStatus"), style = MaterialTheme.typography.titleSmall)
                val s = state.systemStatus
                if (s == null) Text(tr("backups.killSwitch.statusHint"), style = MaterialTheme.typography.bodySmall)
                else {
                    Text(tr("backups.killSwitch.cpuUsage", "percent" to "%.1f".format(s.cpuPercent)) + " — " +
                        if (s.cpuPercent > 80) tr("backups.killSwitch.highCpu") else tr("backups.killSwitch.normal"))
                    Text(tr("backups.killSwitch.memoryUsage", "percent" to "%.1f".format(s.memoryPercent)) + " — " +
                        tr("backups.killSwitch.memoryAvailable", "gb" to "%.1f".format(s.memoryAvailableGb)))
                    Text(tr("backups.killSwitch.diskUsage", "percent" to "%.1f".format(s.diskPercent)) + " — " +
                        tr("backups.killSwitch.diskFree", "gb" to "%.1f".format(s.diskFreeGb)))
                    Text(tr("backups.killSwitch.activeProcesses", "count" to s.activeProcesses) + " — " +
                        if (s.systemOverloaded) tr("backups.killSwitch.overloaded") else tr("backups.killSwitch.stable"))
                    if (s.systemOverloaded) Text(tr("backups.killSwitch.overloadedAlert"), color = MaterialTheme.colorScheme.error)
                }
                state.killResult?.let { r ->
                    Text(tr("backups.killSwitch.killResults"), style = MaterialTheme.typography.titleSmall)
                    // KillSwitchModal's line: a machine that stops chat replies and unloads models says how many of each.
                    val failures = if (r.totalFailed > 0) tr("backups.killSwitch.killedWithFailures", "count" to r.totalKilled, "failed" to r.totalFailed) else null
                    Text(
                        r.stoppedChats?.let { chats ->
                            tr("backups.killSwitch.modelWorkStopped", "chats" to chats, "models" to r.unloadedModels.size) +
                                (if (r.unloadedModels.isNotEmpty()) " (" + r.unloadedModels.joinToString(", ") + ")" else "") +
                                r.modelWorkErrors.joinToString("") { " $it" } + (failures?.let { " $it" } ?: "")
                        } ?: failures ?: tr("backups.killSwitch.killed", "count" to r.totalKilled),
                        color = if (r.modelWorkErrors.isNotEmpty()) MaterialTheme.colorScheme.error else androidx.compose.ui.graphics.Color.Unspecified,
                        modifier = Modifier.testTag("killResult"),
                    )
                    r.webAccess?.let { w ->
                        Text(
                            (if (w.allowWebSearch == false) tr("backups.killSwitch.webAccessOff")
                            else tr("backups.killSwitch.webAccessFailed", "error" to (w.error ?: tr("backups.killSwitch.unknownError")))) +
                                (if (w.agentBrowser?.taskStopped == true) " " + tr("backups.killSwitch.agentTaskStopped") else "") +
                                (if ((w.agentBrowser?.browserClosed ?: 0) > 0) " " + tr("backups.killSwitch.agentBrowserClosed") else ""),
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    r.killedProcesses.forEach { p ->
                        Text(tr("backups.killSwitch.processWithType", "pid" to p.pid, "type" to (p.type ?: "")) + " · " +
                            tr("backups.killSwitch.duration", "seconds" to "%.1f".format(p.duration ?: 0.0)), style = MaterialTheme.typography.bodySmall)
                    }
                    if (r.failedProcesses.isNotEmpty()) {
                        Text(tr("backups.killSwitch.failedToKill") + ":", color = MaterialTheme.colorScheme.error)
                        r.failedProcesses.forEach { p -> Text(tr("backups.killSwitch.process", "pid" to p.pid), style = MaterialTheme.typography.bodySmall) }
                    }
                }
                state.killRefusal?.let { RefusalNotice(it, actions.addKey) }
                state.killError?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                if (state.killBusy) CircularProgressIndicator()
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = actions.systemStatus, enabled = !state.killBusy) { Text(tr("backups.killSwitch.getSystemStatus")) }
                    OutlinedButton(onClick = actions.cleanup, enabled = !state.killBusy) { Text(tr("backups.killSwitch.cleanupDead")) }
                    Button(onClick = { confirming = true }, enabled = !state.killBusy,
                        colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        modifier = Modifier.testTag("killAll")) { Text(tr("backups.killSwitch.killAll")) }
                }
            }
        },
        confirmButton = { TextButton(onClick = { actions.openKill(false) }, enabled = !state.killBusy) { Text(tr("dialogs.shared.close")) } },
    )
    if (confirming) {
        AlertDialog(
            onDismissRequest = { confirming = false },
            title = { Text(tr("backups.killSwitch.confirmTitle")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(tr("backups.killSwitch.confirmDescription"))
                    Text(tr("settings.ui.confirmDialog.notTouched", "keeps" to tr("backups.killSwitch.confirmKeeps")), style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                TextButton(onClick = { confirming = false; actions.killAll() }, modifier = Modifier.testTag("killConfirm")) {
                    Text(tr("backups.killSwitch.confirmLabel"), color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = { TextButton(onClick = { confirming = false }) { Text(tr("dialogs.shared.cancel")) } },
        )
    }
}
