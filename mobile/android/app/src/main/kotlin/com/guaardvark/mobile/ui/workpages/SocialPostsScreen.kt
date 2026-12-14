package com.guaardvark.mobile.ui.workpages

import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.Card
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ConnectionFullDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ProviderCapabilitiesDto
import com.guaardvark.mobile.net.ProviderSpecDto
import com.guaardvark.mobile.net.SocialPublishDto
import com.guaardvark.mobile.notify.machineTimeMs
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/** The page's status filter; a value may name several statuses, comma separated. */
private val STATUS_FILTERS = listOf(
    "" to "social.posts.filters.all",
    "awaiting_approval" to "social.platformRules.status.awaitingApproval",
    "scheduled" to "social.platformRules.status.scheduled",
    "queued,processing" to "social.platformRules.status.processing",
    "posted" to "social.platformRules.status.posted",
    "failed" to "social.platformRules.status.failed",
    "deleted" to "social.platformRules.status.deleted",
    "rejected,cancelled" to "social.posts.filters.rejectedOrCancelled",
)
private val CANCELLABLE = setOf("awaiting_approval", "queued", "scheduled")
private val POST_TONE = mapOf(
    "awaiting_approval" to "warn", "scheduled" to "info", "queued" to "info", "processing" to "info",
    "posted" to "ok", "failed" to "error",
)

data class SocialPostsUiState(
    val connections: List<ConnectionFullDto> = emptyList(),
    val specs: Map<String, ProviderSpecDto> = emptyMap(),
    val records: List<SocialPublishDto> = emptyList(),
    val connectionFilter: Int? = null,
    val statusFilter: String = "",
    val loading: Boolean = true,
    val error: GxError? = null,
    val message: Msg? = null,
    val busyId: Int? = null,
    val deleting: SocialPublishDto? = null,
) {
    /** Scheduled posts first, soonest first; then everything else, newest first. */
    val rows: List<SocialPublishDto>
        get() = records.filter { it.status == "scheduled" }.sortedBy { it.scheduledAt.orEmpty() } + records.filter { it.status != "scheduled" }

    fun accountName(r: SocialPublishDto): String? = connections.firstOrNull { it.id == r.connectionId }?.let { it.displayName ?: it.handle ?: it.accountSlug }
}

/** deleteOnPlatform: shown for a posted or platform-held post on a provider that deletes; closed once its window passed. */
data class Removal(val show: Boolean, val ok: Boolean, val windowSeconds: Long? = null)

fun removalOf(r: SocialPublishDto, c: ProviderCapabilitiesDto?, now: Long = System.currentTimeMillis()): Removal {
    val held = r.status == "scheduled" && r.scheduledNatively
    if (c?.deletable != true || r.remoteId.isNullOrBlank() || !(r.status == "posted" || held)) return Removal(false, false)
    val w = c.deleteWindowSeconds
    if (w != null && w > 0 && r.postedAt != null && !held) {
        val posted = machineTimeMs(r.postedAt) ?: return Removal(true, true)
        if ((now - posted) / 1000 > w) return Removal(true, false, w)
    }
    return Removal(true, true)
}

/**
 * SocialPostsPage: every publish with its account, status, schedule, AI label and link, filtered
 * by account and status; cancel one that waits, delete on platform after the page's confirmation,
 * and review a waiting one on the Approvals screen.
 */
@HiltViewModel
class SocialPostsViewModel @Inject constructor(savedState: SavedStateHandle, store: MachineStore, connections: Connections) : MachineViewModel(store, connections) {
    private val _state = MutableStateFlow(SocialPostsUiState(connectionFilter = savedState.get<String>("connection")?.toIntOrNull()))
    val state: StateFlow<SocialPostsUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var loadJob: Job? = null

    init { refresh() }

    fun pull() = pulls.pull { refresh().join() }

    fun refresh(): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(loading = false) }; return@launch }
            val s = _state.value
            _state.update { it.copy(loading = true) }
            try {
                val (conns, specs, rows) = coroutineScope {
                    val conns = async { c.on(c.connections, "/api/connections") { list() }.connections.filter { it.family == "social" } }
                    val specs = async { c.on(c.connections, "/api/connections/providers") { providers() }.providers.filter { it.family == "social" } }
                    val rows = async { c.on(c.social, "/api/connections/publishes") { publishes(s.connectionFilter, s.statusFilter.ifEmpty { null }) }.publishes }
                    Triple(conns.await(), specs.await(), rows.await())
                }
                _state.update { it.copy(connections = conns, specs = specs.associateBy { sp -> sp.provider }, records = rows, loading = false, error = null) }
            } catch (e: GxError) {
                _state.update { it.copy(loading = false, error = e) }
            }
        }.also { loadJob = it }
    }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }
    fun setConnection(id: Int?) { _state.update { it.copy(connectionFilter = id) }; refresh() }
    fun setStatus(v: String) { _state.update { it.copy(statusFilter = v) }; refresh() }

    fun cancel(r: SocialPublishDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(busyId = r.id) }
        try {
            c.on(c.social, "/api/connections/publishes/${r.id}/cancel") { cancel(r.id) }
            _state.update { it.copy(message = Msg.of("social.posts.cancelled")) }
            refresh()
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(busyId = null) }
        }
    }

    /** The composer saved or queued a post: its message, and the list again. */
    fun published(m: Msg) { _state.update { it.copy(message = m) }; refresh() }

    fun askDelete(r: SocialPublishDto?) = _state.update { it.copy(deleting = r) }

    fun confirmDelete() = viewModelScope.launch {
        val r = _state.value.deleting ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(busyId = r.id, deleting = null) }
        try {
            val res = c.on(c.social, "/api/connections/publishes/${r.id}/delete-remote") { deleteRemote(r.id) }
            _state.update { it.copy(message = res.messageText()?.let { m -> Msg.raw(m) } ?: Msg.of("social.posts.deletedOnPlatform")) }
            refresh()
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(busyId = null) }
        }
    }
}

/** Where Social Posts leads: the accounts, the Approvals screen, the web UI for writing and editing a post. */
data class SocialPostsNav(
    val openAccounts: () -> Unit = {},
    val openApprovals: () -> Unit = {},
    val openWeb: (String) -> Unit = {},
    val addKey: (String) -> Unit = {},
)

/** SocialPostsPage on a phone: one card per publish. */
@Composable
fun SocialPostsScreen(nav: SocialPostsNav, vm: SocialPostsViewModel = hiltViewModel(), composer: SocialComposerViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val uri = LocalUriHandler.current
    RefreshBox(refreshing, { vm.pull() }, Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize().testTag("socialPosts"), contentPadding = PaddingValues(10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    FlowRow(verticalArrangement = Arrangement.Center) {
                        TextButton(onClick = nav.openAccounts) { Text(tr("social.posts.socialAccounts")) }
                        TextButton(onClick = nav.openApprovals) { Text(tr("social.posts.approvals")) }
                        TextButton(onClick = { composer.openNew(state.connections, state.specs) }, modifier = Modifier.testTag("newPost")) { Text(tr("social.posts.newPost")) }
                        IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("social.posts.refresh")) }
                    }
                    SelectField(
                        tr("social.posts.account"), state.connections, state.connections.firstOrNull { it.id == state.connectionFilter },
                        { c -> (state.specs[c.provider]?.label ?: c.provider) + " · " + (c.displayName ?: c.handle ?: c.accountSlug) },
                        { c -> vm.setConnection(c?.id) }, tr("social.posts.allAccounts"),
                    )
                    Text(tr("social.posts.status"), style = MaterialTheme.typography.labelMedium)
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        STATUS_FILTERS.forEach { (v, k) -> FilterChip(state.statusFilter == v, { vm.setStatus(v) }, label = { Text(tr(k)) }) }
                    }
                }
            }
            item { PageFeedback(state.message, state.error, vm::dismiss, { machine?.id?.let(nav.addKey) }) }
            when {
                state.loading && !refreshing && state.records.isEmpty() -> item { LoadingRow() }
                !state.loading && state.records.isEmpty() && state.error == null -> item {
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(tr("social.posts.emptyTitle"), style = MaterialTheme.typography.titleMedium)
                            Text(tr("social.posts.emptyBody"), style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
                else -> items(state.rows, key = { it.id }) { r ->
                    val spec = state.specs[r.platform]
                    val platform = spec?.label ?: r.platform
                    val removal = removalOf(r, spec?.capabilities)
                    val disclosure = spec?.capabilities?.aiDisclosure
                    Card(Modifier.fillMaxWidth().testTag("publish-${r.id}")) {
                        Column(Modifier.padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 2.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(state.accountName(r) ?: tr("social.posts.removedAccount"), style = MaterialTheme.typography.titleSmall)
                                    Text(platform, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                                Pill(SocialRules.status(r.asPublish(), platform, r.scheduledNatively), POST_TONE[r.status] ?: "neutral")
                            }
                            r.title?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold) }
                            Text(
                                r.body?.takeIf { it.isNotBlank() } ?: if (r.mediaRefs.isNotEmpty()) tr("social.posts.mediaItems", "count" to r.mediaRefs.size) else tr("social.posts.noText"),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 3, overflow = TextOverflow.Ellipsis,
                            )
                            r.errorMessage?.takeIf { it.isNotBlank() }?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall, color = if (r.status == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                r.scheduledAt?.let {
                                    Text("${tr("social.posts.columns.scheduled")}: ${localShortTime(it)} " +
                                        if (r.scheduledNatively) tr("social.posts.byPlatform", "platform" to platform) else tr("social.posts.byGuaardvark"),
                                        style = MaterialTheme.typography.labelSmall)
                                }
                                r.postedAt?.let { Text("${tr("social.posts.columns.posted")}: ${localShortTime(it)}", style = MaterialTheme.typography.labelSmall) }
                                Text("${tr("social.posts.columns.aiLabel")}: " + if (r.aiDisclosure) tr("social.posts.yes") else tr("social.posts.no"), style = MaterialTheme.typography.labelSmall)
                            }
                            if (r.aiDisclosure && disclosure != null) {
                                Text(
                                    if (disclosure.mechanism == "platform_flag") tr("social.posts.setAsFlag", "flag" to disclosure.flag) else tr("social.posts.lineInPost", "text" to disclosure.text),
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            FlowRow(verticalArrangement = Arrangement.Center) {
                                r.remoteUrl?.takeIf { it.isNotBlank() }?.let { url ->
                                    TextButton(onClick = { runCatching { uri.openUri(url) } }) { Text(tr("social.posts.openOn", "platform" to platform)) }
                                }
                                if (r.status == "awaiting_approval") {
                                    TextButton(onClick = { composer.openEdit(r, state.connections, state.specs) }) { Text(tr("social.posts.edit")) }
                                    TextButton(onClick = nav.openApprovals) { Text(tr("social.posts.review")) }
                                }
                                if (r.status in CANCELLABLE && !r.scheduledNatively) {
                                    TextButton(onClick = { vm.cancel(r) }, enabled = state.busyId != r.id) { Text(tr("social.posts.cancel")) }
                                }
                                if (removal.show) {
                                    TextButton(onClick = { vm.askDelete(r) }, enabled = removal.ok && state.busyId != r.id) {
                                        Text(tr("social.posts.deleteOnPlatform"), color = if (removal.ok) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
                                    }
                                }
                            }
                            if (removal.show && !removal.ok) {
                                Text(tr("social.platformRules.deleteWindowClosed", "window" to SocialRules.window(removal.windowSeconds)),
                                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                        }
                    }
                }
            }
        }
    }
    ComposerSheet(onDone = vm::published, vm = composer)
    state.deleting?.let { r ->
        val spec = state.specs[r.platform]
        ConfirmDialog(
            title = spec?.label?.let { tr("social.posts.deleteTitle", "platform" to it) } ?: tr("social.posts.deleteTitleUnknown"),
            text = (if (r.status == "scheduled") tr("social.posts.deleteScheduled") else tr("social.posts.deletePosted")) + "\n\n" +
                "${tr("social.posts.factAccount")}: ${state.accountName(r) ?: tr("social.posts.removedAccount")}\n" +
                (if (r.status == "scheduled") "${tr("social.posts.factScheduled")}: ${r.scheduledAt?.let(::localShortTime) ?: "—"}" else "${tr("social.posts.factPosted")}: ${r.postedAt?.let(::localShortTime) ?: "—"}") +
                "\n${tr("social.posts.factText")}: ${(r.title ?: r.body ?: "").take(120).ifEmpty { tr("social.posts.noText") }}",
            confirmLabel = tr("social.posts.deleteOnPlatform"),
            onConfirm = { vm.confirmDelete() }, onDismiss = { vm.askDelete(null) },
        )
    }
}
