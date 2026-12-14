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
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenu
import androidx.compose.material3.ExposedDropdownMenuAnchorType
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.ClientFullDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.LinkProjectDto
import com.guaardvark.mobile.net.WordPressSiteDto
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.common.RefreshBox
import com.guaardvark.mobile.ui.jobs.localShortTime
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** WordPressSiteModal's form. */
data class WpSiteForm(
    val site: WordPressSiteDto? = null,
    val url: String = "",
    val siteName: String = "",
    val username: String = "",
    val apiKey: String = "",
    val clientId: Int? = null,
    val projectId: Int? = null,
    val status: String = "active",
    val saving: Boolean = false,
    /** Field name to dialogs.wordPressSite.* key, as the modal's errors object holds them. */
    val errors: Map<String, String> = emptyMap(),
)

data class WpTestResult(val site: WordPressSiteDto, val running: Boolean = true, val ok: Boolean? = null)

data class WordPressSitesUiState(
    val sites: List<WordPressSiteDto> = emptyList(),
    val clients: List<ClientFullDto> = emptyList(),
    val projects: List<LinkProjectDto> = emptyList(),
    val loading: Boolean = true,
    val error: GxError? = null,
    val message: Msg? = null,
    val form: WpSiteForm? = null,
    val confirmDelete: WordPressSiteDto? = null,
    val test: WpTestResult? = null,
)

/**
 * WordPressSitesPage and WordPressSiteModal: the registered sites, register and edit (the
 * application password is sent only when typed), test the connection, delete after the page's
 * confirmation.
 */
@HiltViewModel
class WordPressSitesViewModel @Inject constructor(store: MachineStore, connections: Connections) : MachineViewModel(store, connections) {
    private val _state = MutableStateFlow(WordPressSitesUiState())
    val state: StateFlow<WordPressSitesUiState> = _state.asStateFlow()
    val pulls = PullRefresh(viewModelScope)
    private var loadJob: Job? = null

    init { refresh() }

    fun pull() = pulls.pull { refresh().join() }

    fun refresh(): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            val c = client() ?: run { _state.update { it.copy(loading = false) }; return@launch }
            _state.update { it.copy(loading = true) }
            try {
                val r = c.on(c.wordpress, "/api/wordpress/sites") { sites() }
                if (!r.success) {
                    _state.update { it.copy(loading = false, message = Msg.raw(r.error ?: "", error = true).takeIf { r.error != null } ?: Msg.of("wordpress.sites.fetchFailed", error = true)) }
                    return@launch
                }
                _state.update { it.copy(sites = r.data.orEmpty().sortedBy { s -> s.url.lowercase() }, loading = false, error = null) }
            } catch (e: GxError) {
                _state.update { it.copy(loading = false, error = e) }
            }
            // The modal's client and project lists; a failure leaves them empty, as the page does.
            runCatching { c.on(c.clients, "/api/clients") { list() } }.getOrNull()?.let { l -> _state.update { it.copy(clients = l.sortedBy { x -> x.name.lowercase() }) } }
            runCatching { c.on(c.clients, "/api/projects") { allProjects() } }.getOrNull()?.let { l -> _state.update { it.copy(projects = l.sortedBy { x -> x.name.lowercase() }) } }
        }.also { loadJob = it }
    }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }

    fun edit(site: WordPressSiteDto?) = _state.update {
        it.copy(form = if (site == null) WpSiteForm() else WpSiteForm(
            site = site, url = site.url, siteName = site.siteName.orEmpty(), username = site.username.orEmpty(),
            clientId = site.clientId, projectId = site.projectId, status = site.status ?: "active",
        ))
    }

    fun updateForm(change: (WpSiteForm) -> WpSiteForm) = _state.update { s -> s.copy(form = s.form?.let(change)) }
    fun closeForm() = _state.update { s -> if (s.form?.saving == true) s else s.copy(form = null) }

    /** WordPressSiteModal.handleSubmit's checks, then the page's handleSave. */
    fun save() = viewModelScope.launch {
        val f = _state.value.form ?: return@launch
        val errors = buildMap {
            if (f.url.isBlank()) put("url", "dialogs.wordPressSite.urlRequired")
            else if (!Regex("^https?://.+").containsMatchIn(f.url)) put("url", "dialogs.wordPressSite.urlScheme")
            if (f.username.isBlank()) put("username", "dialogs.wordPressSite.usernameRequired")
            if (f.site == null && f.apiKey.isBlank()) put("api_key", "dialogs.wordPressSite.apiKeyRequired")
        }
        if (errors.isNotEmpty()) { updateForm { it.copy(errors = errors) }; return@launch }
        val c = client() ?: return@launch
        updateForm { it.copy(saving = true, errors = emptyMap()) }
        val body = buildJsonObject {
            put("url", f.url)
            put("site_name", f.siteName)
            put("username", f.username)
            f.apiKey.takeIf { it.isNotEmpty() }?.let { put("api_key", it) }
            put("client_id", f.clientId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("project_id", f.projectId?.let { JsonPrimitive(it) } ?: JsonNull)
            put("status", f.status)
            put("pull_settings", f.site?.pullSettings ?: JsonObject(emptyMap()))
            put("push_settings", f.site?.pushSettings ?: JsonObject(emptyMap()))
        }
        try {
            val existing = f.site
            val r = if (existing != null) c.on(c.wordpress, "/api/wordpress/sites/${existing.id}") { update(existing.id, body) }
            else c.on(c.wordpress, "/api/wordpress/sites") { register(body) }
            if (!r.success) {
                updateForm { it.copy(saving = false) }
                _state.update { it.copy(message = r.error?.let { e -> Msg.raw(e, error = true) } ?: Msg.of("wordpress.sites.saveSiteFailed", error = true)) }
                return@launch
            }
            _state.update { it.copy(form = null, message = Msg.of(if (existing != null) "wordpress.sites.updated" else "wordpress.sites.registered")) }
            refresh()
        } catch (e: GxError) {
            updateForm { it.copy(saving = false) }
            if (e is GxError.Refused) _state.update { it.copy(error = e) }
            else _state.update { it.copy(message = Msg.raw(e.message ?: "", error = true)) }
        }
    }

    /** handleTestConnection: the result line, then the dialog closes itself two seconds later. */
    fun test(site: WordPressSiteDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(test = WpTestResult(site)) }
        val (ok, msg) = try {
            val r = c.on(c.wordpress, "/api/wordpress/sites/${site.id}/test") { test(site.id) }
            if (r.success) true to Msg.of("wordpress.sites.testSucceeded")
            else false to Msg.of("wordpress.sites.testFailed", "error" to (r.error ?: r.message), error = true)
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(error = e) }
            // The route answers 400 with "Connection failed: …" when the site did not accept the key.
            false to if (e is GxError.Server && e.status == 400) Msg.of("wordpress.sites.testFailed", "error" to e.message, error = true)
            else Msg.of("wordpress.sites.testError", "error" to (e.message ?: ""), error = true)
        }
        _state.update { it.copy(test = it.test?.copy(running = false, ok = ok), message = msg) }
        refresh()
        kotlinx.coroutines.delay(2000)
        _state.update { s -> if (s.test?.site?.id == site.id && s.test.running == false) s.copy(test = null) else s }
    }

    fun closeTest() = _state.update { it.copy(test = null) }

    fun askDelete(site: WordPressSiteDto?) = _state.update { it.copy(confirmDelete = site) }

    fun confirmDelete() = viewModelScope.launch {
        val site = _state.value.confirmDelete ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDelete = null) }
        try {
            val r = c.on(c.wordpress, "/api/wordpress/sites/${site.id}") { delete(site.id) }
            if (!r.success) {
                _state.update { it.copy(message = Msg.raw(r.error ?: "", error = true).takeIf { r.error != null } ?: Msg.of("wordpress.sites.deleteSiteFailed", error = true)) }
                return@launch
            }
            _state.update { it.copy(message = Msg.of("wordpress.sites.deleted")) }
            refresh()
        } catch (e: GxError) {
            if (e is GxError.Refused) _state.update { it.copy(error = e) }
            else _state.update { it.copy(message = Msg.raw(e.message ?: "", error = true)) }
        }
    }
}

@Composable
fun WpSiteStatus(status: String?) {
    val s = status ?: return
    val key = "wordpress.sites.status.$s"
    val label = tr(key).takeIf { it != key } ?: s
    val color = when (s) {
        "active" -> MaterialTheme.colorScheme.primary
        "error" -> MaterialTheme.colorScheme.error
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    Text(label, style = MaterialTheme.typography.labelMedium, color = color)
}

/** WordPressSitesPage on a phone. */
@Composable
fun WordPressSitesScreen(onOpenPages: (Int) -> Unit, onAddKey: (String) -> Unit, vm: WordPressSitesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val clipboard = LocalClipboardManager.current
    Box(Modifier.fillMaxSize().testTag("wordpressSites")) {
        RefreshBox(refreshing, { vm.pull() }, Modifier.fillMaxSize()) {
            LazyColumn(
                Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 8.dp, end = 8.dp, top = 4.dp, bottom = 88.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(tr("wordpress.sites.title"), Modifier.weight(1f).padding(start = 8.dp), style = MaterialTheme.typography.titleMedium)
                        IconButton(onClick = { vm.pull() }) { Icon(Icons.Default.Refresh, tr("common.refresh")) }
                    }
                }
                item { PageFeedback(state.message, state.error, vm::dismiss, { machine?.id?.let(onAddKey) }) }
                when {
                    state.loading && !refreshing && state.sites.isEmpty() -> item { LoadingRow(tr("wordpress.sites.loading")) }
                    !state.loading && state.sites.isEmpty() && state.error == null -> item {
                        Card(Modifier.fillMaxWidth()) {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(tr("wordpress.sites.emptyTitle"), style = MaterialTheme.typography.titleMedium)
                                Text(tr("wordpress.sites.emptyDescription"), style = MaterialTheme.typography.bodyMedium)
                                Button(onClick = { vm.edit(null) }) { Text(tr("wordpress.sites.registerFirst")) }
                            }
                        }
                    }
                    else -> items(state.sites, key = { it.id }) { site ->
                        Card(Modifier.fillMaxWidth().clickable { vm.edit(site) }.testTag("wpSite-${site.id}")) {
                            Column(Modifier.padding(start = 14.dp, end = 6.dp, top = 12.dp, bottom = 2.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text(site.label, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                    WpSiteStatus(site.status)
                                }
                                if (site.siteName?.isNotBlank() == true) Text(site.url, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                site.client?.let { Text(tr("wordpress.sites.client", "name" to it.name), style = MaterialTheme.typography.bodySmall) }
                                site.lastPullAt?.let { Text(tr("wordpress.sites.lastPulled", "time" to localShortTime(it)), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                                site.errorMessage?.takeIf { it.isNotBlank() && site.status == "error" }?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(2.dp), verticalArrangement = Arrangement.Center) {
                                    TextButton(onClick = { onOpenPages(site.id) }) { Text(tr("wordpress.sites.pages", "count" to site.pageCount)) }
                                    TextButton(onClick = { vm.test(site) }) { Text(tr("wordpress.sites.testConnection")) }
                                    TextButton(onClick = { vm.edit(site) }) { Text(tr("wordpress.sites.edit")) }
                                    TextButton(onClick = { clipboard.setText(AnnotatedString(site.url)) }) { Text(tr("wordpress.sites.menu.copyUrl")) }
                                    TextButton(onClick = { vm.askDelete(site) }) { Text(tr("wordpress.sites.delete"), color = MaterialTheme.colorScheme.error) }
                                }
                            }
                        }
                    }
                }
            }
        }
        if (state.sites.isNotEmpty()) ExtendedFloatingActionButton(
            onClick = { vm.edit(null) }, modifier = Modifier.align(Alignment.BottomEnd).padding(16.dp).testTag("registerWpSite"),
            icon = { Icon(Icons.Default.Add, null) }, text = { Text(tr("wordpress.sites.registerSite")) },
        )
    }
    state.form?.let { WpSiteFormSheet(it, state, vm) }
    state.confirmDelete?.let { site ->
        ConfirmDialog(
            title = tr("wordpress.sites.deleteTitle"), text = tr("wordpress.sites.deleteConfirm", "url" to site.url),
            confirmLabel = tr("wordpress.sites.delete"), onConfirm = { vm.confirmDelete() }, onDismiss = { vm.askDelete(null) },
            dismissLabel = tr("wordpress.sites.cancel"),
        )
    }
    state.test?.let { t ->
        androidx.compose.material3.AlertDialog(
            onDismissRequest = vm::closeTest,
            title = { Text(t.site.label) },
            text = {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    if (t.running) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    Text(if (t.running) tr("wordpress.sites.testing") else tr("wordpress.sites.testCompleted"))
                }
            },
            confirmButton = { TextButton(onClick = vm::closeTest) { Text(tr("dialogs.shared.close")) } },
        )
    }
}

/** A choice from a list, or none: MUI's Autocomplete without free text. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun <T> SelectField(label: String, options: List<T>, selected: T?, name: (T) -> String, onSelect: (T?) -> Unit, placeholder: String? = null, enabled: Boolean = true) {
    var open by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(open, { open = it && enabled }) {
        OutlinedTextField(
            selected?.let(name).orEmpty(), {}, Modifier.fillMaxWidth().menuAnchor(ExposedDropdownMenuAnchorType.PrimaryNotEditable),
            readOnly = true, label = { Text(label) }, placeholder = placeholder?.let { { Text(it) } }, enabled = enabled,
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(open) }, singleLine = true,
        )
        ExposedDropdownMenu(open, { open = false }) {
            DropdownMenuItem(text = { Text("—") }, onClick = { onSelect(null); open = false })
            options.forEach { o -> DropdownMenuItem(text = { Text(name(o)) }, onClick = { onSelect(o); open = false }) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WpSiteFormSheet(f: WpSiteForm, state: WordPressSitesUiState, vm: WordPressSitesViewModel) {
    val on = !f.saving
    ModalBottomSheet(onDismissRequest = vm::closeForm, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).imePadding().navigationBarsPadding().padding(horizontal = 20.dp).testTag("wpSiteForm"),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(if (f.site != null) tr("dialogs.wordPressSite.editTitle") else tr("dialogs.wordPressSite.registerTitle"),
                Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
            Text(tr("dialogs.wordPressSite.passwordHint"), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            OutlinedTextField(
                f.url, { v -> vm.updateForm { it.copy(url = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.wordPressSite.urlLabel") + " *") },
                isError = "url" in f.errors, supportingText = { Text(f.errors["url"]?.let { tr(it) } ?: tr("dialogs.wordPressSite.urlHelp")) },
                singleLine = true, enabled = on, keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            )
            OutlinedTextField(
                f.siteName, { v -> vm.updateForm { it.copy(siteName = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.wordPressSite.siteNameLabel")) },
                supportingText = { Text(tr("dialogs.wordPressSite.siteNameHelp")) }, singleLine = true, enabled = on,
            )
            OutlinedTextField(
                f.username, { v -> vm.updateForm { it.copy(username = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.wordPressSite.usernameLabel") + " *") },
                isError = "username" in f.errors, supportingText = { Text(f.errors["username"]?.let { tr(it) } ?: tr("dialogs.wordPressSite.usernameHelp")) },
                singleLine = true, enabled = on,
            )
            OutlinedTextField(
                f.apiKey, { v -> vm.updateForm { it.copy(apiKey = v) } }, Modifier.fillMaxWidth(), label = { Text(tr("dialogs.wordPressSite.passwordLabel") + if (f.site == null) " *" else "") },
                isError = "api_key" in f.errors,
                supportingText = { Text(f.errors["api_key"]?.let { tr(it) } ?: if (f.site != null) tr("dialogs.wordPressSite.passwordKeep") else tr("dialogs.wordPressSite.passwordHelp")) },
                singleLine = true, enabled = on, visualTransformation = PasswordVisualTransformation(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
            )
            SelectField(tr("dialogs.wordPressSite.clientLabel"), state.clients, state.clients.firstOrNull { it.id == f.clientId }, { it.name },
                { c -> vm.updateForm { it.copy(clientId = c?.id) } }, tr("dialogs.wordPressSite.clientPlaceholder"), on)
            SelectField(tr("dialogs.wordPressSite.projectLabel"), state.projects, state.projects.firstOrNull { it.id == f.projectId }, { it.name },
                { p -> vm.updateForm { it.copy(projectId = p?.id) } }, tr("dialogs.wordPressSite.projectPlaceholder"), on)
            Text(tr("dialogs.wordPressSite.status"), style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("active" to "dialogs.wordPressSite.active", "inactive" to "dialogs.wordPressSite.inactive").forEach { (v, k) ->
                    FilterChip(f.status == v, { vm.updateForm { it.copy(status = v) } }, label = { Text(tr(k)) }, enabled = on)
                }
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Spacer(Modifier.weight(1f))
                TextButton(onClick = vm::closeForm, enabled = on) { Text(tr("dialogs.shared.cancel")) }
                Button(onClick = { vm.save() }, enabled = on, modifier = Modifier.testTag("saveWpSite")) {
                    Text(if (f.saving) tr("dialogs.wordPressSite.saving") else if (f.site != null) tr("dialogs.shared.update") else tr("dialogs.wordPressSite.register"))
                }
            }
        }
    }
}
