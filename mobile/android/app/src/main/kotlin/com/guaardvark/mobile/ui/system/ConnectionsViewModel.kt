package com.guaardvark.mobile.ui.system

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ConnectionFullDto
import com.guaardvark.mobile.net.EnvironmentEntryDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.OAuthPaste
import com.guaardvark.mobile.net.OAuthStartDto
import com.guaardvark.mobile.net.ProviderSpecDto
import com.guaardvark.mobile.net.PublishSettingsDto
import com.guaardvark.mobile.net.StoreHealthDto
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import javax.inject.Inject

/** A line the page shows in its snackbar: a web UI key with arguments, or the machine's own words. */
data class ConnNotice(val key: String? = null, val text: String? = null, val args: Map<String, Any?> = emptyMap(), val error: Boolean = false, val cause: GxError? = null)

/** ConnectionModal.jsx's state: one provider, a new connection or an existing one. */
data class ConnEditor(
    val spec: ProviderSpecDto,
    /** The connection being edited, or the one this dialog just created (an OAuth one stays open on it). */
    val current: ConnectionFullDto? = null,
    val accountSlug: String = "default",
    val displayName: String = "",
    val config: Map<String, String> = emptyMap(),
    val secrets: Map<String, String> = emptyMap(),
    val saving: Boolean = false,
    val error: GxError? = null,
    /** A social.oauthCode.* key and its {{reason}}, for a paste that holds no usable code. */
    val errorKey: Pair<String, String?>? = null,
    val oauth: OAuthStartDto? = null,
    val oauthCode: String = "",
) {
    val isEdit: Boolean get() = current != null
    val envManaged: Boolean get() = current?.credentialSource == "env"
}

data class ConnectionsUiState(
    val machine: SavedMachine? = null,
    val loading: Boolean = true,
    val error: GxError? = null,
    val connections: List<ConnectionFullDto> = emptyList(),
    val providers: List<ProviderSpecDto> = emptyList(),
    val environment: List<EnvironmentEntryDto> = emptyList(),
    val storeHealth: StoreHealthDto? = null,
    val settings: PublishSettingsDto? = null,
    /** Publishes waiting on the Approvals page. */
    val held: Int? = null,
    val testingId: Int? = null,
    val notice: ConnNotice? = null,
    val editor: ConnEditor? = null,
) {
    fun spec(provider: String): ProviderSpecDto? = providers.firstOrNull { it.provider == provider }
}

/**
 * ConnectionsPage.jsx and ConnectionModal.jsx on the phone: the three families with their
 * connections, publishing on or off, test, edit, remove, public uploads and post without
 * approval where the provider offers them, the environment's credentials, and adding a
 * connection from the provider catalog, OAuth included. The page has no live feed; it reloads
 * after each change, and so does this.
 */
@HiltViewModel
class ConnectionsViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(ConnectionsUiState())
    val state: StateFlow<ConnectionsUiState> = _state.asStateFlow()

    private suspend fun client(): GxClient? {
        val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?: run { _state.update { it.copy(loading = false) }; return null }
        _state.update { it.copy(machine = m) }
        return connections.client(m)
    }

    fun refresh() = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(loading = true) }
        try {
            // As the page does: all five together, and any one failing fails the load. The scope makes a
            // failed read throw here; an async child of the launch itself would fail the view model's scope.
            coroutineScope {
                val conns = async { c.on(c.connections, "/api/connections") { list() }.connections }
                val specs = async { c.on(c.connections, "/api/connections/providers") { providers() }.providers }
                val env = async { c.on(c.connections, "/api/connections/environment") { environment() }.environment }
                val health = async { c.on(c.connections, "/api/connections/store/health") { storeHealth() } }
                val settings = async { c.on(c.connections, "/api/connections/settings") { settings() } }
                _state.update {
                    it.copy(
                        loading = false, error = null, connections = conns.await(), providers = specs.await(),
                        environment = env.await(), storeHealth = health.await(), settings = settings.await(),
                    )
                }
            }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = e) }
            return@launch
        }
        val held = runCatching { c.on(c.approvals, "/api/connections/publishes") { publishes("awaiting_approval") }.publishes.size }.getOrNull()
        _state.update { it.copy(held = held) }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    /** A refusal also shows the key notice at the top, as a refused load does. */
    private fun fail(e: GxError) = _state.update {
        it.copy(notice = ConnNotice(error = true, cause = e), error = e as? GxError.Refused ?: it.error)
    }

    private fun replace(saved: ConnectionFullDto) = _state.update { s -> s.copy(connections = s.connections.map { if (it.id == saved.id) saved else it }) }

    fun setPublishEnabled(on: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val s = c.on(c.connections, "/api/connections/settings") { setSettings(buildJsonObject { put("publish_enabled", on) }) }
            _state.update { it.copy(settings = s) }
        } catch (e: GxError) {
            fail(e)
        }
    }

    fun test(conn: ConnectionFullDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(testingId = conn.id) }
        try {
            val r = c.on(c.connections, "/api/connections/${conn.id}/test") { test(conn.id) }
            r.connection?.let(::replace)
            _state.update { it.copy(notice = ConnNotice(text = r.message, error = !r.ok)) }
        } catch (e: GxError) {
            fail(e)
        } finally {
            _state.update { it.copy(testingId = null) }
        }
    }

    fun remove(conn: ConnectionFullDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            c.on(c.connections, "/api/connections/${conn.id}") { delete(conn.id) }
            _state.update { s -> s.copy(connections = s.connections.filterNot { it.id == conn.id }, notice = ConnNotice("connections.page.removed")) }
        } catch (e: GxError) {
            fail(e)
        }
    }

    /** Only a provider with capabilities.public_opt_in offers it; the backend refuses it for any other. */
    fun setAllowPublic(conn: ConnectionFullDto, label: String, on: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val saved = c.on(c.connections, "/api/connections/${conn.id}") { update(conn.id, buildJsonObject { put("allow_public", on) }) }
            replace(saved)
            _state.update { it.copy(notice = ConnNotice(if (on) "connections.page.publicOn" else "connections.page.publicOff", args = mapOf("label" to label))) }
        } catch (e: GxError) {
            fail(e)
        }
    }

    /** Only a provider whose spec says posts_to_owned_channel (a Discord webhook) offers it. */
    fun setPostWithoutApproval(conn: ConnectionFullDto, on: Boolean) = viewModelScope.launch {
        val c = client() ?: return@launch
        try {
            val saved = c.on(c.connections, "/api/connections/${conn.id}") { update(conn.id, buildJsonObject { put("post_without_approval", on) }) }
            replace(saved)
            _state.update { it.copy(notice = ConnNotice(if (on) "connections.page.withoutApprovalOn" else "connections.page.withoutApprovalOff")) }
        } catch (e: GxError) {
            fail(e)
        }
    }

    // --- the dialog ----------------------------------------------------------------------

    fun openNew(spec: ProviderSpecDto) = _state.update { it.copy(editor = ConnEditor(spec)) }

    fun openEdit(conn: ConnectionFullDto) {
        val spec = _state.value.spec(conn.provider) ?: return
        val config = conn.config.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.let { p -> k to p.content } }.toMap()
        _state.update { it.copy(editor = ConnEditor(spec, conn, conn.accountSlug, conn.displayName.orEmpty(), config)) }
    }

    fun closeEditor() = _state.update { it.copy(editor = null) }

    fun edit(change: (ConnEditor) -> ConnEditor) = _state.update { s -> s.copy(editor = s.editor?.let(change)) }

    /** The OAuth redirect this install uses, as the web UI writes it: the web UI's /connections. */
    private suspend fun redirectUri(): String? = client()?.address?.uiUrl("/connections")?.toString()

    fun redirectPreview(): String? = _state.value.machine?.let { m -> runCatching { connections.client(m).address.uiUrl("/connections").toString() }.getOrNull() }

    fun save() = viewModelScope.launch {
        val ed = _state.value.editor ?: return@launch
        val c = client() ?: return@launch
        edit { it.copy(saving = true, error = null, errorKey = null) }
        val spec = ed.spec
        val body = buildJsonObject {
            put("family", spec.family)
            put("provider", spec.provider)
            put("account_slug", ed.accountSlug.trim().ifEmpty { "default" })
            put("display_name", ed.displayName)
            put("auth_kind", spec.authKinds.firstOrNull() ?: "api_token")
            put("config", JsonObject(ed.config.mapValues { JsonPrimitive(it.value) }))
            // Only fields the person typed in: a blank one keeps the stored secret.
            ed.secrets.filterValues { it.isNotEmpty() }.forEach { (k, v) -> put(k, v) }
        }
        try {
            val current = ed.current
            val saved = if (current != null) {
                c.on(c.connections, "/api/connections/${current.id}") { update(current.id, body) }
            } else {
                c.on(c.connections, "/api/connections") { create(body) }
            }
            _state.update { it.copy(notice = ConnNotice(if (current != null) "dialogs.connection.updated" else "dialogs.connection.created")) }
            if (spec.isOAuth) edit { it.copy(current = saved, secrets = emptyMap(), saving = false) } else closeEditor()
            refresh()
        } catch (e: GxError) {
            edit { it.copy(saving = false, error = e) }
        }
    }

    fun startOAuth() = viewModelScope.launch {
        val ed = _state.value.editor ?: return@launch
        val id = ed.current?.id ?: return@launch
        val c = client() ?: return@launch
        val redirect = redirectUri() ?: return@launch
        edit { it.copy(error = null, errorKey = null) }
        try {
            val r = c.on(c.connections, "/api/connections/$id/oauth/start") { oauthStart(id, buildJsonObject { put("redirect_uri", redirect) }) }
            edit { it.copy(oauth = r) }
        } catch (e: GxError) {
            edit { it.copy(error = e) }
        }
    }

    fun completeOAuth() = viewModelScope.launch {
        val ed = _state.value.editor ?: return@launch
        val id = ed.current?.id ?: return@launch
        val code = when (val r = OAuthPaste.read(ed.oauthCode, ed.oauth?.state)) {
            is OAuthPaste.Result.Code -> r.code
            is OAuthPaste.Result.Error -> { edit { it.copy(errorKey = r.key to r.reason, error = null) }; return@launch }
            OAuthPaste.Result.Empty -> return@launch
        }
        val c = client() ?: return@launch
        // The exchange must name the redirect the authorization started with.
        val redirect = ed.oauth?.redirectUri ?: redirectUri() ?: return@launch
        edit { it.copy(saving = true, error = null, errorKey = null) }
        try {
            val r = c.on(c.connections, "/api/connections/$id/oauth/complete") {
                oauthComplete(id, buildJsonObject { put("code", code); put("redirect_uri", redirect) })
            }
            _state.update { it.copy(notice = ConnNotice(key = if (r.message == null) "dialogs.connection.authorized" else null, text = r.message, error = !r.ok)) }
            closeEditor()
            refresh()
        } catch (e: GxError) {
            edit { it.copy(saving = false, error = e) }
        }
    }
}
