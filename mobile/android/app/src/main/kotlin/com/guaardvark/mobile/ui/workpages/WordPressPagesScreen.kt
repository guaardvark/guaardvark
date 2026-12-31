package com.guaardvark.mobile.ui.workpages

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.text.HtmlCompat
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.WordPressSiteDto
import com.guaardvark.mobile.net.WpPageDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.sideScroll
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

data class WpPullForm(val postType: String = "post", val maxPages: String = "", val pulling: Boolean = false)

data class WordPressPagesUiState(
    val sites: List<WordPressSiteDto> = emptyList(),
    val siteId: Int? = null,
    val pages: List<WpPageDto> = emptyList(),
    val pullFilter: String = "all",
    val processFilter: String = "all",
    val loading: Boolean = true,
    val processing: Boolean = false,
    val error: GxError? = null,
    val message: Msg? = null,
    val pull: WpPullForm? = null,
    val openPageId: Int? = null,
) {
    /** Pulled and not yet processed: what Queue Processing sends. */
    val pending: List<WpPageDto> get() = pages.filter { it.pullStatus == "pulled" && it.processStatus == "pending" }
    val completed: Int get() = pages.count { it.processStatus == "completed" || it.processStatus == "approved" }
    val openPage: WpPageDto? get() = openPageId?.let { id -> pages.firstOrNull { it.id == id } }
}

/**
 * WordPressPagesPage: a site's pulled pages with the pull and process filters, Pull Pages,
 * Process Now, Queue Processing and Process Queue, and a page's original and improved title,
 * content, excerpt, SEO and metadata. While an open page is processing it re-reads every 3 s,
 * as the page's dialog does.
 */
@HiltViewModel
class WordPressPagesViewModel @Inject constructor(
    savedState: SavedStateHandle,
    store: MachineStore,
    connections: Connections,
) : MachineViewModel(store, connections) {
    private val askedSite: Int? = savedState.get<String>("site")?.toIntOrNull()
    private val _state = MutableStateFlow(WordPressPagesUiState())
    val state: StateFlow<WordPressPagesUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var loadJob: Job? = null
    private var followJob: Job? = null

    init { refresh() }

    fun pull() = pulls.pull { refresh().join() }

    /** fetchSites, then fetchPages for the site asked for, the one chosen, or the first. */
    fun refresh(): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(loading = false) }; return@launch }
            _state.update { it.copy(loading = true) }
            try {
                val sites = c.on(c.wordpress, "/api/wordpress/sites") { sites() }.data.orEmpty()
                val current = _state.value.siteId ?: askedSite
                val site = sites.firstOrNull { it.id == current }?.id ?: sites.firstOrNull()?.id
                _state.update { it.copy(sites = sites, siteId = site, error = null) }
                loadPages(c)
            } catch (e: GxError) {
                _state.update { it.copy(loading = false, error = e) }
            }
        }.also { loadJob = it }
    }

    private suspend fun loadPages(c: GxClient) {
        val s = _state.value
        val site = s.siteId ?: run { _state.update { it.copy(pages = emptyList(), loading = false) }; return }
        _state.update { it.copy(loading = true) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/pages") {
                pages(site, s.processFilter.takeIf { it != "all" }, s.pullFilter.takeIf { it != "all" })
            }
            if (r.success) _state.update { it.copy(pages = r.data?.pages.orEmpty(), loading = false) }
            else _state.update { it.copy(loading = false, message = r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.pages.fetchFailed", error = true)) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        }
    }

    private fun reloadPages(after: Long = 0) = viewModelScope.launch {
        if (after > 0) delay(after)
        val c = client() ?: return@launch
        loadPages(c)
    }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }
    fun selectSite(id: Int) { _state.update { it.copy(siteId = id, pages = emptyList(), openPageId = null) }; reloadPages() }
    fun setPullFilter(f: String) { _state.update { it.copy(pullFilter = f) }; reloadPages() }
    fun setProcessFilter(f: String) { _state.update { it.copy(processFilter = f) }; reloadPages() }

    fun openPull(open: Boolean) = _state.update { it.copy(pull = if (open) WpPullForm() else null) }
    fun updatePull(f: WpPullForm) = _state.update { it.copy(pull = f) }

    /** handlePull: {site_id, post_type, max_pages}, then the list half a second later. */
    fun pullPages() = viewModelScope.launch {
        val f = _state.value.pull ?: return@launch
        val site = _state.value.siteId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(pull = f.copy(pulling = true)) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/pull/list") {
                pull(buildJsonObject {
                    put("site_id", site)
                    put("post_type", f.postType)
                    f.maxPages.toIntOrNull()?.let { put("max_pages", it) }
                })
            }
            _state.update {
                it.copy(message = if (r.success) Msg.of("wordpress.pages.pulled", "count" to (r.data?.totalPulled ?: 0))
                else r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.pages.pullFailed", error = true))
            }
            if (r.success) reloadPages(500)
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(pull = null) }
        }
    }

    /** handleProcessPage with the page's process type, "full". */
    fun process(page: WpPageDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(processing = true) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/process/page/${page.id}") { process(page.id, buildJsonObject { put("type", "full") }) }
            _state.update {
                it.copy(message = if (r.success) Msg.of("wordpress.pages.processStarted")
                else r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.pages.processFailed", error = true))
            }
            if (r.success) reloadPages(2000)
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(processing = false) }
        }
    }

    /** handleQueueProcessing: every pulled page still pending. */
    fun queue() = viewModelScope.launch {
        val site = _state.value.siteId ?: return@launch
        val ids = _state.value.pending.map { it.id }
        if (ids.isEmpty()) { _state.update { it.copy(message = Msg.of("wordpress.pages.nonePending")) }; return@launch }
        val c = client() ?: return@launch
        _state.update { it.copy(processing = true) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/process/queue") {
                queue(buildJsonObject { put("page_ids", JsonArray(ids.map { JsonPrimitive(it) })); put("type", "full"); put("site_id", site) })
            }
            _state.update {
                it.copy(message = if (r.success) Msg.of("wordpress.pages.queued", "count" to (r.data?.queued ?: ids.size))
                else r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.pages.queueFailed", error = true))
            }
            if (r.success) reloadPages(500)
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(processing = false) }
        }
    }

    /** handleExecuteQueue: up to 10 pages, answered when they are done. */
    fun executeQueue() = viewModelScope.launch {
        val site = _state.value.siteId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(processing = true) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/process/queue/execute") {
                executeQueue(buildJsonObject { put("site_id", site); put("type", "full"); put("max_pages", 10) })
            }
            _state.update {
                it.copy(message = if (r.success) Msg.of("wordpress.pages.processed", "succeeded" to (r.data?.succeeded ?: 0), "total" to (r.data?.total ?: 0))
                else r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.pages.executeFailed", error = true))
            }
            if (r.success) reloadPages(2000)
        } catch (e: GxError) {
            _state.update { it.copy(error = e as? GxError.Refused, message = if (e is GxError.Refused) null else Msg.raw(e.message ?: "", error = true)) }
        } finally {
            _state.update { it.copy(processing = false) }
        }
    }

    fun openPage(id: Int?) {
        _state.update { it.copy(openPageId = id) }
        followJob?.cancel()
        if (id != null) followJob = viewModelScope.launch {
            while (isActive) {
                delay(3000)
                val p = _state.value.openPage ?: break
                if (p.processStatus == "processing") { val c = client() ?: break; loadPages(c) }
            }
        }
    }
}

@Composable
private fun ProcessStatus(status: String?) {
    val s = status
    val label = if (s == null) tr("wordpress.pages.processStatus.none") else tr("wordpress.pages.processStatus.$s").takeIf { !it.startsWith("wordpress.") } ?: s
    val color = when (s) {
        "completed", "approved" -> MaterialTheme.colorScheme.primary
        "processing" -> MaterialTheme.colorScheme.tertiary
        "rejected" -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Text(label, style = MaterialTheme.typography.labelMedium, color = color)
}

/** WordPressPagesPage on a phone. */
@Composable
fun WordPressPagesScreen(onAddKey: (String) -> Unit, vm: WordPressPagesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    Column(Modifier.fillMaxSize().testTag("wordpressPages")) {
        if (state.processing) LinearProgressIndicator(Modifier.fillMaxWidth())
        RefreshBox(refreshing, { vm.pull() }, Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                item {
                    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(tr("wordpress.pages.title"), Modifier.weight(1f).padding(start = 8.dp), style = MaterialTheme.typography.titleMedium)
                            IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("wordpress.pages.refresh")) }
                        }
                        if (state.sites.isNotEmpty()) {
                            SelectField(tr("wordpress.pages.site"), state.sites, state.sites.firstOrNull { it.id == state.siteId }, { it.label },
                                { s -> s?.let { vm.selectSite(it.id) } })
                        }
                        Text(tr("wordpress.pages.pullStatusLabel"), style = MaterialTheme.typography.labelMedium)
                        Row(Modifier.sideScroll(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("all", "pulled", "pending", "error").forEach { f ->
                                FilterChip(state.pullFilter == f, { vm.setPullFilter(f) }, label = { Text(tr("wordpress.pages.filters.$f")) })
                            }
                        }
                        Text(tr("wordpress.pages.processStatusLabel"), style = MaterialTheme.typography.labelMedium)
                        Row(Modifier.sideScroll(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("all", "pending", "processing", "completed", "approved").forEach { f ->
                                FilterChip(state.processFilter == f, { vm.setProcessFilter(f) }, label = { Text(tr("wordpress.pages.filters.$f")) })
                            }
                        }
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Button(onClick = { vm.openPull(true) }, enabled = state.siteId != null && !state.processing) { Text(tr("wordpress.pages.pullPages")) }
                            OutlinedButton(onClick = { vm.queue() }, enabled = state.siteId != null && !state.processing && state.pending.isNotEmpty()) {
                                Text(tr("wordpress.pages.queueProcessing", "count" to state.pending.size))
                            }
                            OutlinedButton(onClick = { vm.executeQueue() }, enabled = state.siteId != null && !state.processing) { Text(tr("wordpress.pages.processQueue")) }
                        }
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Text(tr("wordpress.pages.statTotal", "count" to state.pages.size), style = MaterialTheme.typography.labelMedium)
                            Text(tr("wordpress.pages.statPending", "count" to state.pending.size), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.tertiary)
                            Text(tr("wordpress.pages.statCompleted", "count" to state.completed), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
                        }
                    }
                }
                item { PageFeedback(state.message, state.error, vm::dismiss, { machine?.id?.let(onAddKey) }) }
                when {
                    state.loading && !refreshing && state.pages.isEmpty() -> item { LoadingRow(tr("wordpress.pages.loading")) }
                    state.pages.isEmpty() && state.error == null -> item {
                        Card(Modifier.fillMaxWidth(), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainer)) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(tr("wordpress.pages.emptyTitle"), style = MaterialTheme.typography.titleMedium)
                                Text(if (state.siteId != null) tr("wordpress.pages.emptyPull") else tr("wordpress.pages.emptySelect"))
                                if (state.siteId != null) Button(onClick = { vm.openPull(true) }) { Text(tr("wordpress.pages.pullPages")) }
                            }
                        }
                    }
                    else -> items(state.pages, key = { it.id }) { p ->
                        Card(Modifier.fillMaxWidth().clickable { vm.openPage(p.id) }.testTag("wpPage-${p.id}")) {
                            Column(Modifier.padding(start = 14.dp, end = 6.dp, top = 10.dp, bottom = 2.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(p.title?.let(::plainText)?.takeIf { it.isNotBlank() } ?: tr("wordpress.pages.untitled"), style = MaterialTheme.typography.titleSmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                p.slug?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis) }
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalArrangement = Arrangement.Center) {
                                    p.postType?.let { Text(it, style = MaterialTheme.typography.labelMedium) }
                                    p.pullStatus?.let { s -> Text(tr("wordpress.pages.pullStatus.$s").takeIf { !it.startsWith("wordpress.") } ?: s, style = MaterialTheme.typography.labelMedium,
                                        color = if (s == "error") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant) }
                                    ProcessStatus(p.processStatus)
                                    Text("${tr("wordpress.pages.columns.hasImprovements")}: ${if (p.hasImprovements) tr("wordpress.pages.yes") else tr("wordpress.pages.no")}", style = MaterialTheme.typography.labelMedium)
                                }
                                Row {
                                    TextButton(onClick = { vm.openPage(p.id) }) { Text(tr("wordpress.pages.viewDetails")) }
                                    if (p.pullStatus == "pulled" && p.processStatus == "pending") {
                                        TextButton(onClick = { vm.process(p) }, enabled = !state.processing) { Text(tr("wordpress.pages.processNow")) }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    state.pull?.let { f ->
        AlertDialog(
            onDismissRequest = { if (!f.pulling) vm.openPull(false) },
            title = { Text(tr("wordpress.pages.pullTitle")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(tr("wordpress.pages.postType"), style = MaterialTheme.typography.labelLarge)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf("post" to "postTypePosts", "page" to "postTypePages").forEach { (v, k) ->
                            FilterChip(f.postType == v, { vm.updatePull(f.copy(postType = v)) }, label = { Text(tr("wordpress.pages.$k")) }, enabled = !f.pulling)
                        }
                    }
                    OutlinedTextField(
                        f.maxPages, { v -> vm.updatePull(f.copy(maxPages = v.filter(Char::isDigit))) }, Modifier.fillMaxWidth(),
                        label = { Text(tr("wordpress.pages.maxPages")) }, supportingText = { Text(tr("wordpress.pages.maxPagesHelp")) },
                        singleLine = true, enabled = !f.pulling, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                    )
                }
            },
            confirmButton = { Button(onClick = { vm.pullPages() }, enabled = !f.pulling) { Text(if (f.pulling) tr("wordpress.pages.pulling") else tr("wordpress.pages.pullPages")) } },
            dismissButton = { TextButton(onClick = { vm.openPull(false) }, enabled = !f.pulling) { Text(tr("wordpress.pages.cancel")) } },
        )
    }
    state.openPage?.let { p -> WpPageSheet(p, state.processing, vm) }
}

/** HTML from WordPress as plain text: the phone shows it, it never runs it. */
fun plainText(html: String): String = HtmlCompat.fromHtml(html, HtmlCompat.FROM_HTML_MODE_COMPACT).toString().trim()

@Composable
private fun Labeled(key: String, vararg args: Pair<String, Any?>) {
    val text = tr(key, *args)
    val i = text.indexOf("</bold>")
    if (i < 0) { Text(stripTags(text), style = MaterialTheme.typography.bodyMedium); return }
    Row {
        Text(stripTags(text.substring(0, i)), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
        Text(text.substring(i + 7), style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun Compare(originalKey: String, original: String?, improvedKey: String, improved: String?) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(tr(originalKey), style = MaterialTheme.typography.titleSmall)
        SelectionContainer { Text(original?.takeIf { it.isNotBlank() } ?: tr("wordpress.pages.notAvailable"), style = MaterialTheme.typography.bodyMedium) }
        HorizontalDivider()
        Text(tr(improvedKey), style = MaterialTheme.typography.titleSmall, color = MaterialTheme.colorScheme.primary)
        SelectionContainer {
            Text(improved?.takeIf { it.isNotBlank() } ?: tr("wordpress.pages.notProcessed"), style = MaterialTheme.typography.bodyMedium,
                color = if (improved.isNullOrBlank()) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface)
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WpPageSheet(p: WpPageDto, processing: Boolean, vm: WordPressPagesViewModel) {
    var tab by remember(p.id) { mutableIntStateOf(0) }
    val na = tr("wordpress.pages.notAvailable")
    ModalBottomSheet(onDismissRequest = { vm.openPage(null) }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 8.dp).testTag("wpPageSheet")) {
            Row(Modifier.padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(tr("wordpress.pages.detailsTitle"), Modifier.weight(1f), style = MaterialTheme.typography.titleLarge)
                ProcessStatus(p.processStatus)
            }
            if (p.processStatus == "processing") {
                Text(tr("wordpress.pages.processingInProgress"), Modifier.padding(horizontal = 20.dp), color = MaterialTheme.colorScheme.tertiary)
                LinearProgressIndicator(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp))
            }
            val strip = rememberScrollState()
            PrimaryScrollableTabRow(selectedTabIndex = tab, modifier = Modifier.edgeFade(strip), scrollState = strip, edgePadding = 12.dp) {
                listOf("title", "content", "excerpt", "seo", "metadata").forEachIndexed { i, k ->
                    Tab(tab == i, { tab = i }, text = { Text(tr("wordpress.pages.tabs.$k")) })
                }
            }
            Column(Modifier.weight(1f, fill = false).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                when (tab) {
                    0 -> Compare("wordpress.pages.originalTitle", p.title?.let(::plainText), "wordpress.pages.improvedTitle", p.improvedTitle?.let(::plainText))
                    1 -> Compare("wordpress.pages.originalContent", p.content?.let(::plainText)?.take(30_000), "wordpress.pages.improvedContent", p.improvedContent?.let(::plainText)?.take(30_000))
                    2 -> Compare("wordpress.pages.originalExcerpt", p.excerpt?.let(::plainText), "wordpress.pages.improvedExcerpt", p.improvedExcerpt?.let(::plainText))
                    3 -> {
                        Text(tr("wordpress.pages.seoMetadata"), style = MaterialTheme.typography.titleSmall)
                        Labeled("wordpress.pages.metaTitle", "title" to (p.improvedMetaTitle ?: p.title?.let(::plainText) ?: na))
                        Labeled("wordpress.pages.metaDescription", "description" to (p.improvedMetaDescription ?: p.excerpt?.let(::plainText) ?: na))
                        p.improvedSchema?.let { schema ->
                            Labeled("wordpress.pages.schemaMarkup")
                            val text = (schema as? JsonPrimitive)?.content?.let { s -> runCatching { prettyJson(s) }.getOrDefault(s) } ?: prettyJson(schema.toString())
                            SelectionContainer { Text(text, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall) }
                        }
                    }
                    else -> {
                        Text(tr("wordpress.pages.pageMetadata"), style = MaterialTheme.typography.titleSmall)
                        Labeled("wordpress.pages.postId", "id" to p.postId)
                        Labeled("wordpress.pages.postTypeValue", "type" to p.postType)
                        Labeled("wordpress.pages.slug", "slug" to (p.slug ?: na))
                        Labeled("wordpress.pages.status", "status" to p.status)
                        Labeled("wordpress.pages.author", "author" to (p.authorName ?: na))
                        p.date?.let { Labeled("wordpress.pages.published", "date" to localShortTime(it)) }
                        p.modified?.let { Labeled("wordpress.pages.modified", "date" to localShortTime(it)) }
                        p.pulledAt?.let { Labeled("wordpress.pages.pulledAt", "date" to localShortTime(it)) }
                        p.processedAt?.let { Labeled("wordpress.pages.processedAt", "date" to localShortTime(it)) }
                        p.improvementSummary?.takeIf { it.isNotBlank() }?.let {
                            HorizontalDivider()
                            Text(tr("wordpress.pages.improvementSummary"), style = MaterialTheme.typography.titleSmall)
                            Text(it, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
                TextButton(onClick = { vm.openPage(null) }) { Text(tr("wordpress.pages.close")) }
                TextButton(onClick = { vm.pull() }) { Text(tr("wordpress.pages.refresh")) }
                if (p.pullStatus == "pulled" && p.processStatus == "pending") {
                    Button(onClick = { vm.process(p); vm.openPage(null) }, enabled = !processing) { Text(tr("wordpress.pages.processNow")) }
                }
            }
        }
    }
}

private fun prettyJson(s: String): String = runCatching {
    val el = com.guaardvark.mobile.net.GxJson.parseToJsonElement(s)
    kotlinx.serialization.json.Json { prettyPrint = true }.encodeToString(kotlinx.serialization.json.JsonElement.serializer(), el)
}.getOrDefault(s)
