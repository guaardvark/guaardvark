package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.library.msgText
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first

/** The machine the app is pointed at and its client, as every native screen picks it. */
suspend fun currentMachine(store: MachineStore, connections: Connections): Pair<SavedMachine, GxClient>? {
    val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
    return m to connections.client(m)
}

/** A failed load: the key notice for a refusal, the machine's words otherwise, with a retry. */
@Composable
fun LoadError(error: GxError, onAddKey: (() -> Unit)?, onRetry: (() -> Unit)? = null) {
    if (error is GxError.Refused) {
        RefusalNotice(error, onAddKey)
        return
    }
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
        Row(Modifier.padding(start = 14.dp, end = 4.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(errorText(error), Modifier.weight(1f), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodyMedium)
            if (onRetry != null) TextButton(onClick = onRetry) { Text(tr("common.retry")) }
        }
    }
}

/** A line the page shows in an alert or snackbar, dismissable. A refusal shows the key notice. */
@Composable
fun NoticeBar(msg: Msg, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val colors = MaterialTheme.colorScheme
    Card(
        modifier.fillMaxWidth().testTag("notice"),
        colors = CardDefaults.cardColors(containerColor = if (msg.error) colors.errorContainer else colors.surfaceContainerHigh),
    ) {
        Row(Modifier.padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            SelectionContainer(Modifier.weight(1f).padding(vertical = 10.dp)) {
                Text(msgText(msg), color = if (msg.error) colors.onErrorContainer else colors.onSurface, style = MaterialTheme.typography.bodyMedium)
            }
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

/** A failure from an action, as a notice: the machine's words. */
@Composable
fun ActionError(e: GxError, onAddKey: (() -> Unit)?, onDismiss: () -> Unit) {
    if (e is GxError.Refused) {
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            RefusalNotice(e, onAddKey)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    } else {
        NoticeBar(Msg.raw(errorText(e), error = true), onDismiss)
    }
}

@Composable
fun CenterLoading(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().padding(vertical = 40.dp), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
}

@Composable
fun EmptyCard(text: String, modifier: Modifier = Modifier, hint: String? = null) {
    Card(modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(20.dp).fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(text, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyLarge)
            hint?.let { Text(it, color = MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodySmall) }
        }
    }
}

/**
 * The web UI's ConfirmActionDialog (components/settings/ui): what happens, the facts it acts on,
 * what it leaves alone, and whether it can be undone.
 */
@Composable
fun ConfirmActionDialog(
    title: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    description: String? = null,
    facts: List<Pair<String, String>> = emptyList(),
    keeps: String? = null,
    reversible: Boolean = false,
    busy: Boolean = false,
) {
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        title = { Text(title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                description?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                if (facts.isNotEmpty()) {
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            facts.forEach { (label, value) ->
                                Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(value, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium)
                            }
                        }
                    }
                }
                keeps?.let {
                    Text(tr("settings.ui.confirmDialog.notTouched", "keeps" to it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (!reversible) {
                    Text(tr("settings.ui.confirmDialog.cannotUndo"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, enabled = !busy, modifier = Modifier.testTag("confirmAction")) {
                if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                else Text(confirmLabel, color = if (reversible) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text(tr("settings.ui.confirmDialog.cancel")) } },
    )
}

/** A read-only field that opens a menu of choices: the web UI's native selects. */
@Composable
fun ChoiceField(
    label: String,
    value: String,
    options: List<Pair<String, String>>,
    onPick: (String) -> Unit,
    modifier: Modifier = Modifier,
    help: String? = null,
    enabled: Boolean = true,
) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        OutlinedTextField(
            options.firstOrNull { it.first == value }?.second ?: value, {}, Modifier.fillMaxWidth(), readOnly = true, enabled = enabled,
            label = { Text(label) }, singleLine = true,
            trailingIcon = { Icon(Icons.Default.ArrowDropDown, null) },
            supportingText = help?.takeIf { it.isNotBlank() }?.let { { Text(it) } },
        )
        if (enabled) Box(Modifier.matchParentSize().clickable { open = true })
        DropdownMenu(open, { open = false }) {
            options.forEach { (v, l) -> DropdownMenuItem(text = { Text(l) }, onClick = { open = false; onPick(v) }) }
        }
    }
}

/** A filter chip that opens a menu: compact filters for a phone's width. */
@Composable
fun MenuChip(label: String, value: String, options: List<Pair<String, String>>, onPick: (String) -> Unit, modifier: Modifier = Modifier, active: Boolean = value.isNotEmpty()) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        FilterChip(
            selected = active, onClick = { open = true },
            label = { Text("$label: " + (options.firstOrNull { it.first == value }?.second ?: value), maxLines = 1) },
            trailingIcon = { Icon(Icons.Default.ArrowDropDown, null, Modifier.size(18.dp)) },
        )
        DropdownMenu(open, { open = false }) {
            options.forEach { (v, l) -> DropdownMenuItem(text = { Text(l) }, onClick = { open = false; onPick(v) }) }
        }
    }
}

/** "12/09 14:03:22", the memory table's compact time; null or unreadable shows a dash. */
fun shortTime(iso: String?): String {
    iso ?: return "—"
    val t = runCatching { java.time.OffsetDateTime.parse(iso).atZoneSameInstant(java.time.ZoneId.systemDefault()) }.getOrNull()
        ?: runCatching { java.time.LocalDateTime.parse(iso.removeSuffix("Z")).atZone(java.time.ZoneOffset.UTC).withZoneSameInstant(java.time.ZoneId.systemDefault()) }.getOrNull()
        ?: return "—"
    return "%02d/%02d %02d:%02d:%02d".format(t.monthValue, t.dayOfMonth, t.hour, t.minute, t.second)
}

/** A title row with a hint line, used at the top of sheets. */
@Composable
fun SheetTitle(title: String, subtitle: String? = null) {
    Column(Modifier.fillMaxWidth().padding(bottom = 4.dp)) {
        Text(title, style = MaterialTheme.typography.titleLarge)
        subtitle?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}
