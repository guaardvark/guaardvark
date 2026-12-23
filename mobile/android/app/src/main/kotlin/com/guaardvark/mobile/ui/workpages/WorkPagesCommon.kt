package com.guaardvark.mobile.ui.workpages

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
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
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

/** The selected machine and its client, for the Work pages' view models. */
abstract class MachineViewModel(private val store: MachineStore, private val connections: Connections) : ViewModel() {
    private val _machine = MutableStateFlow<SavedMachine?>(null)

    /** The machine these pages talk to, once known: for the add-key link and for loading its pictures. */
    val machine: StateFlow<SavedMachine?> = _machine.asStateFlow()

    protected suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return null
        _machine.value = m
        return connections.client(m)
    }

    fun clientFor(m: SavedMachine?): GxClient? = m?.let { connections.client(it) }
}

/** The backend's own message from a JSON answer ({message} or {error}), when it sent one. */
fun JsonObject.messageText(): String? =
    ((this["message"] ?: this["error"]) as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() }

fun JsonElement?.text(): String? = (this as? JsonPrimitive)?.contentOrNull

/**
 * The page's feedback as the web UI's snackbar and alert carry it: a refusal with its
 * add-key link, any other failure in the machine's words, or a message.
 */
@Composable
fun PageFeedback(message: Msg?, error: GxError?, onDismiss: () -> Unit, onAddKey: (() -> Unit)?) {
    error?.let { e ->
        Column(Modifier.fillMaxWidth().testTag("pageError")) {
            if (e is GxError.Refused) RefusalNotice(e, onAddKey)
            else Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Text(errorText(e), Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onErrorContainer)
            }
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
    message?.let { m ->
        Card(Modifier.fillMaxWidth().testTag("pageMessage")) {
            Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    msgText(m), Modifier.weight(1f).padding(vertical = 8.dp),
                    color = if (m.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                )
                TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
            }
        }
    }
}

@Composable
fun LoadingRow(text: String? = null) {
    Row(Modifier.fillMaxWidth().padding(vertical = 24.dp), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
        CircularProgressIndicator()
        text?.let { Text(it, Modifier.padding(start = 12.dp), color = MaterialTheme.colorScheme.onSurfaceVariant) }
    }
}

@Composable
fun EmptyCard(text: String, modifier: Modifier = Modifier) {
    Card(modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Text(text, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

/** A confirmation the web page asks with window.confirm or its own dialog. [destructive] is for stopping something that runs; a delete is never red. */
@Composable
fun ConfirmDialog(
    text: String,
    confirmLabel: String,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
    title: String? = null,
    destructive: Boolean = false,
    dismissLabel: String = tr("common.cancel"),
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = title?.let { { Text(it) } },
        text = { Text(text) },
        confirmButton = {
            Button(
                onClick = onConfirm, modifier = Modifier.testTag("confirm"),
                colors = if (destructive) ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error) else ButtonDefaults.buttonColors(),
            ) { Text(confirmLabel) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(dismissLabel) } },
    )
}

/**
 * A list of short strings as the web UI's chip fields keep them: type and add (Enter or +),
 * tap a chip to remove it, and suggested values to pick where the web UI offers them.
 */
@Composable
fun ChipListField(
    label: String,
    items: List<String>,
    onChange: (List<String>) -> Unit,
    modifier: Modifier = Modifier,
    placeholder: String? = null,
    help: String? = null,
    suggestions: List<String> = emptyList(),
    enabled: Boolean = true,
) {
    var input by rememberSaveable { mutableStateOf("") }
    val add = {
        val v = input.trim()
        if (v.isNotEmpty() && v !in items) onChange(items + v)
        input = ""
    }
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        OutlinedTextField(
            input, { input = it }, Modifier.fillMaxWidth(),
            label = { Text(label) }, placeholder = placeholder?.let { { Text(it) } },
            supportingText = help?.let { { Text(it) } }, singleLine = true, enabled = enabled,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { add() }),
            trailingIcon = { IconButton(onClick = add, enabled = enabled && input.isNotBlank()) { Icon(Icons.Default.Add, label) } },
        )
        if (items.isNotEmpty()) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items.forEach { v ->
                    InputChip(selected = false, onClick = { if (enabled) onChange(items - v) }, label = { Text(v) },
                        trailingIcon = { Icon(Icons.Outlined.Close, tr("dialogs.shared.remove"), Modifier.size(16.dp)) })
                }
            }
        }
        val left = suggestions.filter { it !in items }
        if (left.isNotEmpty()) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                left.forEach { s -> SuggestionChip(onClick = { if (enabled) onChange(items + s) }, label = { Text(s, style = MaterialTheme.typography.labelSmall) }) }
            }
        }
    }
}
