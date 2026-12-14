package com.guaardvark.mobile.ui.agents

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.McpAuditEntryDto
import com.guaardvark.mobile.net.McpForm
import com.guaardvark.mobile.net.McpServerDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import kotlinx.coroutines.delay

/** MCPServersSection's poll. */
private const val POLL_MS = 15_000L

private val Ok = Color(0xFF4CAF50)
private val Warn = Color(0xFFFF9800)

@Composable
private fun tone(t: String): Color = when (t) {
    "ok" -> Ok
    "warn" -> Warn
    "error" -> MaterialTheme.colorScheme.error
    "info" -> MaterialTheme.colorScheme.primary
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

private fun statusTone(s: String) = when (s) {
    "connected" -> "ok"
    "connecting" -> "info"
    "error" -> "error"
    else -> "neutral"
}

@Composable
fun McpScreen(onAddKey: (String) -> Unit, vm: McpViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner) {
        owner.repeatOnLifecycle(Lifecycle.State.STARTED) {
            vm.load()
            while (true) {
                delay(POLL_MS)
                vm.poll()
            }
        }
    }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val st = state.status

    RefreshBox(refreshing, { vm.refresh() }, Modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize().testTag("mcpServers"),
            contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            val refused = state.refused
            when {
                refused != null -> item { RefusalNotice(refused, addKey) }
                st != null && !st.mcpEnabled -> item { EmptyCard(tr("settingsAccess.mcp.disabled")) }
                else -> {
                    item {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            if (st == null) {
                                Text(tr("settingsAccess.mcp.loading"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            } else {
                                SmallTag(
                                    tr("settingsAccess.mcp.connectedCount", "connected" to st.serversConnected, "configured" to st.serversConfigured),
                                    color = tone(if (st.serversConnected > 0) "ok" else "neutral"),
                                )
                                SmallTag(tr("settingsAccess.mcp.tools", "count" to st.totalTools))
                                SmallTag(tr("settingsAccess.mcp.calls", "count" to st.totalCalls))
                                if (!st.sdkAvailable) SmallTag(tr("settingsAccess.mcp.sdkMissing"), color = tone("error"))
                            }
                        }
                    }
                    item {
                        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = vm::openAdd, modifier = Modifier.testTag("addMcpServer")) {
                                Icon(Icons.Default.Add, null, Modifier.size(18.dp)); Spacer(Modifier.size(6.dp)); Text(tr("settingsAccess.mcp.addServer"))
                            }
                            OutlinedButton(onClick = vm::reload, enabled = "_reload" !in state.busy) {
                                if ("_reload" in state.busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                else Text(tr("settingsAccess.mcp.reloadConfig"))
                            }
                        }
                    }
                    state.message?.let { m -> item { NoticeBar(m, vm::dismissMessage) } }
                    items(state.configErrors) { e ->
                        Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                            Text(e, Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onTertiaryContainer, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    when {
                        state.loading && state.servers.isEmpty() -> item { CenterLoading() }
                        state.servers.isEmpty() -> item { EmptyCard(tr("settingsAccess.mcp.noServers")) }
                        else -> items(state.servers, key = { it.name }) { s -> ServerCard(s, state, vm) }
                    }
                    item {
                        TextButton(onClick = vm::toggleAudit) {
                            Text(if (state.showAudit) tr("settingsAccess.mcp.hideActivity") else tr("settingsAccess.mcp.showActivity"))
                        }
                    }
                    if (state.showAudit) {
                        if (state.audit.isEmpty()) item {
                            Text(tr("settingsAccess.mcp.noCalls"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        } else items(state.audit) { a -> AuditRow(a) }
                    }
                }
            }
        }
    }

    state.dialog?.let { d -> ServerSheet(d, vm) }
    state.removing?.let { s ->
        ConfirmActionDialog(
            title = tr("settingsAccess.mcp.removeTitle", "name" to s.name),
            description = tr("settingsAccess.mcp.removeDescription"),
            facts = listOf(
                tr("settingsAccess.mcp.factCommand") to (s.command ?: "–"),
                tr("settingsAccess.mcp.factTools") to (if (s.connected) s.toolCount.toString() else tr("settingsAccess.mcp.notConnected")),
            ),
            keeps = tr("settingsAccess.mcp.removeKeeps"),
            confirmLabel = tr("settingsAccess.mcp.remove"),
            onConfirm = vm::confirmRemove,
            onDismiss = { vm.askRemove(null) },
        )
    }
}

@Composable
private fun ServerCard(s: McpServerDto, state: McpUiState, vm: McpViewModel) {
    val busy = s.name in state.busy
    val open = state.expanded == s.name
    Card(Modifier.fillMaxWidth().testTag("mcp-${s.name}")) {
        Column(Modifier.padding(start = 14.dp, end = 8.dp, top = 12.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(s.name, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                SmallTag(s.status, color = tone(statusTone(s.status)))
            }
            Text(
                listOfNotNull(
                    s.command,
                    tr("settingsAccess.mcp.connectsAtStart").takeIf { s.autoConnect },
                    tr("settingsAccess.mcp.serverDisabled").takeIf { s.disabled },
                    if (s.connected) tr("settingsAccess.mcp.tools", "count" to s.toolCount) else null,
                ).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, fontFamily = FontFamily.Monospace,
            )
            s.lastError?.takeIf { it.isNotBlank() && !open }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, maxLines = 3) }
            Row(Modifier.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                if (s.connected) {
                    FilledTonalButton(onClick = { vm.disconnect(s) }, enabled = !busy) { BusyLabel(busy, tr("settingsAccess.mcp.disconnect")) }
                } else {
                    FilledTonalButton(onClick = { vm.connect(s) }, enabled = !busy && !s.disabled) { BusyLabel(busy, tr("settingsAccess.mcp.connect")) }
                }
                TextButton(onClick = { vm.toggleExpanded(s.name) }) {
                    Text(if (open) tr("settingsAccess.mcp.hideTools") else tr("settingsAccess.mcp.showTools"))
                }
                TextButton(onClick = { vm.openEdit(s.name) }) { Text(tr("settingsAccess.mcp.edit")) }
                TextButton(onClick = { vm.askRemove(s) }) { Text(tr("settingsAccess.mcp.remove"), color = MaterialTheme.colorScheme.error) }
            }
            if (open) {
                HorizontalDivider()
                ServerDetail(state)
            }
        }
    }
}

@Composable
private fun BusyLabel(busy: Boolean, label: String) {
    if (busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp) else Text(label)
}

/** ServerDetail: the last error, each tool with its policy, and the server's stderr. */
@Composable
private fun ServerDetail(state: McpUiState) {
    val d = state.detail
    Column(Modifier.padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        state.detailError?.let { Text(errorText(it), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall); return@Column }
        if (d == null) { CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp); return@Column }
        d.lastError?.takeIf { it.isNotBlank() }?.let {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Text(it, Modifier.padding(10.dp), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodySmall)
            }
        }
        if (d.tools.isEmpty()) {
            Text(
                if (d.connected) tr("settingsAccess.mcp.detail.noTools") else tr("settingsAccess.mcp.detail.connectToSee"),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        } else {
            d.tools.forEach { t ->
                val policy = when (t.policy) {
                    "confirm" -> tr("settingsAccess.mcp.policy.confirm") to "warn"
                    "deny" -> tr("settingsAccess.mcp.policy.deny") to "error"
                    else -> tr("settingsAccess.mcp.policy.allow") to "ok"
                }
                Column {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(t.name, Modifier.weight(1f, fill = false), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                        SmallTag(policy.first, color = tone(policy.second))
                    }
                    t.policyReason?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                    t.description?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                }
            }
        }
        d.stderrTail?.takeIf { it.isNotBlank() }?.let {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerHigh)) {
                SelectionContainer {
                    Text(it.takeLast(2000), Modifier.padding(10.dp).horizontalScroll(rememberScrollState()), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.labelSmall)
                }
            }
        }
    }
}

@Composable
private fun AuditRow(a: McpAuditEntryDto) {
    val pill = when {
        a.success -> tr("settingsAccess.mcp.audit.ok") to "ok"
        a.decision == "needs_approval" -> tr("settingsAccess.mcp.audit.needsApproval") to "warn"
        a.decision == "deny" -> tr("settingsAccess.mcp.audit.blocked") to "error"
        else -> tr("settingsAccess.mcp.audit.failed") to "error"
    }
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.fillMaxWidth().padding(10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("${a.server}/${a.tool}", Modifier.weight(1f), fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
                SmallTag(pill.first, color = tone(pill.second))
            }
            Text(
                listOfNotNull(shortTime(a.ts).takeIf { it != "—" }, a.caller).joinToString(" · "),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            (a.error ?: a.args?.toString())?.let { Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3) }
        }
    }
}

/** ServerDialog as a full-height sheet: the whole definition, Save once there is a name and a command. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ServerSheet(d: McpDialog, vm: McpViewModel) {
    val f = d.form
    fun field(label: String, value: String, set: (McpForm, String) -> McpForm, help: String? = null, multi: Boolean = false, placeholder: String? = null, enabled: Boolean = true, number: Boolean = false) =
        @Composable {
            OutlinedTextField(
                value, { v -> vm.edit { set(it, v) } }, Modifier.fillMaxWidth(), enabled = enabled,
                label = { Text(label) }, singleLine = !multi, minLines = if (multi) 2 else 1,
                placeholder = placeholder?.let { { Text(it) } },
                supportingText = help?.let { { Text(it) } },
                keyboardOptions = if (number) KeyboardOptions(keyboardType = KeyboardType.Number) else KeyboardOptions.Default,
                textStyle = if (multi) MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace) else MaterialTheme.typography.bodyLarge,
            )
        }
    ModalBottomSheet(onDismissRequest = { if (!d.saving) vm.closeDialog() }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().imePadding().testTag("mcpServerSheet"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            SheetTitle(if (d.isEdit) tr("settingsAccess.mcp.dialog.editTitle", "name" to f.name) else tr("settingsAccess.mcp.dialog.addTitle"))
            d.error?.let { NoticeBar(com.guaardvark.mobile.ui.library.Msg.raw(errorText(it), error = true), {}) }
            field(tr("settingsAccess.mcp.dialog.name"), f.name, { m, v -> m.copy(name = v) }, help = tr("settingsAccess.mcp.dialog.nameHelp"), enabled = !d.isEdit)()
            field(tr("settingsAccess.mcp.dialog.command"), f.command, { m, v -> m.copy(command = v) }, help = tr("settingsAccess.mcp.dialog.commandHelp"), placeholder = "npx")()
            field(tr("settingsAccess.mcp.dialog.args"), f.args, { m, v -> m.copy(args = v) }, multi = true, placeholder = "-y\n@modelcontextprotocol/server-filesystem\n/path/to/shared")()
            field(tr("settingsAccess.mcp.dialog.env"), f.env, { m, v -> m.copy(env = v) }, help = tr("settingsAccess.mcp.dialog.envHelp"), multi = true)()
            field(tr("settingsAccess.mcp.dialog.fixedArgs"), f.fixedArgs, { m, v -> m.copy(fixedArgs = v) }, help = tr("settingsAccess.mcp.dialog.fixedArgsHelp"), multi = true, placeholder = "root=\${GUAARDVARK_ROOT}")()
            field(tr("settingsAccess.mcp.dialog.description"), f.description, { m, v -> m.copy(description = v) })()
            field(tr("settingsAccess.mcp.dialog.keywords"), f.keywords, { m, v -> m.copy(keywords = v) }, help = tr("settingsAccess.mcp.dialog.keywordsHelp"))()
            field(tr("settingsAccess.mcp.dialog.denyTools"), f.denyTools, { m, v -> m.copy(denyTools = v) })()
            field(tr("settingsAccess.mcp.dialog.allowTools"), f.allowTools, { m, v -> m.copy(allowTools = v) })()
            field(tr("settingsAccess.mcp.dialog.confirmTools"), f.confirmTools, { m, v -> m.copy(confirmTools = v) })()
            field(tr("settingsAccess.mcp.dialog.autoApproveTools"), f.autoApproveTools, { m, v -> m.copy(autoApproveTools = v) }, help = tr("settingsAccess.mcp.dialog.autoApproveHelp"))()
            field(tr("settingsAccess.mcp.dialog.timeout"), f.timeout, { m, v -> m.copy(timeout = v.filter { it.isDigit() || it == '.' }) }, number = true)()
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("settingsAccess.mcp.dialog.autoConnect"), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                Switch(f.autoConnect, { v -> vm.edit { it.copy(autoConnect = v) } })
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeDialog, enabled = !d.saving) { Text(tr("settingsAccess.mcp.dialog.cancel")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::save, enabled = !d.saving && f.name.isNotBlank() && f.command.isNotBlank(), modifier = Modifier.testTag("saveMcpServer")) {
                    if (d.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = MaterialTheme.colorScheme.onPrimary)
                    else Text(tr("settingsAccess.mcp.dialog.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}
