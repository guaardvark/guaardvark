package com.guaardvark.mobile.ui.workpages

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuAnchorType
import androidx.compose.material3.ExposedDropdownMenu
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Switch
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.IndexingStatusDto
import com.guaardvark.mobile.net.WebsiteDto
import com.guaardvark.mobile.net.WordPressSiteDto
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.common.SearchField
import com.guaardvark.mobile.ui.jobs.localShortTime

/** Where the Websites screens lead: a website's own screen, a site's WordPress pages, the key, the web UI. */
data class WebsitesNav(
    val openWebsite: (Int) -> Unit = {},
    val openWpPages: (Int) -> Unit = {},
    val addKey: (String) -> Unit = {},
    val openWeb: (String) -> Unit = {},
)

/** WebsiteStatusChip: pending and queued show nothing; the rest in the web UI's words and colors. */
@Composable
fun WebsiteStatus(status: String?) {
    val s = status?.lowercase() ?: return
    if (s == "pending" || s == "queued") return
    val key = "websites.status.$s"
    val label = tr(key).takeIf { it != key } ?: s.replaceFirstChar { it.uppercase() }
    val color = when (s) {
        "active", "online", "indexed" -> MaterialTheme.colorScheme.primary
        "error", "offline" -> MaterialTheme.colorScheme.error
        "crawling", "indexing" -> MaterialTheme.colorScheme.tertiary
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Text(label, style = MaterialTheme.typography.labelMedium, color = color)
}

/** WebsitesPage on a phone: one column of website cards and the page's dialogs as sheets. */
@Composable
fun WebsitesScreen(nav: WebsitesNav, vm: WebsitesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val addKey = { machine?.id?.let(nav.addKey); Unit }
    androidx.lifecycle.compose.LifecycleResumeEffect(Unit) { vm.refresh(); onPauseOrDispose { } }
    Box(Modifier.fillMaxSize().testTag("websites")) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                SearchField(state.search, vm::setSearch, tr("files.browser.search"), Modifier.weight(1f))
                IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
            }
            RefreshBox(refreshing, { vm.pull() }, Modifier.weight(1f)) {
                LazyColumn(
                    Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, top = 4.dp, bottom = 88.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    item { PageFeedback(state.message, state.error, vm::dismiss, addKey) }
                    when {
                        state.loading && !refreshing && state.websites.isEmpty() -> item { LoadingRow(tr("websites.list.loading")) }
                        !state.loading && state.websites.isEmpty() && state.error == null -> item { EmptyCard(tr("websites.list.empty")) }
                        else -> items(state.shown, key = { it.id }) { site ->
                            WebsiteCard(site, state.wpFor(site.id), crawling = site.id in state.crawling,
                                onOpen = { nav.openWebsite(site.id) }, onCrawl = { vm.crawl(site) }, onIndex = { vm.openIndexing(site) },
                                onEdit = { vm.edit(site) }, onDelete = { vm.askDelete(site) }, onPages = nav.openWpPages)
                        }
                    }
                    if (state.websites.isNotEmpty()) item {
                        Text(tr("websites.list.total", "total" to state.websites.size), Modifier.padding(8.dp), style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
        }
        ExtendedFloatingActionButton(
            onClick = { vm.edit(null) }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("addWebsite"),
            icon = { Icon(Icons.Default.Add, null) }, text = { Text(tr("websites.list.addWebsite")) },
        )
    }
    WebsiteSheets(state, vm)
}

/** The sheets and confirmations both Websites screens share. */
@Composable
fun WebsiteSheets(state: WebsitesUiState, vm: WebsitesViewModel) {
    state.form?.let { WebsiteFormSheet(it, state, vm) }
    state.indexing?.let { IndexingDialogSheet(it, vm) }
    state.confirmDelete?.let { site ->
        ConfirmDialog(
            text = tr("websites.list.deleteConfirm", "url" to site.url.ifEmpty { tr("websites.list.notAvailable") }, "id" to site.id),
            confirmLabel = tr("websites.list.menu.delete"), onConfirm = { vm.confirmDelete() }, onDismiss = { vm.askDelete(null) },
        )
    }
}

@Composable
private fun WebsiteCard(
    site: WebsiteDto, wp: WordPressSiteDto?, crawling: Boolean,
    onOpen: () -> Unit, onCrawl: () -> Unit, onIndex: () -> Unit, onEdit: () -> Unit, onDelete: () -> Unit, onPages: (Int) -> Unit,
) {
    val na = tr("websites.list.notAvailable")
    Card(Modifier.fillMaxWidth().clickable(onClick = onOpen).testTag("website-${site.id}")) {
        Column(Modifier.padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 2.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(site.url, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                WebsiteStatus(site.status)
            }
            Text(tr("websites.list.project", "name" to (site.project?.name ?: na)), style = MaterialTheme.typography.bodySmall)
            Text(tr("websites.list.sitemap", "sitemap" to (site.sitemap ?: na)), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(tr("websites.list.linkedDocs", "docs" to (site.documentCount ?: na)), style = MaterialTheme.typography.bodySmall)
            if (wp != null) AssistChip(onClick = { onPages(wp.id) }, label = { Text(tr("websites.list.wordPressConnected")) })
            Text(tr("websites.list.lastCrawled", "time" to (site.lastCrawled?.let(::localShortTime) ?: tr("websites.list.never"))),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                TextButton(onClick = onCrawl, enabled = !crawling) { Text(if (crawling) tr("websites.list.crawling") else tr("websites.list.crawl")) }
                TextButton(onClick = onIndex) { Text(tr("websites.list.index")) }
                if (wp != null) TextButton(onClick = { onPages(wp.id) }) { Text(tr("websites.list.managePages")) }
                TextButton(onClick = onEdit) { Text(tr("websites.list.menu.edit")) }
                TextButton(onClick = onDelete) { Text(tr("websites.list.menu.delete"), color = MaterialTheme.colorScheme.error) }
            }
        }
    }
}

/** A text field with the names to pick from below it, and a typed name kept as new (MUI's freeSolo Autocomplete). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PickOrTypeField(label: String, value: String, names: List<String>, onChange: (String, Boolean) -> Unit, help: String? = null, enabled: Boolean = true) {
    var open by remember { mutableStateOf(false) }
    val matches = names.filter { value.isBlank() || it.contains(value.trim(), ignoreCase = true) }.take(30)
    ExposedDropdownMenuBox(open && matches.isNotEmpty(), { open = it }) {
        OutlinedTextField(
            value, { onChange(it, false); open = true },
            Modifier.fillMaxWidth().menuAnchor(ExposedDropdownMenuAnchorType.PrimaryEditable),
            label = { Text(label) }, supportingText = help?.let { { Text(it) } },
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(open) }, singleLine = true, enabled = enabled,
        )
        ExposedDropdownMenu(open && matches.isNotEmpty(), { open = false }) {
            matches.forEach { n -> DropdownMenuItem(text = { Text(n) }, onClick = { onChange(n, true); open = false }) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WebsiteFormSheet(f: WebsiteForm, state: WebsitesUiState, vm: WebsitesViewModel) {
    val on = !f.saving
    ModalBottomSheet(onDismissRequest = vm::closeForm, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 20.dp).testTag("websiteForm"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                if (f.id != null) tr("dialogs.websiteAction.editTitle", "url" to (f.originalUrl ?: tr("dialogs.websiteAction.notAvailable"))) else tr("dialogs.websiteAction.addTitle"),
                Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge,
            )
            PrimaryTabRow(selectedTabIndex = f.tab) {
                Tab(f.tab == 0, { vm.updateForm { it.copy(tab = 0) } }, text = { Text(tr("dialogs.websiteAction.websiteTab")) })
                Tab(f.tab == 1, { vm.updateForm { it.copy(tab = 1) } }, enabled = f.id != null, text = { Text(tr("dialogs.websiteAction.wordPressTab")) })
            }
            if (f.tab == 0) {
                val err = f.errorKey?.let { tr(it, *f.errorArgs.toList().toTypedArray()) } ?: f.errorText
                err?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                OutlinedTextField(
                    f.url, { v -> vm.updateForm { it.copy(url = v) } }, Modifier.fillMaxWidth().testTag("websiteUrl"),
                    label = { Text(tr("dialogs.websiteAction.websiteUrl") + " *") }, supportingText = { Text(tr("dialogs.websiteAction.urlHelp")) },
                    singleLine = true, enabled = on, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                )
                OutlinedTextField(
                    f.sitemap, { v -> vm.updateForm { it.copy(sitemap = v) } }, Modifier.fillMaxWidth(),
                    label = { Text(tr("dialogs.websiteAction.sitemapUrl")) }, singleLine = true, enabled = on,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                )
                OutlinedTextField(
                    f.competitorUrl, { v -> vm.updateForm { it.copy(competitorUrl = v) } }, Modifier.fillMaxWidth(),
                    label = { Text(tr("dialogs.websiteAction.competitorUrl")) }, supportingText = { Text(tr("dialogs.websiteAction.competitorHelp")) },
                    singleLine = true, enabled = on, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                )
                OutlinedTextField(
                    f.localPath, { v -> vm.updateForm { it.copy(localPath = v) } }, Modifier.fillMaxWidth(),
                    label = { Text(tr("dialogs.websiteAction.localPath")) }, supportingText = { Text(tr("dialogs.websiteAction.localPathHelp")) },
                    singleLine = true, enabled = on,
                )
                PickOrTypeField(tr("dialogs.websiteAction.assignProject") + " *", f.project, state.projects.map { it.name }, { v, picked ->
                    vm.updateForm { it.copy(project = v, projectId = if (picked) state.projects.firstOrNull { p -> p.name == v }?.id else null) }
                }, enabled = on)
                PickOrTypeField(tr("dialogs.websiteAction.assignClient"), f.client, state.clients.map { it.name }, { v, picked ->
                    vm.updateForm { it.copy(client = v, clientId = if (picked) state.clients.firstOrNull { c -> c.name == v }?.id else null) }
                }, help = tr("dialogs.websiteAction.clientHelp"), enabled = on)
                Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (f.id != null) {
                        val site = state.websites.firstOrNull { it.id == f.id }
                        TextButton(onClick = { site?.let(vm::askDelete) }, enabled = on && site != null) { Text(tr("dialogs.shared.delete"), color = MaterialTheme.colorScheme.error) }
                    }
                    Spacer(Modifier.weight(1f))
                    TextButton(onClick = vm::closeForm, enabled = on) { Text(tr("dialogs.shared.cancel")) }
                    Button(onClick = { vm.save() }, enabled = on, modifier = Modifier.testTag("saveWebsite")) {
                        if (f.saving) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        else Text(if (f.id != null) tr("dialogs.websiteAction.saveChanges") else tr("dialogs.websiteAction.createWebsite"))
                    }
                }
            } else {
                WordPressTab(f.wp, vm)
            }
        }
    }
}

@Composable
private fun WordPressTab(wp: WpForm, vm: WebsitesViewModel) {
    val busy = wp.saving || wp.testing
    Text(tr("dialogs.websiteAction.wpIntro"), style = MaterialTheme.typography.bodySmall)
    Text(stripTags(tr("dialogs.websiteAction.wpNote")), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    if (wp.loading) { LoadingRow(); return }
    (wp.errorKey?.let { tr(it) } ?: wp.errorText)?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    wp.okKey?.let { Text(tr(it), color = MaterialTheme.colorScheme.primary) }
    OutlinedTextField(
        wp.url, { v -> vm.updateForm { it.copy(wp = it.wp.copy(url = v)) } }, Modifier.fillMaxWidth(),
        label = { Text(tr("dialogs.websiteAction.wpSiteUrl")) }, supportingText = { Text(tr("dialogs.websiteAction.wpUrlHelp")) },
        singleLine = true, enabled = !busy, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
    )
    OutlinedTextField(
        wp.siteName, { v -> vm.updateForm { it.copy(wp = it.wp.copy(siteName = v)) } }, Modifier.fillMaxWidth(),
        label = { Text(tr("dialogs.websiteAction.siteName")) }, supportingText = { Text(tr("dialogs.websiteAction.siteNameHelp")) },
        singleLine = true, enabled = !busy,
    )
    OutlinedTextField(
        wp.apiKey, { v -> vm.updateForm { it.copy(wp = it.wp.copy(apiKey = v)) } }, Modifier.fillMaxWidth(),
        label = { Text(tr("dialogs.websiteAction.apiKey")) },
        supportingText = { Text(if (wp.site != null) tr("dialogs.websiteAction.apiKeyKeep") else tr("dialogs.websiteAction.apiKeyHelp")) },
        singleLine = true, enabled = !busy, visualTransformation = PasswordVisualTransformation(),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
    )
    Text(tr("dialogs.websiteAction.status"), style = MaterialTheme.typography.labelLarge)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("active" to "dialogs.websiteAction.active", "inactive" to "dialogs.websiteAction.inactive").forEach { (v, k) ->
            FilterChip(wp.status == v, { vm.updateForm { it.copy(wp = it.wp.copy(status = v)) } }, label = { Text(tr(k)) }, enabled = !busy)
        }
    }
    wp.site?.let { s ->
        Text(tr("dialogs.websiteAction.lastTested", "date" to (s.lastTestAt?.let(::localShortTime) ?: tr("dialogs.websiteAction.never"))),
            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End)) {
        if (wp.site != null) OutlinedButton(onClick = { vm.testWp() }, enabled = !busy) {
            Text(if (wp.testing) tr("dialogs.websiteAction.testing") else tr("dialogs.websiteAction.testConnection"))
        }
        Button(onClick = { vm.saveWp() }, enabled = !busy) {
            Text(if (wp.saving) tr("dialogs.websiteAction.saving") else if (wp.site != null) tr("dialogs.websiteAction.updateWp") else tr("dialogs.websiteAction.registerWp"))
        }
    }
}

/** The web UI's <bold>…</bold> and <detail>…</detail> markup, dropped for plain text. */
fun stripTags(s: String): String = s.replace(Regex("</?[a-zA-Z]+/?>"), "")

/** Today's quota, the queue, the last sync and the drip, as IndexingDialog and IndexingPanel show them. */
@Composable
fun IndexingStatusBlock(status: IndexingStatusDto, submitting: Boolean, onSubmit: () -> Unit, onDrip: (Boolean) -> Unit, lastRun: Boolean = false) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (!status.credentialsOk) {
            Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Text(tr("dialogs.indexing.noCredentials"), Modifier.padding(12.dp), color = MaterialTheme.colorScheme.onErrorContainer, style = MaterialTheme.typography.bodySmall)
            }
        }
        Text(tr("dialogs.indexing.todaysQuota"), style = MaterialTheme.typography.titleSmall)
        Text("${status.submittedToday} " + tr("dialogs.indexing.quotaDetail", "cap" to status.dailyCap, "remaining" to status.quotaRemaining))
        Text(tr("dialogs.indexing.queue"), style = MaterialTheme.typography.titleSmall)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(tr("dialogs.indexing.pending", "count" to status.queue.pending))
            Text(tr("dialogs.indexing.indexed", "count" to status.queue.success), color = MaterialTheme.colorScheme.primary)
            Text(tr("dialogs.indexing.failed", "count" to status.queue.failed), color = MaterialTheme.colorScheme.error)
        }
        status.lastSitemapSync?.let { Text(tr("dialogs.indexing.lastSync", "date" to localShortTime(it)), style = MaterialTheme.typography.bodySmall) }
        if (lastRun) status.lastRunAt?.let { Text(tr("websites.indexing.lastRun", "time" to localShortTime(it)), style = MaterialTheme.typography.bodySmall) }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(tr("dialogs.indexing.dripLabel"))
                Text(tr("dialogs.indexing.dripTooltip"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Switch(status.enabled, onDrip)
        }
        Button(onClick = onSubmit, enabled = !submitting && status.credentialsOk) {
            Text(if (submitting) tr("dialogs.indexing.queuing") else tr("dialogs.indexing.submitNow"))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun IndexingDialogSheet(sheet: IndexingSheet, vm: WebsitesViewModel) {
    ModalBottomSheet(onDismissRequest = { vm.openIndexing(null) }) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp).testTag("indexingSheet"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(tr("dialogs.indexing.title"), Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
            Text(sheet.site.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            HorizontalDivider()
            when {
                sheet.loading -> LoadingRow()
                sheet.error != null -> Text(sheet.error, color = MaterialTheme.colorScheme.error)
                sheet.status == null -> Text(tr("dialogs.indexing.noStatus"))
                else -> IndexingStatusBlock(sheet.status, sheet.submitting, { vm.submitIndexing(sheet.site.id) }, { vm.setDrip(sheet.site.id, it) })
            }
            TextButton(onClick = { vm.openIndexing(null) }, modifier = Modifier.align(Alignment.End)) { Text(tr("dialogs.shared.close")) }
        }
    }
}

/** WebsiteDetailPage on a phone: Overview, Pages and Indexing as tabs. */
@Composable
fun WebsiteDetailScreen(nav: WebsitesNav, onDeleted: () -> Unit, vm: WebsitesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val addKey = { machine?.id?.let(nav.addKey); Unit }
    LaunchedEffect(state.deleted) { if (state.deleted) onDeleted() }
    androidx.lifecycle.compose.LifecycleResumeEffect(Unit) { if (!state.deleted) vm.refresh(); onPauseOrDispose { } }
    val site = state.website
    val d = state.detail
    Column(Modifier.fillMaxSize().testTag("websiteDetail")) {
        PrimaryTabRow(selectedTabIndex = d.tab) {
            listOf("overview", "pages", "indexing").forEachIndexed { i, k ->
                Tab(d.tab == i, { vm.setTab(i) }, text = { Text(tr("websites.detail.tabs.$k")) })
            }
        }
        RefreshBox(refreshing, { vm.pull() }, Modifier.weight(1f)) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                item { PageFeedback(state.message, state.error, vm::dismiss, addKey) }
                if (site == null) {
                    item { if (state.loading) LoadingRow() else if (state.error == null) EmptyCard(tr("websites.detail.loadFailed")) }
                } else when (d.tab) {
                    0 -> item { WebsiteOverview(site, state.wpFor(site.id), site.id in state.crawling, vm, nav) }
                    1 -> {
                        item {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(tr("websites.crawledPages.title") + " (${d.pagesTotal})", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                                IconButton(onClick = { vm.loadPages() }) { Icon(Icons.Default.Refresh, tr("websites.crawledPages.refresh")) }
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                listOf("" to "filterAll", "crawled" to "filterCrawled", "error" to "filterError").forEach { (v, k) ->
                                    FilterChip(d.pagesFilter == v, { vm.setPagesFilter(v) }, label = { Text(tr("websites.crawledPages.$k")) })
                                }
                            }
                        }
                        when {
                            d.pagesLoading && d.pages.isEmpty() -> item { LoadingRow(tr("websites.crawledPages.loading")) }
                            d.pages.isEmpty() -> item { EmptyCard(tr("websites.crawledPages.empty")) }
                            else -> items(d.pages, key = { it.id }) { p ->
                                Card(Modifier.fillMaxWidth().clickable { vm.openPage(p) }) {
                                    Column(Modifier.padding(12.dp)) {
                                        Text(p.title?.takeIf { it.isNotBlank() } ?: p.url, style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                        Text(p.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                            p.status?.let { s -> Text(tr("websites.crawledPages.status.$s").takeIf { !it.startsWith("websites.") } ?: s, style = MaterialTheme.typography.labelSmall,
                                                color = if (s == "error") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary) }
                                            p.crawledAt?.let { Text(localShortTime(it), style = MaterialTheme.typography.labelSmall) }
                                        }
                                    }
                                }
                            }
                        }
                    }
                    else -> {
                        item {
                            when {
                                d.indexingLoading && d.indexing == null -> LoadingRow()
                                d.indexing == null -> Text(tr("websites.indexing.noStatus"))
                                else -> IndexingStatusBlock(d.indexing, d.submitting, { vm.submitIndexing(site.id) }, { vm.setDrip(site.id, it) }, lastRun = true)
                            }
                        }
                        item {
                            HorizontalDivider()
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(tr("websites.indexing.logTitle"), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
                                IconButton(onClick = { vm.loadIndexing() }) { Icon(Icons.Default.Refresh, tr("websites.indexing.refreshLog")) }
                            }
                            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                listOf("" to "filterAll", "pending" to "filterPending", "success" to "filterIndexed", "failed" to "filterFailed").forEach { (v, k) ->
                                    FilterChip(d.submissionsFilter == v, { vm.setSubmissionsFilter(v) }, label = { Text(tr("websites.indexing.$k")) })
                                }
                            }
                        }
                        if (d.submissions.isEmpty()) item { EmptyCard(tr("websites.indexing.empty")) }
                        items(d.submissions, key = { it.id }) { s ->
                            Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                                Text(s.url, style = MaterialTheme.typography.bodyMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                    val st = when (s.status) { "success" -> "indexed"; else -> s.status }
                                    st?.let { Text(tr("websites.indexing.status.$it").takeIf { t -> !t.startsWith("websites.") } ?: it, style = MaterialTheme.typography.labelSmall,
                                        color = if (s.status == "failed") MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant) }
                                    s.httpStatus?.let { Text("HTTP $it", style = MaterialTheme.typography.labelSmall) }
                                    (s.submittedAt ?: s.createdAt)?.let { Text(localShortTime(it), style = MaterialTheme.typography.labelSmall) }
                                }
                                s.error?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                                HorizontalDivider(Modifier.padding(top = 4.dp))
                            }
                        }
                    }
                }
            }
        }
    }
    WebsiteSheets(state, vm)
    d.openPage?.let { p -> CrawledPageSheet(p) { vm.openPage(null) } }
}

@Composable
private fun WebsiteOverview(site: WebsiteDto, wp: WordPressSiteDto?, crawling: Boolean, vm: WebsitesViewModel, nav: WebsitesNav) {
    val na = tr("websites.detail.notAvailable")
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(tr("websites.detail.title", "url" to site.url), style = MaterialTheme.typography.titleLarge)
        Text(
            tr("websites.detail.header", "id" to site.id, "project" to (site.project?.name ?: na), "client" to (site.client?.name ?: na),
                "lastCrawled" to (site.lastCrawled?.let(::localShortTime) ?: tr("websites.detail.never"))),
            style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(tr("websites.detail.details"), style = MaterialTheme.typography.titleSmall)
                Field(tr("websites.detail.fields.url"), site.url)
                Column { Text(tr("websites.detail.fields.status"), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant); WebsiteStatus(site.status ?: "—") }
                Field(tr("websites.detail.fields.sitemap"), site.sitemap ?: "—")
                Field(tr("websites.detail.fields.competitorUrl"), site.competitorUrl ?: "—")
                Field(tr("websites.detail.fields.linkedDocuments"), site.documentCount?.toString() ?: na)
                Field(tr("websites.detail.fields.lastCrawled"), site.lastCrawled?.let(::localShortTime) ?: tr("websites.detail.never"))
            }
        }
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(tr("websites.detail.actions"), style = MaterialTheme.typography.titleSmall)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { vm.crawl(site) }, enabled = !crawling) { Text(if (crawling) tr("websites.detail.queuing") else tr("websites.detail.crawlNow")) }
                    OutlinedButton(onClick = { vm.edit(site) }) { Text(tr("websites.detail.settings")) }
                    OutlinedButton(onClick = { nav.openWeb("/tasks?website_id=${site.id}") }) { Text(tr("websites.detail.scheduleTask")) }
                    if (wp != null) OutlinedButton(onClick = { nav.openWpPages(wp.id) }) { Text(tr("websites.detail.manageWordPress")) }
                    TextButton(onClick = { vm.askDelete(site) }) { Text(tr("websites.list.menu.delete"), color = MaterialTheme.colorScheme.error) }
                }
                if (wp != null) Text(tr("websites.detail.wordPressConnected"), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.primary)
            }
        }
    }
}

@Composable
fun Field(label: String, value: String) {
    Column {
        Text(label, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun CrawledPageSheet(p: com.guaardvark.mobile.net.CrawledPageDto, onClose: () -> Unit) {
    ModalBottomSheet(onDismissRequest = onClose, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).navigationBarsPadding().padding(horizontal = 20.dp).padding(bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(p.title?.takeIf { it.isNotBlank() } ?: tr("websites.crawledPages.pageFallback"), style = MaterialTheme.typography.titleLarge)
            androidx.compose.foundation.text.selection.SelectionContainer { Text(p.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary) }
            p.metaDescription?.takeIf { it.isNotBlank() }?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
            HorizontalDivider()
            if (p.status == "error") Text(p.errorMessage ?: tr("websites.crawledPages.crawlError"), color = MaterialTheme.colorScheme.error)
            else androidx.compose.foundation.text.selection.SelectionContainer {
                Text(p.content?.takeIf { it.isNotBlank() }?.take(20_000) ?: tr("websites.crawledPages.noContent"), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}
