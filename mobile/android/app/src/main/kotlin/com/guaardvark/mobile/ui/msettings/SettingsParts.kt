package com.guaardvark.mobile.ui.msettings

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.sj.byteSize

/** StatusPill tones. */
enum class Tone { OK, INFO, WARN, ERROR, NEUTRAL }

@Composable
fun toneColor(t: Tone): Color = when (t) {
    Tone.OK -> MaterialTheme.colorScheme.primary
    Tone.INFO -> MaterialTheme.colorScheme.secondary
    Tone.WARN -> MaterialTheme.colorScheme.tertiary
    Tone.ERROR -> MaterialTheme.colorScheme.error
    Tone.NEUTRAL -> MaterialTheme.colorScheme.onSurfaceVariant
}

/** A status pill: a dot and a short label, as StatusPill shows it. */
@Composable
fun Pill(label: String, tone: Tone, modifier: Modifier = Modifier) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        val c = toneColor(tone)
        androidx.compose.foundation.Canvas(Modifier.size(8.dp)) { drawCircle(c) }
        Text(label, style = MaterialTheme.typography.labelLarge, color = toneColor(tone))
    }
}

/** A SettingsCluster: a label, its help, and its controls. */
@Composable
fun Cluster(label: String, help: String? = null, note: String? = null, content: @Composable ColumnScope.() -> Unit) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(label, Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleSmall)
                note?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            help?.takeIf { it.isNotBlank() }?.let { Hint(it) }
            content()
        }
    }
}

@Composable
fun Hint(text: String, color: Color = MaterialTheme.colorScheme.onSurfaceVariant) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = color)
}

/** A SettingChip as a phone row: the label, its explanation, a note, and the switch. */
@Composable
fun ToggleRow(
    label: String,
    checked: Boolean,
    onChange: (Boolean) -> Unit,
    help: String? = null,
    enabled: Boolean = true,
    note: String? = null,
    tag: String? = null,
    onSettings: (() -> Unit)? = null,
) {
    Column(Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.bodyLarge)
                note?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            onSettings?.let { TextButton(onClick = it) { Text(tr("settings.ui.chipSettings", "label" to label), maxLines = 1, overflow = TextOverflow.Ellipsis) } }
            Switch(checked, onChange, enabled = enabled, modifier = if (tag != null) Modifier.testTag(tag) else Modifier)
        }
        help?.takeIf { it.isNotBlank() }?.let { Hint(it) }
    }
}

/** A Select as a button that opens a menu; [options] are value to label. */
@Composable
fun SelectRow(label: String, value: String?, options: List<Pair<String, String>>, onSelect: (String) -> Unit, enabled: Boolean = true, error: Boolean = false, tag: String? = null) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton(onClick = { open = true }, enabled = enabled, modifier = Modifier.fillMaxWidth().then(if (tag != null) Modifier.testTag(tag) else Modifier)) {
            Column(Modifier.weight(1f)) {
                Text(label, style = MaterialTheme.typography.labelSmall)
                Text(
                    options.firstOrNull { it.first == value }?.second ?: value ?: "—", maxLines = 2, overflow = TextOverflow.Ellipsis,
                    color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                )
            }
            Icon(Icons.Default.ArrowDropDown, null)
        }
        DropdownMenu(open, { open = false }) {
            options.forEach { (v, l) ->
                DropdownMenuItem(text = { Text(l) }, onClick = { open = false; onSelect(v) })
            }
        }
    }
}

/** ChoiceChips: one choice of a few, in a wrapping row. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun Choices(value: String?, options: List<Pair<String, String>>, onSelect: (String) -> Unit, enabled: Boolean = true) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        options.forEach { (v, l) -> FilterChip(selected = v == value, onClick = { if (v != value) onSelect(v) }, label = { Text(l) }, enabled = enabled) }
    }
}

/** A row of actions that wraps on a narrow phone. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
fun Actions(content: @Composable () -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) { content() }
}

/** An action button with the page's busy spinner. */
@Composable
fun Act(label: String, onClick: () -> Unit, enabled: Boolean = true, busy: Boolean = false, destructive: Boolean = false, primary: Boolean = false, tag: String? = null) {
    val m = if (tag != null) Modifier.testTag(tag) else Modifier
    val content: @Composable () -> Unit = {
        if (busy) CircularProgressIndicator(Modifier.size(16.dp).padding(end = 0.dp), strokeWidth = 2.dp)
        Text(label, Modifier.padding(start = if (busy) 8.dp else 0.dp), color = if (destructive && enabled) MaterialTheme.colorScheme.error else androidx.compose.ui.graphics.Color.Unspecified)
    }
    if (primary) androidx.compose.material3.FilledTonalButton(onClick = onClick, enabled = enabled && !busy, modifier = m) { content() }
    else OutlinedButton(onClick = onClick, enabled = enabled && !busy, modifier = m) { content() }
}

/** A link to a page the app opens elsewhere (a native screen, or the web UI). */
@Composable
fun LinkRow(label: String, onClick: () -> Unit, web: Boolean = false) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), color = MaterialTheme.colorScheme.primary)
        if (web) Icon(Icons.AutoMirrored.Filled.OpenInNew, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
    }
}

@Composable
fun Divider() = HorizontalDivider(Modifier.padding(vertical = 2.dp))

/** settingsSections.units.* as the page formats sizes. */
@Composable
fun sizeText(bytes: Long?): String {
    val (unit, n) = byteSize(bytes)
    return tr("settingsSections.units.$unit", "size" to n)
}
