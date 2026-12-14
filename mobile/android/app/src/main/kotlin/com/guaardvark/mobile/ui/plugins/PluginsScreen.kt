package com.guaardvark.mobile.ui.plugins

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.PluginDto
import com.guaardvark.mobile.net.VramBudget
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import java.util.Locale

data class PluginsActions(
    val toggle: (PluginDto) -> Unit = {},
    val refresh: () -> Unit = {},
    val clearNotice: () -> Unit = {},
    val startOllama: () -> Unit = {},
    val dismissOllama: () -> Unit = {},
    val addKey: () -> Unit = {},
)

@Composable
fun PluginsScreen(onAddKey: (String) -> Unit, vm: PluginsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    // Live only while shown, as the page's socket lives only while it is mounted.
    DisposableEffect(owner) {
        val obs = LifecycleEventObserver { _, e ->
            if (e == Lifecycle.Event.ON_RESUME) vm.setActive(true)
            if (e == Lifecycle.Event.ON_PAUSE) vm.setActive(false)
        }
        owner.lifecycle.addObserver(obs)
        if (owner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) vm.setActive(true)
        onDispose { owner.lifecycle.removeObserver(obs); vm.setActive(false) }
    }
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    PluginsContent(state, refreshing = refreshing, actions = PluginsActions(
        toggle = { vm.toggle(it) }, refresh = { vm.refresh() }, clearNotice = vm::clearNotice,
        startOllama = { vm.startOllama() }, dismissOllama = vm::dismissOllama,
        addKey = { state.machine?.let { onAddKey(it.id) } },
    ))
}

private fun gb(mb: Double) = String.format(Locale.ROOT, "%.1f", mb / 1024)

@Composable
private fun noticeText(n: PluginNotice): String {
    val args = n.args.map { (k, v) -> k to (if (k == "message" && v == null) tr("plugins.page.coolingDown") else v) }.toTypedArray()
    return n.text ?: n.key?.let { tr(it, *args) } ?: ""
}

/** PluginsPage.jsx: the VRAM budget, then a card per plugin with its switch; stateless. */
@Composable
fun PluginsContent(state: PluginsUiState, actions: PluginsActions, refreshing: Boolean = false) {
    com.guaardvark.mobile.ui.common.RefreshBox(refreshing, actions.refresh, Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize().testTag("plugins"), contentPadding = androidx.compose.foundation.layout.PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("plugins.page.intro"), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                IconButton(onClick = actions.refresh) { Icon(Icons.Default.Refresh, tr("plugins.page.refresh")) }
            }
        }
        item { VramCard(VramBudget.of(state.vram, state.plugins), state.vram?.gpuName, state.vram?.utilizationPercent) }
        state.notice?.let { n ->
            item {
                Card(Modifier.fillMaxWidth().testTag("pluginNotice")) {
                    Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(noticeText(n), Modifier.weight(1f), color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
                        TextButton(onClick = actions.clearNotice) { Text(tr("common.dismiss")) }
                    }
                }
            }
        }
        state.error?.let { e ->
            item { if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(tr("plugins.page.loadFailed") + ": " + errorText(e), color = MaterialTheme.colorScheme.error) }
        }
        if (state.loading && state.plugins.isEmpty()) {
            item { Row(verticalAlignment = Alignment.CenterVertically) { CircularProgressIndicator(Modifier.size(20.dp)); Text(tr("plugins.page.loading"), Modifier.padding(start = 8.dp)) } }
        } else if (state.plugins.isEmpty() && state.error == null) {
            item {
                Column {
                    Text(tr("plugins.page.emptyTitle"), style = MaterialTheme.typography.titleMedium)
                    Text(tr("plugins.page.emptyBody"), style = MaterialTheme.typography.bodySmall)
                }
            }
        }
        items(state.plugins, key = { it.id }) { p -> PluginCard(p, state.busy != null, actions) }
    }
    }
    if (state.offerOllama) {
        AlertDialog(
            onDismissRequest = actions.dismissOllama,
            title = { Text(tr("plugins.restartOllama.title")) },
            text = { Text(tr("plugins.restartOllama.body")) },
            confirmButton = { TextButton(onClick = actions.startOllama, modifier = Modifier.testTag("startOllama")) { Text(tr("plugins.restartOllama.start")) } },
            dismissButton = { TextButton(onClick = actions.dismissOllama) { Text(tr("plugins.restartOllama.noThanks")) } },
        )
    }
}

/** PluginsPage.jsx:VramBudgetBar: numbers only from the GPU query; "unknown" when it has none. */
@Composable
fun VramCard(b: VramBudget, gpuName: String?, utilization: Double?) {
    val colors = MaterialTheme.colorScheme
    Card(Modifier.fillMaxWidth().testTag("vram")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(tr("plugins.vram.title") + (gpuName?.let { " — $it" } ?: ""), style = MaterialTheme.typography.titleSmall)
            Row {
                Text(
                    if (b.known) tr("plugins.vram.totals", "used" to gb(b.usedMb), "total" to gb(b.totalMb!!)) else tr("plugins.vram.totalUnknown"),
                    Modifier.weight(1f), style = MaterialTheme.typography.bodySmall,
                )
                utilization?.let { Text(tr("plugins.vram.utilization", "percent" to it), style = MaterialTheme.typography.bodySmall, color = if (it > 80) colors.tertiary else colors.onSurfaceVariant) }
            }
            if (b.known) {
                val frac = (b.usedPercent / 100).coerceIn(0.0, 1.0).toFloat()
                Box(Modifier.fillMaxWidth().height(14.dp).background(colors.surfaceContainerHighest, RoundedCornerShape(4.dp))) {
                    Box(
                        Modifier.fillMaxWidth(frac).fillMaxHeight().background(
                            when { b.usedPercent > 90 -> colors.error; b.usedPercent > 70 -> colors.tertiary; else -> colors.primary },
                            RoundedCornerShape(4.dp),
                        ),
                    )
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(b.freeMb?.let { tr("plugins.vram.free", "size" to gb(it)) } ?: tr("plugins.vram.freeUnknown"), style = MaterialTheme.typography.labelMedium)
                b.active.forEach { p ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(Modifier.size(8.dp).background(colors.primary, CircleShape))
                        Text(tr("plugins.vram.pluginEstimate", "name" to p.label, "size" to gb(p.vramEstimateMb)), Modifier.padding(start = 4.dp), style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
            if (b.nearCapacity) Text(tr("plugins.vram.nearCapacity"), color = colors.error, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun PluginCard(p: PluginDto, anyBusy: Boolean, actions: PluginsActions) {
    val cooling = p.cooldownRemaining > 0
    val seconds = kotlin.math.ceil(p.cooldownRemaining).toInt()
    val settling = p.status == "starting" || p.status == "stopping"
    val onOff = if (p.enabled) tr("plugins.card.on") else tr("plugins.card.off")
    val switchLabel = if (cooling) tr("plugins.card.cooling", "state" to onOff, "seconds" to seconds) else onOff
    val status = tr("plugins.status.${p.status}").takeIf { !it.startsWith("plugins.") } ?: p.status
    Card(Modifier.fillMaxWidth().alpha(if (p.status == "running") 1f else 0.75f).testTag("plugin-${p.id}")) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(p.label, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                if (settling) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp)
                Text(status, Modifier.padding(start = 6.dp), style = MaterialTheme.typography.labelLarge,
                    color = if (p.status == "running") MaterialTheme.colorScheme.primary else if (p.status == "error") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Text(p.description ?: tr("plugins.card.noDescription"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            p.statusMessage?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary) }
            if (p.vramEstimateMb > 0) Text(tr("plugins.card.vramEstimate", "size" to gb(p.vramEstimateMb)), style = MaterialTheme.typography.labelMedium)
            HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (cooling) tr("plugins.card.coolingDownTooltip", "seconds" to seconds)
                    else if (!p.enabled) tr("plugins.card.disabledTooltip") else tr("plugins.card.savedTooltip"),
                    Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(switchLabel, Modifier.padding(horizontal = 8.dp), style = MaterialTheme.typography.labelLarge)
                Switch(
                    checked = p.enabled, onCheckedChange = { actions.toggle(p) },
                    enabled = !(anyBusy || settling || cooling),
                    modifier = Modifier.testTag("toggle-${p.id}").semantics { contentDescription = p.label; stateDescription = switchLabel },
                )
            }
        }
    }
}
