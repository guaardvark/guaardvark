package com.guaardvark.mobile.ui.workpages

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ConnectionFullDto
import com.guaardvark.mobile.net.ConnectionUsageDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProviderSpecDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.system.ConnNotice
import com.guaardvark.mobile.ui.system.ConnectionEditorSheet
import com.guaardvark.mobile.ui.system.ConnectionsViewModel
import com.guaardvark.mobile.notify.machineTimeMs
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import javax.inject.Inject

/** What SocialAccountsPage adds to the Connections data: each account's publish history and rate-limit use. */
@HiltViewModel
class SocialUsageViewModel @Inject constructor(store: MachineStore, connections: Connections) : MachineViewModel(store, connections) {
    private val _usage = MutableStateFlow<Map<String, ConnectionUsageDto>>(emptyMap())
    val usage: StateFlow<Map<String, ConnectionUsageDto>> = _usage.asStateFlow()
    val pulls = PullRefresh(viewModelScope)

    fun load() = viewModelScope.launch {
        val c = client() ?: return@launch
        runCatching { c.on(c.connections, "/api/connections/usage") { usage("social") }.usage }.getOrNull()?.let { _usage.value = it }
    }
}

/** A small colored label, as the web UI's StatusPill. */
@Composable
fun Pill(text: String, tone: String = "neutral") {
    val c = MaterialTheme.colorScheme
    val (bg, fg) = when (tone) {
        "ok" -> c.primaryContainer to c.onPrimaryContainer
        "warn" -> c.tertiaryContainer to c.onTertiaryContainer
        "error" -> c.errorContainer to c.onErrorContainer
        "info" -> c.secondaryContainer to c.onSecondaryContainer
        else -> c.surfaceContainerHigh to c.onSurfaceVariant
    }
    Card(colors = CardDefaults.cardColors(containerColor = bg)) {
        Text(text, Modifier.padding(horizontal = 8.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall, color = fg)
    }
}

private val STATUS_TONE = mapOf("connected" to "ok", "error" to "error", "expired" to "warn", "disabled" to "neutral", "unconfigured" to "neutral")

/** SocialAccountsPage on a phone: one panel per social platform with its accounts and rules. */
@Composable
fun SocialAccountsScreen(
    onAddKey: (String) -> Unit,
    onOpenPosts: (Int?) -> Unit,
    onOpenApprovals: () -> Unit,
    onOpenConnections: () -> Unit,
    vm: ConnectionsViewModel = hiltViewModel(),
    usageVm: SocialUsageViewModel = hiltViewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val usage by usageVm.usage.collectAsStateWithLifecycle()
    val refreshing by usageVm.pulls.refreshing.collectAsStateWithLifecycle()
    LaunchedEffect(Unit) { vm.refresh(); usageVm.load() }
    val reload = { usageVm.pulls.pull { vm.refresh().join(); usageVm.load().join() }; Unit }
    var removing by remember { mutableStateOf<ConnectionFullDto?>(null) }
    var rulesOpen by rememberSaveable { mutableStateOf(setOf<String>()) }
    val specs = state.providers.filter { it.family == "social" }
    val social = state.connections.filter { it.family == "social" }
    val addKey = { state.machine?.let { onAddKey(it.id) }; Unit }
    // A test or edit changes the account's history line too.
    LaunchedEffect(state.connections) { usageVm.load() }

    RefreshBox(refreshing, reload, Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize().testTag("socialAccounts"), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                FlowRow(verticalArrangement = Arrangement.Center) {
                    TextButton(onClick = { onOpenPosts(null) }) { Text(tr("social.accounts.socialPosts")) }
                    TextButton(onClick = onOpenApprovals) { Text(tr("social.accounts.approvals")) }
                    TextButton(onClick = onOpenConnections) { Text(tr("social.accounts.connections")) }
                    IconButton(onClick = reload) { Icon(Icons.Default.Refresh, tr("social.accounts.refresh")) }
                }
            }
            state.notice?.let { n -> item { SocialNotice(n, vm::clearNotice) } }
            state.error?.let { e -> item { if (e is GxError.Refused) RefusalNotice(e, addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error) } }
            state.settings?.let { s ->
                if (s.postingStopped) item {
                    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                        Text((s.postingStopReason ?: tr("social.accounts.postingStopped")) + " " + tr("social.accounts.queuedHeld"),
                            Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onErrorContainer)
                    }
                }
                item {
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(tr("social.accounts.publishingTitle"), style = MaterialTheme.typography.titleMedium)
                            Text(tr("social.accounts.publishingDescription"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Text(tr("social.accounts.publishingHelp"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(tr("social.accounts.publishingSwitch"), Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
                                Switch(s.publishEnabled, vm::setPublishEnabled, Modifier.testTag("socialPublishing"))
                            }
                            Text(tr("social.accounts.approvalNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
            if (state.loading && specs.isEmpty()) item { LoadingRow(tr("social.accounts.loading")) }
            items(specs, key = { it.provider }) { spec ->
                val accounts = social.filter { it.provider == spec.provider }
                val open = spec.provider in rulesOpen
                Card(Modifier.fillMaxWidth().testTag("platform-${spec.provider}")) {
                    Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(spec.label, style = MaterialTheme.typography.titleMedium)
                        Text(if (accounts.isNotEmpty()) tr("social.accounts.accountCount", "count" to accounts.size) else tr("social.accounts.notConnected"),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Row {
                            TextButton(onClick = { rulesOpen = if (open) rulesOpen - spec.provider else rulesOpen + spec.provider }) {
                                Text(if (open) tr("social.accounts.hideRules") else tr("social.accounts.showRules"))
                            }
                            TextButton(onClick = { vm.openNew(spec) }) { Text(if (accounts.isNotEmpty()) tr("social.accounts.addAnother") else tr("social.accounts.connect")) }
                        }
                        accounts.forEachIndexed { i, conn ->
                            if (i > 0) HorizontalDivider()
                            AccountBlock(conn, spec, usage[conn.id.toString()], testing = state.testingId == conn.id,
                                onTest = { vm.test(conn) }, onEdit = { vm.openEdit(conn) }, onPosts = { onOpenPosts(conn.id) }, onRemove = { removing = conn })
                        }
                        if (accounts.isEmpty() && spec.setupHelp.isNotBlank()) Text(spec.setupHelp, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (open) RulesBlock(spec)
                    }
                }
            }
            items(social.filter { c -> specs.none { it.provider == c.provider } }, key = { "missing-${it.id}" }) { conn ->
                Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer)) {
                    Text(tr("social.accounts.providerMissing", "name" to (conn.displayName ?: conn.provider), "provider" to conn.provider),
                        Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onTertiaryContainer)
                }
            }
            if (state.environment.isNotEmpty()) item {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text(tr("social.accounts.environment"), style = MaterialTheme.typography.titleSmall)
                    Text(tr("social.accounts.environmentNote"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        state.environment.forEach { Pill("${it.envKey} · ${it.hint}") }
                    }
                }
            }
            state.storeHealth?.let { h ->
                item {
                    Text(
                        tr("social.accounts.storedOutside", "state" to (if (h.encrypted) tr("social.accounts.encrypted") else tr("social.accounts.unencrypted"))) +
                            " · " + tr("social.accounts.credentialCount", "count" to h.recordCount) + (h.path?.let { " · $it" } ?: "") + (h.modeText?.let { " ($it)" } ?: ""),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }
    }

    removing?.let { conn ->
        ConfirmDialog(
            title = tr("social.accounts.removeTitle"),
            text = tr("social.accounts.removeDescription") + "\n\n" +
                "${tr("social.accounts.factAccount")}: ${conn.displayName ?: conn.handle ?: conn.accountSlug}\n" +
                "${tr("social.accounts.factPlatform")}: ${conn.provider}\n\n" + tr("social.accounts.removeKeeps"),
            confirmLabel = tr("social.accounts.removeConfirm"),
            onConfirm = { removing = null; vm.remove(conn) }, onDismiss = { removing = null },
        )
    }
    state.editor?.let { ed -> ConnectionEditorSheet(ed, vm, vm.redirectPreview().orEmpty()) }
}

@Composable
private fun SocialNotice(n: ConnNotice, onDismiss: () -> Unit) {
    val key = if (n.key == "connections.page.removed") "social.accounts.removed" else n.key
    val text = n.text ?: key?.let { tr(it, *n.args.toList().toTypedArray()) } ?: n.cause?.let { errorText(it) } ?: return
    Card(Modifier.fillMaxWidth()) {
        Row(Modifier.padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(text, Modifier.weight(1f).padding(vertical = 8.dp), color = if (n.error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            TextButton(onClick = onDismiss) { Text(tr("common.dismiss")) }
        }
    }
}

@Composable
private fun AccountBlock(
    conn: ConnectionFullDto, spec: ProviderSpecDto, stats: ConnectionUsageDto?, testing: Boolean,
    onTest: () -> Unit, onEdit: () -> Unit, onPosts: () -> Unit, onRemove: () -> Unit,
) {
    val never = tr("social.accounts.never")
    Column(Modifier.fillMaxWidth().testTag("account-${conn.id}"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.Center) {
            Text(conn.displayName ?: conn.handle ?: conn.accountSlug, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.SemiBold)
            conn.handle?.takeIf { it.isNotBlank() && it != conn.displayName }?.let { h -> Text(h, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
            val key = "social.accounts.status.${conn.status}"
            Pill(tr(key).takeIf { it != key } ?: conn.status, STATUS_TONE[conn.status] ?: "neutral")
        }
        Text(
            if (conn.hasCredentials) "${conn.authKind.orEmpty().replaceFirst("_", " ")} · ${conn.credentialHint.orEmpty()}" else tr("social.accounts.noCredentials"),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        val s = stats ?: ConnectionUsageDto()
        Text(
            tr("social.accounts.usage", "count" to s.posts, "when" to (s.lastPostedAt?.let(::localShortTime) ?: never)) +
                if (s.scheduled > 0) " · " + tr("social.accounts.scheduledCount", "count" to s.scheduled) else "",
            style = MaterialTheme.typography.bodySmall,
        )
        if (s.rateLimits.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            s.rateLimits.forEach { l ->
                val used = l.used ?: 0
                Pill(tr("social.accounts.rateUsage", "used" to used, "posts" to l.posts, "window" to (l.window ?: SocialRules.window(l.windowSeconds))),
                    if (used >= l.posts) "error" else if (used >= l.posts * 0.8) "warn" else "ok")
            }
        }
        conn.tokenExpiresAt?.let { at ->
            val past = (machineTimeMs(at) ?: Long.MAX_VALUE) < System.currentTimeMillis()
            Text(if (past) tr("social.accounts.authExpired", "when" to localShortTime(at)) else tr("social.accounts.authLasts", "when" to localShortTime(at)),
                style = MaterialTheme.typography.bodySmall, color = if (past) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
        }
        spec.capabilities.botLabel?.takeIf { it.kind != "none" }?.let { label ->
            if (label.kind == "automatic") Text(label.how, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            else {
                if (label.readable) {
                    val set = (conn.config["bot_label_set"] as? JsonPrimitive)?.booleanOrNull
                    Pill(when (set) { true -> tr("social.accounts.botLabelSet"); false -> tr("social.accounts.botLabelNotSet"); null -> tr("social.accounts.botLabelUnread") },
                        when (set) { true -> "ok"; false -> "warn"; null -> "neutral" })
                    if (set == null) Text(tr("social.accounts.botLabelTooltip"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Text(label.how, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        spec.capabilities.publicOptIn?.takeIf { conn.publicOptIn?.on == true }?.let { optIn ->
            Pill(tr("social.accounts.publicOn", "label" to optIn.label), "warn")
            Text(
                if (conn.publicOptIn?.source == "setting") tr("social.accounts.publicOnSetting", "setting" to optIn.legacySetting) else tr("social.accounts.publicOnAccount"),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (spec.postsToOwnedChannel && conn.postsWithoutApproval) {
            Pill(tr("social.accounts.withoutApproval"), "warn")
            Text(tr("social.accounts.withoutApprovalTooltip"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        conn.errorMessage?.takeIf { it.isNotBlank() }?.let {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Text(it, Modifier.padding(10.dp), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodySmall)
            }
        }
        FlowRow {
            TextButton(onClick = onTest, enabled = !testing) { Text(if (testing) "…" else tr("social.accounts.test")) }
            TextButton(onClick = onEdit) { Text(tr("social.accounts.edit")) }
            TextButton(onClick = onPosts) { Text(tr("social.accounts.posts")) }
            TextButton(onClick = onRemove) { Text(tr("social.accounts.remove"), color = MaterialTheme.colorScheme.error) }
        }
    }
}

@Composable
private fun RulesBlock(spec: ProviderSpecDto) {
    val c = spec.capabilities
    val uri = LocalUriHandler.current
    val hint = MaterialTheme.colorScheme.onSurfaceVariant
    @Composable
    fun line(text: String, source: String?) {
        Column {
            Text(text, style = MaterialTheme.typography.bodySmall, color = hint)
            if (!source.isNullOrBlank()) TextButton(onClick = { runCatching { uri.openUri(source) } }) { Text(tr("social.accounts.source"), style = MaterialTheme.typography.labelSmall) }
        }
    }
    Column(Modifier.padding(top = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        c.rateLimits.forEach { line(tr("social.accounts.rules.rateLimit", "rule" to SocialRules.rateLimit(it)), it.source) }
        c.aiDisclosure?.let { line(tr("social.accounts.rules.aiDisclosure", "rule" to SocialRules.disclosure(it)), it.source) }
        c.botLabel?.let { l ->
            if (l.kind != "none") line(tr("social.accounts.rules.automationLabel", "how" to l.how), l.source)
            else line(tr("social.accounts.rules.automation", "how" to l.how), l.source)
        }
        line(tr("social.accounts.rules.scheduling", "rule" to SocialRules.scheduling(c)), c.nativeScheduling?.source)
        c.publicOptIn?.let { o ->
            Text(tr("social.accounts.rules.publicOptIn", "label" to o.label, "explanation" to o.explanation), style = MaterialTheme.typography.bodySmall, color = hint)
            o.sources.forEach { src -> TextButton(onClick = { runCatching { uri.openUri(src.url) } }) { Text(src.title, style = MaterialTheme.typography.labelSmall) } }
        }
        Text(tr("social.accounts.rules.delete", "rule" to SocialRules.delete(c)), style = MaterialTheme.typography.bodySmall, color = hint)
    }
}
