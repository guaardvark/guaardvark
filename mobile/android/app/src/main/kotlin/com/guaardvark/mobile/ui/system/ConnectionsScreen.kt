package com.guaardvark.mobile.ui.system

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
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
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.LockOpen
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.R
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ConnectionFullDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProviderSpecDto
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.SecureScreen
import com.guaardvark.mobile.ui.common.errorText
import java.text.DateFormat
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.Date

/** ConnectionsPage.jsx's families, in its order, with the web UI's names for them. */
private val FAMILIES = listOf("social" to "connections.page.families.social", "ai_provider" to "connections.page.families.aiProviders", "mcp_server" to "connections.page.families.mcp")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ConnectionsScreen(onAddKey: (String) -> Unit, onOpenApprovals: () -> Unit, vm: ConnectionsViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.refresh() }
    var family by rememberSaveable { mutableStateOf("social") }
    var adding by remember { mutableStateOf(false) }
    var removing by remember { mutableStateOf<ConnectionFullDto?>(null) }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    val specs = state.providers.filter { it.family == family }

    LazyColumn(
        Modifier.fillMaxSize().testTag("connections"),
        contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("connections.page.intro"), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                IconButton(onClick = { vm.refresh() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
            }
        }
        state.notice?.let { n -> item { NoticeCard(n, vm::clearNotice) } }
        state.error?.let { e ->
            item {
                if (e is GxError.Refused) RefusalNotice(e, addKey)
                else Text(errorText(e), color = MaterialTheme.colorScheme.error)
            }
        }
        state.settings?.let { s ->
            item { PublishingCard(s.publishEnabled, s.postingStopped, s.postingStopReason, state.held, vm::setPublishEnabled, onOpenApprovals) }
        }
        item {
            FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FAMILIES.forEach { (key, label) ->
                    val n = state.connections.count { it.family == key }
                    FilterChip(
                        selected = family == key, onClick = { family = key },
                        label = { Text(if (n > 0) "${tr(label)} · $n" else tr(label)) },
                        modifier = Modifier.testTag("family-$key"),
                    )
                }
            }
        }
        item {
            Button(onClick = { adding = true }, enabled = specs.isNotEmpty(), modifier = Modifier.testTag("addConnection")) {
                Icon(Icons.Default.Add, null, Modifier.size(18.dp))
                Spacer(Modifier.size(6.dp))
                Text(tr("connections.page.addConnection"))
            }
        }
        val own = state.connections.filter { it.family == family }
        when {
            state.loading && state.connections.isEmpty() -> item {
                Row(Modifier.fillMaxWidth().padding(vertical = 32.dp), horizontalArrangement = Arrangement.Center) { CircularProgressIndicator() }
            }
            own.isEmpty() && state.error == null -> item {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                    Text(tr("connections.page.empty"), Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            else -> items(own, key = { it.id }) { conn ->
                ConnectionCard(
                    conn, state.spec(conn.provider), testing = state.testingId == conn.id,
                    onTest = { vm.test(conn) }, onEdit = { vm.openEdit(conn) }, onRemove = { removing = conn },
                    onAllowPublic = { label, on -> vm.setAllowPublic(conn, label, on) },
                    onWithoutApproval = { vm.setPostWithoutApproval(conn, it) },
                )
            }
        }
        if (state.environment.isNotEmpty() || state.storeHealth != null) {
            item { EnvironmentCard(state) }
        }
    }

    if (adding) {
        ModalBottomSheet(onDismissRequest = { adding = false }) {
            Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 12.dp).testTag("providerSheet")) {
                Text(
                    tr("connections.page.addConnection"), Modifier.padding(horizontal = 20.dp, vertical = 8.dp).semantics { heading() },
                    style = MaterialTheme.typography.titleMedium,
                )
                specs.forEach { spec ->
                    Row(
                        Modifier.fillMaxWidth().clickable { adding = false; vm.openNew(spec) }.padding(horizontal = 20.dp, vertical = 14.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(spec.label, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                        if (spec.reviewRequired) AssistChip(onClick = {}, label = { Text(tr("connections.page.appReview")) })
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
        }
    }

    removing?.let { conn ->
        val name = state.spec(conn.provider)?.label ?: conn.provider
        AlertDialog(
            onDismissRequest = { removing = null },
            title = { Text(stringResource(R.string.connections_remove_confirm, "$name · ${conn.accountLabel}")) },
            confirmButton = {
                TextButton(onClick = { removing = null; vm.remove(conn) }) { Text(tr("connections.page.remove"), color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { removing = null }) { Text(tr("dialogs.shared.cancel")) } },
        )
    }

    state.editor?.let { ed -> ConnectionEditorSheet(ed, vm, vm.redirectPreview().orEmpty()) }
}

@Composable
private fun NoticeCard(n: ConnNotice, onDismiss: () -> Unit) {
    val text = n.text ?: n.key?.let { tr(it, *n.args.toList().toTypedArray()) } ?: n.cause?.let { errorText(it) } ?: return
    Card(Modifier.fillMaxWidth().testTag("connNotice")) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f).padding(vertical = 8.dp), color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

@Composable
private fun PublishingCard(
    enabled: Boolean, stopped: Boolean, stopReason: String?, held: Int?,
    onEnabled: (Boolean) -> Unit, onOpenApprovals: () -> Unit,
) {
    Card(Modifier.fillMaxWidth().testTag("publishingCard")) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (stopped) {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                    Text(
                        (stopReason ?: tr("connections.page.postingStopped")) + " " + tr("connections.page.queuedHeld"),
                        Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onErrorContainer,
                    )
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(tr("connections.page.publishingEnabled"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                Switch(enabled, onEnabled, Modifier.testTag("publishEnabled"))
            }
            Text(tr("connections.page.approvalNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            HorizontalDivider()
            // The held publishes themselves are approved, rejected and cancelled on the native Approvals screen.
            Row(
                Modifier.fillMaxWidth().clickable(onClick = onOpenApprovals).padding(vertical = 6.dp).testTag("openApprovals"),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(tr("navigation.items.approvals"), style = MaterialTheme.typography.bodyLarge)
                    if (held != null) {
                        Text(
                            pluralStringResource(R.plurals.connections_held, held, held),
                            style = MaterialTheme.typography.bodySmall,
                            color = if (held > 0) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, null)
            }
        }
    }
}

@Composable
private fun statusColor(status: String) = when (status) {
    "connected" -> MaterialTheme.colorScheme.primary
    "error" -> MaterialTheme.colorScheme.error
    "expired" -> MaterialTheme.colorScheme.tertiary
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}

@Composable
private fun ConnectionCard(
    conn: ConnectionFullDto,
    spec: ProviderSpecDto?,
    testing: Boolean,
    onTest: () -> Unit,
    onEdit: () -> Unit,
    onRemove: () -> Unit,
    onAllowPublic: (String, Boolean) -> Unit,
    onWithoutApproval: (Boolean) -> Unit,
) {
    val uri = LocalUriHandler.current
    Card(Modifier.fillMaxWidth().testTag("connection-${conn.id}")) {
        Column(Modifier.padding(start = 14.dp, end = 14.dp, top = 14.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(spec?.label ?: conn.provider, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                val statusKey = "connections.page.status.${conn.status}"
                val label = tr(statusKey).takeIf { it != statusKey } ?: conn.status
                Text(label, style = MaterialTheme.typography.labelMedium, color = statusColor(conn.status))
            }
            Text(conn.accountLabel, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (conn.credentialEncrypted) Icon(Icons.Default.Lock, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.primary)
                else Icon(Icons.Default.LockOpen, null, Modifier.size(16.dp), tint = MaterialTheme.colorScheme.outline)
                Text(
                    if (conn.hasCredentials) "${conn.credentialHint.orEmpty()} · ${conn.credentialSource.orEmpty()}" else tr("connections.page.noCredentials"),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            conn.errorMessage?.takeIf { it.isNotBlank() }?.let {
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                    Text(it, Modifier.padding(10.dp), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodySmall)
                }
            }
            if (spec?.postsToOwnedChannel == true) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(tr("connections.page.postWithoutApproval"), style = MaterialTheme.typography.bodyMedium)
                        Text(tr("connections.page.withoutApprovalTooltip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    Switch(conn.postsWithoutApproval, onWithoutApproval, Modifier.testTag("withoutApproval-${conn.id}"))
                }
            }
            spec?.capabilities?.publicOptIn?.let { optIn ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(optIn.label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    Switch(conn.publicOptIn?.on == true, { onAllowPublic(optIn.label, it) }, Modifier.testTag("allowPublic-${conn.id}"))
                }
                Text(optIn.explanation, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (optIn.sources.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        optIn.sources.forEach { src ->
                            TextButton(onClick = { runCatching { uri.openUri(src.url) } }) { Text(src.title, style = MaterialTheme.typography.bodySmall) }
                        }
                    }
                }
                if (conn.publicOptIn?.source == "setting") {
                    Text(
                        tr("connections.page.onThroughSetting", "setting" to optIn.legacySetting),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                TextButton(onClick = onTest, enabled = !testing) { Text(if (testing) tr("connections.page.testing") else tr("connections.page.test")) }
                TextButton(onClick = onEdit, enabled = spec != null) { Text(tr("connections.page.edit")) }
                Spacer(Modifier.weight(1f))
                TextButton(onClick = onRemove) { Text(tr("connections.page.remove"), color = MaterialTheme.colorScheme.error) }
            }
        }
    }
}

@Composable
private fun EnvironmentCard(state: ConnectionsUiState) {
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(tr("connections.page.environment"), style = MaterialTheme.typography.titleSmall, modifier = Modifier.semantics { heading() })
            if (state.environment.isNotEmpty()) {
                Text(tr("connections.page.environmentNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    state.environment.forEach { e -> AssistChip(onClick = {}, label = { Text("${e.envKey} · ${e.hint}") }) }
                }
            }
            state.storeHealth?.let { h ->
                val parts = listOfNotNull(
                    if (h.encrypted) tr("connections.page.encrypted") else tr("connections.page.unencrypted"),
                    tr("connections.page.credentialCount", "count" to h.recordCount),
                    h.path?.let { p -> p + (h.modeText?.let { " (" + tr("connections.page.fileMode", "mode" to it) + ")" } ?: "") },
                )
                Text(parts.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

/** ConnectionModal.jsx as a full-height sheet: the fields come from the provider's spec. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ConnectionEditorSheet(ed: ConnEditor, vm: ConnectionsViewModel, redirectUri: String) {
    val spec = ed.spec
    val uri = LocalUriHandler.current
    val clipboard = LocalClipboardManager.current
    ModalBottomSheet(onDismissRequest = vm::closeEditor, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        // Credentials are typed here: keep them out of screenshots and the recents thumbnail.
        SecureScreen()
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp).navigationBarsPadding().testTag("connectionEditor"),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                if (ed.isEdit) tr("dialogs.connection.editTitle", "provider" to spec.label) else tr("dialogs.connection.connectTitle", "provider" to spec.label),
                style = MaterialTheme.typography.titleLarge, modifier = Modifier.semantics { heading() },
            )
            if (spec.setupHelp.isNotBlank()) {
                Text(spec.setupHelp, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (spec.docsUrl.isNotBlank()) {
                TextButton(onClick = { runCatching { uri.openUri(spec.docsUrl) } }, contentPadding = PaddingValues(0.dp)) { Text(tr("dialogs.connection.documentation")) }
            }
            if (spec.setupSteps.isNotEmpty()) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    spec.setupSteps.forEachIndexed { i, step ->
                        SelectionContainer {
                            Text("${i + 1}. " + step.replace("{redirect_uri}", redirectUri), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
            if (spec.notice.isNotBlank()) InfoCard(spec.notice)
            if (spec.reviewRequired) InfoCard(tr("dialogs.connection.reviewRequired"), warn = true)
            if (ed.envManaged) {
                // The web UI's <code> tags are markup, not words.
                InfoCard(tr("dialogs.connection.envManaged", "envKey" to ed.current?.credentialEnvKey.orEmpty()).replace("<code>", "").replace("</code>", ""))
            }
            ed.error?.let { InfoCard(errorText(it), error = true) }
            ed.errorKey?.let { (key, reason) -> InfoCard(tr(key, "reason" to reason), error = true) }

            OutlinedTextField(
                ed.accountSlug, { v -> vm.edit { it.copy(accountSlug = v) } }, Modifier.fillMaxWidth(),
                label = { Text(tr("dialogs.connection.accountName")) }, enabled = !ed.isEdit, singleLine = true,
                supportingText = { Text(tr("dialogs.connection.accountNameHelp")) },
            )
            OutlinedTextField(
                ed.displayName, { v -> vm.edit { it.copy(displayName = v) } }, Modifier.fillMaxWidth(),
                label = { Text(tr("dialogs.connection.displayName")) }, singleLine = true,
            )
            spec.configFields.forEach { f ->
                val value = ed.config[f.name] ?: f.default
                val set = { v: String -> vm.edit { it.copy(config = it.config + (f.name to v)) } }
                if (f.choices.isNotEmpty()) ChoiceField(f.label + if (f.required) " *" else "", value, f.choices, f.help, set)
                else OutlinedTextField(
                    value, set, Modifier.fillMaxWidth(), singleLine = true,
                    label = { Text(f.label + if (f.required) " *" else "") },
                    supportingText = f.help.takeIf { it.isNotBlank() }?.let { { Text(it) } },
                )
            }
            if (!ed.envManaged) {
                spec.credentialFields.forEach { f ->
                    val alreadySet = ed.current?.credentialFields?.contains(f.name) == true
                    OutlinedTextField(
                        ed.secrets[f.name].orEmpty(), { v -> vm.edit { it.copy(secrets = it.secrets + (f.name to v)) } },
                        Modifier.fillMaxWidth().testTag("secret-${f.name}"), singleLine = true,
                        label = { Text(f.label) },
                        placeholder = { Text(if (alreadySet) "••••••••••••••••" else f.placeholder) },
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
                        supportingText = {
                            val help = if (alreadySet) tr("dialogs.connection.configured", "hint" to ed.current?.credentialHint.orEmpty()) else f.help
                            if (help.isNotBlank()) Text(help)
                        },
                    )
                }
            }
            if (spec.isOAuth && !ed.isEdit) {
                Text(tr("dialogs.connection.saveFirst"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (spec.isOAuth && ed.isEdit) {
                ed.current?.tokenExpiresAt?.let { raw ->
                    val at = runCatching { LocalDateTime.parse(raw.substringBefore('+').removeSuffix("Z")).atZone(ZoneId.systemDefault()).toInstant() }.getOrNull()
                    if (at != null) {
                        val date = DateFormat.getDateInstance().format(Date.from(at))
                        val expired = at.toEpochMilli() < System.currentTimeMillis()
                        Text(
                            if (expired) tr("dialogs.connection.expired", "date" to date) else tr("dialogs.connection.lastsUntil", "date" to date),
                            style = MaterialTheme.typography.bodySmall,
                            color = if (expired) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                OutlinedButton(onClick = vm::startOAuth, modifier = Modifier.testTag("oauthStart")) { Text(tr("dialogs.connection.authorizeWith", "provider" to spec.label)) }
                ed.oauth?.let { o ->
                    Text(tr("dialogs.connection.oauthInstructions"), style = MaterialTheme.typography.bodyMedium)
                    SelectionContainer {
                        Text(o.authorizeUrl, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, maxLines = 4)
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilledTonalButton(onClick = { runCatching { uri.openUri(o.authorizeUrl) } }) { Text(tr("common.open")) }
                        TextButton(onClick = { clipboard.setText(AnnotatedString(o.authorizeUrl)) }) { Text(stringResource(R.string.connections_copy_link)) }
                    }
                    OutlinedTextField(
                        ed.oauthCode, { v -> vm.edit { it.copy(oauthCode = v) } }, Modifier.fillMaxWidth().testTag("oauthCode"),
                        label = { Text(tr("dialogs.connection.addressOrCode")) }, singleLine = true,
                    )
                    Button(onClick = vm::completeOAuth, enabled = ed.oauthCode.isNotBlank() && !ed.saving) { Text(tr("dialogs.connection.complete")) }
                }
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                TextButton(onClick = vm::closeEditor) { Text(tr("dialogs.shared.cancel")) }
                Spacer(Modifier.size(8.dp))
                Button(onClick = vm::save, enabled = !ed.saving, modifier = Modifier.testTag("saveConnection")) {
                    Text(if (ed.saving) tr("dialogs.connection.saving") else tr("dialogs.shared.save"))
                }
            }
            Spacer(Modifier.height(12.dp))
        }
    }
}

@Composable
private fun InfoCard(text: String, warn: Boolean = false, error: Boolean = false) {
    val colors = MaterialTheme.colorScheme
    val (bg, fg) = when {
        error -> colors.errorContainer to colors.onErrorContainer
        warn -> colors.tertiaryContainer to colors.onTertiaryContainer
        else -> colors.surfaceContainerHigh to colors.onSurface
    }
    Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = bg)) {
        Text(text, Modifier.padding(12.dp), color = fg, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun ChoiceField(label: String, value: String, choices: List<String>, help: String, onPick: (String) -> Unit) {
    var open by remember { mutableStateOf(false) }
    androidx.compose.foundation.layout.Box {
        OutlinedTextField(
            value, {}, Modifier.fillMaxWidth(), readOnly = true,
            label = { Text(label) },
            trailingIcon = { Icon(Icons.Default.ArrowDropDown, null) },
            supportingText = help.takeIf { it.isNotBlank() }?.let { { Text(it) } },
        )
        // Over the field, so a tap anywhere on it opens the choices.
        androidx.compose.foundation.layout.Box(Modifier.matchParentSize().clickable { open = true })
        androidx.compose.material3.DropdownMenu(open, { open = false }) {
            choices.forEach { c -> DropdownMenuItem(text = { Text(c) }, onClick = { open = false; onPick(c) }) }
        }
    }
}
