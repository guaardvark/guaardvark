package com.guaardvark.mobile.ui.common

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.i18n.tr

/**
 * components/settings/ui/ConfirmActionDialog.jsx: a destructive action's title, what it does,
 * the facts (counts, the model named), what it leaves alone ("Not touched: …"), "This cannot be
 * undone." unless [reversible], and the confirm button, [red] only for stopping or restarting something. [keeps] is the text after
 * "Not touched:"; pass [keepsWhole] for a string that already begins with it.
 */
@Composable
fun ConfirmActionDialog(
    title: String,
    description: String?,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    facts: List<Pair<String, String>> = emptyList(),
    keeps: String? = null,
    keepsWhole: String? = null,
    reversible: Boolean = false,
    red: Boolean = false,
    busy: Boolean = false,
    extra: (@Composable () -> Unit)? = null,
) {
    AlertDialog(
        onDismissRequest = { if (!busy) onDismiss() },
        icon = { Icon(Icons.Outlined.WarningAmber, null, tint = if (reversible) MaterialTheme.colorScheme.tertiary else MaterialTheme.colorScheme.error) },
        title = { Text(title) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                description?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
                if (facts.isNotEmpty()) {
                    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        facts.forEach { (label, value) ->
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(label, Modifier.weight(0.45f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(value, Modifier.weight(0.55f), style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.Medium)
                            }
                        }
                    }
                }
                extra?.invoke()
                (keepsWhole ?: keeps?.let { tr("settings.ui.confirmDialog.notTouched", "keeps" to it) })?.let {
                    Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (!reversible) Text(tr("settings.ui.confirmDialog.cannotUndo"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirm, enabled = !busy, modifier = Modifier.testTag("confirmAction")) {
                if (busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                else Text(confirmLabel, color = if (red) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
            }
        },
        dismissButton = { TextButton(onClick = onDismiss, enabled = !busy) { Text(tr("settings.ui.confirmDialog.cancel")) } },
    )
}

/** Row helper kept with the dialog: a label over a muted line, as the page's Cluster help reads. */
@Composable
fun LabeledHelp(label: String, help: String?, modifier: Modifier = Modifier) {
    Column(modifier) {
        Text(label, style = MaterialTheme.typography.titleSmall)
        help?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}
