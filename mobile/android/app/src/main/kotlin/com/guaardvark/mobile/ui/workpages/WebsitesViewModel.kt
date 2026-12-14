package com.guaardvark.mobile.ui.workpages

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.net.ClientFullDto
import com.guaardvark.mobile.net.CrawledPageDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.IndexingStatusDto
import com.guaardvark.mobile.net.IndexingSubmissionDto
import com.guaardvark.mobile.net.LinkProjectDto
import com.guaardvark.mobile.net.WebsiteDto
import com.guaardvark.mobile.net.WordPressSiteDto
import com.guaardvark.mobile.ui.common.PullRefresh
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
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** The WordPress tab of WebsiteActionModal. */
data class WpForm(
    val url: String = "",
    val siteName: String = "",
    val apiKey: String = "",
    val status: String = "active",
    val connectionType: String = "llamanator",
    val site: WordPressSiteDto? = null,
    val loading: Boolean = false,
    val saving: Boolean = false,
    val testing: Boolean = false,
    /** dialogs.websiteAction.* key of the tab's own error, or the machine's words in [errorText]. */
    val errorKey: String? = null,
    val errorText: String? = null,
    val okKey: String? = null,
)

/** WebsiteActionModal: the Website tab's fields, the project and client picked or typed. */
data class WebsiteForm(
    val id: Int? = null,
    val originalUrl: String? = null,
    val url: String = "",
    val sitemap: String = "",
    val competitorUrl: String = "",
    val localPath: String = "",
    val project: String = "",
    val projectId: Int? = null,
    val client: String = "",
    val clientId: Int? = null,
    val tab: Int = 0,
    val saving: Boolean = false,
    val errorKey: String? = null,
    val errorArgs: Map<String, Any?> = emptyMap(),
    /** The machine's own words when the save failed. */
    val errorText: String? = null,
    val wp: WpForm = WpForm(),
)

data class IndexingSheet(
    val site: WebsiteDto,
    val status: IndexingStatusDto? = null,
    val loading: Boolean = true,
    val submitting: Boolean = false,
    val error: String? = null,
)

/** WebsiteDetailPage's Pages and Indexing tabs. */
data class WebsiteDetail(
    val tab: Int = 0,
    val pages: List<CrawledPageDto> = emptyList(),
    val pagesTotal: Int = 0,
    val pagesFilter: String = "",
    val pagesLoading: Boolean = false,
    val openPage: CrawledPageDto? = null,
    val indexing: IndexingStatusDto? = null,
    val indexingLoading: Boolean = false,
    val submitting: Boolean = false,
    val submissions: List<IndexingSubmissionDto> = emptyList(),
    val submissionsFilter: String = "",
)

data class WebsitesUiState(
    val websites: List<WebsiteDto> = emptyList(),
    val wpSites: List<WordPressSiteDto> = emptyList(),
    val projects: List<LinkProjectDto> = emptyList(),
    val clients: List<ClientFullDto> = emptyList(),
    val loading: Boolean = true,
    val error: GxError? = null,
    val message: Msg? = null,
    val search: String = "",
    val crawling: Set<Int> = emptySet(),
    val form: WebsiteForm? = null,
    val indexing: IndexingSheet? = null,
    val confirmDelete: WebsiteDto? = null,
    /** On the detail screen: the website shown, and set once it is deleted. */
    val website: WebsiteDto? = null,
    val detail: WebsiteDetail = WebsiteDetail(),
    val deleted: Boolean = false,
) {
    fun wpFor(websiteId: Int): WordPressSiteDto? = wpSites.firstOrNull { it.websiteId == websiteId }

    val shown: List<WebsiteDto>
        get() {
            val q = search.trim()
            val l = if (q.isEmpty()) websites else websites.filter { w ->
                listOfNotNull(w.url, w.project?.name, w.client?.name, w.sitemap).any { it.contains(q, ignoreCase = true) }
            }
            return l.sortedBy { it.url.lowercase() }
        }
}

/**
 * WebsitesPage, WebsiteDetailPage and their dialogs: the websites with project, sitemap, status,
 * linked documents and WordPress link; add and edit (WebsiteActionModal with its WordPress tab),
 * delete after the page's confirmation, queue a crawl, Search Console indexing (status, sync and
 * submit, the daily drip), and a website's crawled pages and submission log. The pages have no
 * live feed; they reload after each change.
 */
@HiltViewModel
class WebsitesViewModel @Inject constructor(
    savedState: SavedStateHandle,
    store: MachineStore,
    connections: Connections,
) : MachineViewModel(store, connections) {
    /** Set on the detail screen (route website/{id}). */
    val websiteId: Int? = savedState.get<String>("id")?.toIntOrNull()
    private val _state = MutableStateFlow(WebsitesUiState())
    val state: StateFlow<WebsitesUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var loadJob: Job? = null

    // The screens read on each resume (LifecycleResumeEffect), so the list is current after the detail screen deletes a site.

    fun pull() = pulls.pull { refresh().join() }

    fun refresh(): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(loading = false) }; return@launch }
            _state.update { it.copy(loading = true) }
            try {
                if (websiteId != null) loadDetail(c, websiteId) else loadList(c)
            } catch (e: GxError) {
                _state.update { it.copy(loading = false, error = e) }
            }
        }.also { loadJob = it }
    }

    /** fetchWebsitesAndProjects: a WordPress refusal hides the WordPress links and leaves the list. */
    private suspend fun loadList(c: GxClient) {
        val sites = c.on(c.websites, "/api/websites") { list() }
        val wp = wpSites(c)
        _state.update { it.copy(websites = sites, wpSites = wp ?: emptyList(), loading = false, error = null) }
    }

    private suspend fun wpSites(c: GxClient): List<WordPressSiteDto>? =
        runCatching { c.on(c.wordpress, "/api/wordpress/sites") { sites() }.data }.getOrNull()

    private suspend fun loadDetail(c: GxClient, id: Int) {
        val site = c.on(c.websites, "/api/websites/$id") { get(id) }
        val wp = wpSites(c)
        _state.update { it.copy(website = site, websites = listOf(site), wpSites = wp ?: emptyList(), loading = false, error = null) }
        when (_state.value.detail.tab) {
            1 -> loadPages()
            2 -> loadIndexing()
        }
    }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }
    fun setSearch(q: String) = _state.update { it.copy(search = q) }

    private fun fail(e: GxError) = _state.update { it.copy(error = e) }

    // Crawl

    /** handleCrawlWebsite: the backend's message, or websites.list.crawlQueued. */
    fun crawl(site: WebsiteDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(crawling = it.crawling + site.id, message = if (websiteId != null) Msg.of("websites.detail.crawlQueuing") else it.message) }
        try {
            val r = c.on(c.websites, "/api/websites/${site.id}/scrape") { crawl(site.id) }
            _state.update { it.copy(message = r.messageText()?.let { m -> Msg.raw(m) } ?: Msg.of("websites.list.crawlQueued")) }
        } catch (e: GxError) {
            if (e is GxError.Refused) fail(e)
            else _state.update { it.copy(message = Msg.of("websites.list.crawlFailed", "error" to (e.message ?: ""), error = true)) }
        } finally {
            _state.update { it.copy(crawling = it.crawling - site.id) }
        }
    }

    // Delete

    fun askDelete(site: WebsiteDto?) = _state.update { it.copy(confirmDelete = site) }

    fun confirmDelete() = viewModelScope.launch {
        val site = _state.value.confirmDelete ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDelete = null, message = Msg.of("websites.list.deleting", "url" to site.url)) }
        try {
            c.on(c.websites, "/api/websites/${site.id}") { delete(site.id) }
            _state.update { it.copy(message = Msg.of("websites.list.deleted"), form = it.form?.takeIf { f -> f.id != site.id }, deleted = websiteId == site.id) }
            if (websiteId == null) refresh()
        } catch (e: GxError) {
            if (e is GxError.Refused) fail(e)
            else _state.update { it.copy(message = Msg.raw(e.message ?: "", error = true)) }
        }
    }

    // The add and edit sheet

    fun edit(site: WebsiteDto?) {
        val form = if (site == null) WebsiteForm() else WebsiteForm(
            id = site.id, originalUrl = site.url, url = site.url, sitemap = site.sitemap.orEmpty(),
            competitorUrl = site.competitorUrl.orEmpty(), localPath = site.localPath.orEmpty(),
            project = site.project?.name.orEmpty(), projectId = site.projectId,
            client = site.client?.name.orEmpty(), clientId = site.clientId,
            wp = WpForm(url = site.url, loading = true),
        )
        _state.update { it.copy(form = form) }
        viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching {
                coroutineScope {
                    val p = async { c.on(c.clients, "/api/projects") { allProjects() } }
                    val cl = async { c.on(c.clients, "/api/clients") { list() } }
                    p.await() to cl.await()
                }
            }.getOrNull()?.let { (p, cl) -> _state.update { it.copy(projects = p.sortedBy { x -> x.name.lowercase() }, clients = cl.sortedBy { x -> x.name.lowercase() }) } }
            if (site != null) loadWpForm(c, site)
        }
    }

    /** fetchWordPressSite: the site registered for this website, or the URL to start from. */
    private suspend fun loadWpForm(c: GxClient, site: WebsiteDto) {
        val wp = wpSites(c)?.also { l -> _state.update { it.copy(wpSites = l) } }?.firstOrNull { it.websiteId == site.id }
        val form = if (wp != null) WpForm(url = wp.url, siteName = wp.siteName.orEmpty(), status = wp.status ?: "active", connectionType = wp.connectionType ?: "llamanator", site = wp)
        else WpForm(url = site.url)
        updateForm { it.copy(wp = form) }
    }

    fun updateForm(change: (WebsiteForm) -> WebsiteForm) = _state.update { s -> s.copy(form = s.form?.let(change)) }
    fun closeForm() = _state.update { s -> if (s.form?.saving == true || s.form?.wp?.saving == true) s else s.copy(form = null) }

    /** handleSaveClick and the page's handleSaveWebsite. */
    fun save() = viewModelScope.launch {
        val f0 = _state.value.form ?: return@launch
        val url = f0.url.trim()
        val err = when {
            url.isEmpty() -> "dialogs.websiteAction.urlRequired"
            !url.startsWith("http://") && !url.startsWith("https://") -> "dialogs.websiteAction.urlScheme"
            f0.projectId == null && f0.project.isBlank() -> "dialogs.websiteAction.projectRequired"
            else -> null
        }
        if (err != null) { updateForm { it.copy(errorKey = err, errorArgs = emptyMap()) }; return@launch }
        val c = client() ?: return@launch
        updateForm { it.copy(saving = true, errorKey = null, errorText = null) }
        val s = _state.value
        // A name typed that matches an existing one picks it, as the Autocomplete does when chosen.
        var clientId = f0.clientId ?: s.clients.firstOrNull { it.name.equals(f0.client.trim(), ignoreCase = true) }?.id
        if (clientId == null && f0.client.isNotBlank()) {
            clientId = try {
                c.on(c.clients, "/api/clients/") { create(buildJsonObject { put("name", f0.client.trim()) }) }.id
            } catch (e: GxError) {
                updateForm { it.copy(saving = false, errorKey = "dialogs.websiteAction.clientCreationError", errorArgs = mapOf("error" to e.message)) }
                return@launch
            }
        }
        var projectId = f0.projectId ?: s.projects.firstOrNull { it.name.equals(f0.project.trim(), ignoreCase = true) }?.id
        if (projectId == null) {
            projectId = try {
                // The backend needs a client for a project; the one picked here goes with it.
                c.on(c.clients, "/api/projects/") {
                    createProject(buildJsonObject { put("name", f0.project.trim()); clientId?.let { put("client_id", it) } })
                }.id
            } catch (e: GxError) {
                updateForm { it.copy(saving = false, errorKey = "dialogs.websiteAction.projectCreationError", errorArgs = mapOf("error" to e.message)) }
                return@launch
            }
        }
        fun str(v: String) = v.trim().ifEmpty { null }?.let { JsonPrimitive(it) } ?: JsonNull
        val body = buildJsonObject {
            put("url", url)
            put("sitemap_url", str(f0.sitemap))
            put("competitor_url", str(f0.competitorUrl))
            put("local_path", str(f0.localPath))
            put("project_id", projectId)
            put("client_id", clientId?.let { JsonPrimitive(it) } ?: JsonNull)
        }
        try {
            if (f0.id != null) c.on(c.websites, "/api/websites/${f0.id}") { update(f0.id, body) }
            else c.on(c.websites, "/api/websites/") { create(body) }
            _state.update {
                it.copy(form = null, message = Msg.of(if (f0.id != null) (if (websiteId != null) "websites.detail.updated" else "websites.list.updated") else "websites.list.created"))
            }
            refresh()
        } catch (e: GxError) {
            updateForm { it.copy(saving = false) }
            if (e is GxError.Refused) fail(e) else updateForm { it.copy(errorKey = null, errorText = e.message) }
        }
    }

    /** handleSaveWpSite: register, or update the site this website already has. */
    fun saveWp() = viewModelScope.launch {
        val f = _state.value.form ?: return@launch
        val wp = f.wp
        val url = wp.url.trim()
        val err = when {
            url.isEmpty() -> "dialogs.websiteAction.wpUrlRequired"
            !url.startsWith("http://") && !url.startsWith("https://") -> "dialogs.websiteAction.urlScheme"
            wp.apiKey.isBlank() && wp.site == null -> "dialogs.websiteAction.apiKeyRequired"
            else -> null
        }
        if (err != null) { updateForm { it.copy(wp = it.wp.copy(errorKey = err, errorText = null, okKey = null)) }; return@launch }
        val c = client() ?: return@launch
        updateForm { it.copy(wp = it.wp.copy(saving = true, errorKey = null, errorText = null, okKey = null)) }
        val body = buildJsonObject {
            put("url", url)
            put("site_name", wp.siteName.trim().ifEmpty { null }?.let { JsonPrimitive(it) } ?: JsonNull)
            wp.apiKey.trim().takeIf { it.isNotEmpty() }?.let { put("api_key", it) }
            put("connection_type", wp.connectionType)
            put("client_id", f.clientId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("project_id", f.projectId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("website_id", f.id?.let { JsonPrimitive(it) } ?: JsonNull)
            put("status", wp.status)
        }
        try {
            val existing = wp.site
            val r = if (existing != null) c.on(c.wordpress, "/api/wordpress/sites/${existing.id}") { update(existing.id, body) }
            else c.on(c.wordpress, "/api/wordpress/sites") { register(body) }
            if (!r.success) {
                updateForm { it.copy(wp = it.wp.copy(saving = false, errorText = r.error, errorKey = if (r.error == null) "dialogs.websiteAction.wpSaveFailed" else null)) }
                return@launch
            }
            val site = r.data
            updateForm {
                it.copy(wp = it.wp.copy(saving = false, apiKey = "", site = site ?: it.wp.site,
                    okKey = if (existing != null) "dialogs.websiteAction.wpUpdated" else "dialogs.websiteAction.wpRegistered"))
            }
            wpSites(c)?.let { l -> _state.update { it.copy(wpSites = l) } }
        } catch (e: GxError) {
            updateForm { it.copy(wp = it.wp.copy(saving = false, errorText = e.message)) }
            if (e is GxError.Refused) fail(e)
        }
    }

    /** handleTestWpConnection: a registered site is tested by its id; a new one must be registered first. */
    fun testWp() = viewModelScope.launch {
        val site = _state.value.form?.wp?.site
        if (site == null) { updateForm { it.copy(wp = it.wp.copy(errorKey = "dialogs.websiteAction.registerFirst", errorText = null, okKey = null)) }; return@launch }
        val c = client() ?: return@launch
        updateForm { it.copy(wp = it.wp.copy(testing = true, errorKey = null, errorText = null, okKey = null)) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/sites/${site.id}/test") { test(site.id) }
            updateForm {
                it.copy(wp = it.wp.copy(testing = false, site = r.data ?: it.wp.site,
                    okKey = if (r.success) "dialogs.websiteAction.testSuccess" else null,
                    errorKey = if (!r.success && r.error == null) "dialogs.websiteAction.testFailed" else null,
                    errorText = if (!r.success) r.error else null))
            }
        } catch (e: GxError) {
            updateForm { it.copy(wp = it.wp.copy(testing = false, errorText = e.message)) }
        }
    }

    // IndexingDialog (from the list)

    fun openIndexing(site: WebsiteDto?) {
        _state.update { it.copy(indexing = site?.let { s -> IndexingSheet(s) }) }
        if (site != null) viewModelScope.launch {
            val c = client() ?: return@launch
            try {
                val st = c.on(c.websites, "/api/search-console/${site.id}/status") { indexingStatus(site.id) }
                _state.update { s -> s.copy(indexing = s.indexing?.copy(status = st, loading = false)) }
            } catch (e: GxError) {
                _state.update { s -> s.copy(indexing = s.indexing?.copy(loading = false, error = e.message)) }
            }
        }
    }

    /** handleSubmitNow: sync the sitemap and submit, then show the counts it answers with. */
    fun submitIndexing(siteId: Int) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { s -> s.copy(indexing = s.indexing?.copy(submitting = true), detail = s.detail.copy(submitting = true)) }
        try {
            val r = c.on(c.websites, "/api/search-console/$siteId/submit") { submitToIndex(siteId, buildJsonObject { put("sync", true) }) }
            val key = if (websiteId != null) "websites.indexing.submitQueued" else "dialogs.indexing.queued"
            _state.update { s ->
                s.copy(
                    message = r.message?.let { Msg.raw(it) } ?: Msg.of(key),
                    indexing = s.indexing?.copy(status = r.status ?: s.indexing.status),
                    detail = s.detail.copy(indexing = r.status ?: s.detail.indexing),
                )
            }
            if (r.status == null) reloadIndexing(siteId)
        } catch (e: GxError) {
            val key = if (websiteId != null) "websites.indexing.submitFailed" else "dialogs.indexing.submitFailed"
            _state.update { it.copy(message = Msg.of(key, "error" to (e.message ?: ""), error = true)) }
        } finally {
            _state.update { s -> s.copy(indexing = s.indexing?.copy(submitting = false), detail = s.detail.copy(submitting = false)) }
        }
    }

    private fun reloadIndexing(siteId: Int) {
        if (websiteId != null) loadIndexing() else _state.value.indexing?.site?.takeIf { it.id == siteId }?.let(::openIndexing)
    }

    /** handleToggleDrip */
    fun setDrip(siteId: Int, enabled: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        val detail = websiteId != null
        try {
            c.on(c.websites, "/api/search-console/$siteId/config") { indexingConfig(siteId, buildJsonObject { put("enabled", enabled) }) }
            val prefix = if (detail) "websites.indexing" else "dialogs.indexing"
            _state.update { s ->
                s.copy(
                    message = Msg.of(if (enabled) "$prefix.dripEnabled" else "$prefix.dripDisabled"),
                    indexing = s.indexing?.copy(status = s.indexing.status?.copy(enabled = enabled)),
                    detail = s.detail.copy(indexing = s.detail.indexing?.copy(enabled = enabled)),
                )
            }
        } catch (e: GxError) {
            val key = if (detail) "websites.indexing.settingFailed" else "dialogs.indexing.updateFailed"
            _state.update { it.copy(message = Msg.of(key, "error" to (e.message ?: ""), error = true)) }
        }
    }

    // WebsiteDetailPage's tabs

    fun setTab(tab: Int) {
        _state.update { it.copy(detail = it.detail.copy(tab = tab)) }
        when (tab) {
            1 -> if (_state.value.detail.pages.isEmpty()) loadPages()
            2 -> if (_state.value.detail.indexing == null) loadIndexing()
        }
    }

    fun setPagesFilter(f: String) { _state.update { it.copy(detail = it.detail.copy(pagesFilter = f)) }; loadPages() }

    fun loadPages() = viewModelScope.launch {
        val id = websiteId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(detail = it.detail.copy(pagesLoading = true)) }
        try {
            val r = c.on(c.websites, "/api/websites/$id/pages") { pages(id, _state.value.detail.pagesFilter.ifEmpty { null }) }
            _state.update { it.copy(detail = it.detail.copy(pages = r.pages, pagesTotal = r.total, pagesLoading = false)) }
        } catch (e: GxError) {
            _state.update { it.copy(detail = it.detail.copy(pagesLoading = false), message = Msg.of("websites.crawledPages.loadFailed", "error" to (e.message ?: ""), error = true)) }
        }
    }

    /** Opening a row fetches its full content. */
    fun openPage(p: CrawledPageDto?) {
        _state.update { it.copy(detail = it.detail.copy(openPage = p)) }
        val id = websiteId ?: return
        if (p != null) viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching { c.on(c.websites, "/api/websites/$id/pages/${p.id}") { page(id, p.id) } }.getOrNull()?.let { full ->
                _state.update { s -> s.copy(detail = s.detail.copy(openPage = full.takeIf { s.detail.openPage?.id == p.id } ?: s.detail.openPage)) }
            }
        }
    }

    fun setSubmissionsFilter(f: String) { _state.update { it.copy(detail = it.detail.copy(submissionsFilter = f)) }; loadIndexing() }

    fun loadIndexing() = viewModelScope.launch {
        val id = websiteId ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(detail = it.detail.copy(indexingLoading = true)) }
        try {
            val st = c.on(c.websites, "/api/search-console/$id/status") { indexingStatus(id) }
            _state.update { it.copy(detail = it.detail.copy(indexing = st, indexingLoading = false)) }
        } catch (e: GxError) {
            _state.update { it.copy(detail = it.detail.copy(indexingLoading = false), message = Msg.of("websites.indexing.statusLoadFailed", error = true)) }
            return@launch
        }
        try {
            val log = c.on(c.websites, "/api/search-console/$id/submissions") { submissions(id, _state.value.detail.submissionsFilter.ifEmpty { null }) }
            _state.update { it.copy(detail = it.detail.copy(submissions = log)) }
        } catch (e: GxError) {
            _state.update { it.copy(message = Msg.of("websites.indexing.logLoadFailed", "error" to (e.message ?: ""), error = true)) }
        }
    }
}
