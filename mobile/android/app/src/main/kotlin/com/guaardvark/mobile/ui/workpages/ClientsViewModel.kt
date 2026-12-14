package com.guaardvark.mobile.ui.workpages

import android.content.Context
import android.net.Uri
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.ClientFullDto
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.LinkProjectDto
import com.guaardvark.mobile.net.asStringList
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.Msg
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import javax.inject.Inject

/** ClientActionModal's form. The list fields are kept as lists, as the modal keeps them. */
data class ClientForm(
    val id: Int? = null,
    val originalName: String? = null,
    val name: String = "",
    val email: String = "",
    val phone: String = "",
    val location: String = "",
    val notes: String = "",
    val industry: List<String> = emptyList(),
    val targetAudience: List<String> = emptyList(),
    val uniqueSellingPoints: List<String> = emptyList(),
    val competitorUrls: List<String> = emptyList(),
    val brandVoiceExamples: String = "",
    val keywords: List<String> = emptyList(),
    val contentGoals: List<String> = emptyList(),
    val regulatoryConstraints: String = "",
    val geographicCoverage: List<String> = emptyList(),
    val logoUrl: String? = null,
    /** A picture picked on the phone, uploaded after the save as the modal does. */
    val newLogo: Uri? = null,
    val saving: Boolean = false,
    /** dialogs.clientAction.* key of the form's own error. */
    val errorKey: String? = null,
) {
    val emailInvalid: Boolean get() = email.isNotEmpty() && !EMAIL.matches(email)

    companion object {
        /** The modal's /\S+@\S+\.\S+/. */
        private val EMAIL = Regex(".*\\S+@\\S+\\.\\S+.*")

        fun of(c: ClientFullDto) = ClientForm(
            id = c.id, originalName = c.name, name = c.name, email = c.email.orEmpty(), phone = c.phone.orEmpty(),
            location = c.location.orEmpty(), notes = c.notes.orEmpty(),
            industry = c.industry.asStringList(), targetAudience = c.targetAudience.asStringList(),
            uniqueSellingPoints = c.uniqueSellingPoints.asStringList(), competitorUrls = c.competitorUrls.asStringList(),
            brandVoiceExamples = c.brandVoiceExamples.orEmpty(), keywords = c.keywords.asStringList(),
            contentGoals = c.contentGoals.asStringList(), regulatoryConstraints = c.regulatoryConstraints.orEmpty(),
            geographicCoverage = c.geographicCoverage.asStringList(), logoUrl = c.logoUrl,
        )
    }
}

/** LinkingModal for one client: every project, the ones linked to it ticked. */
data class ClientLinks(
    val client: ClientFullDto,
    val projects: List<LinkProjectDto> = emptyList(),
    val selected: Set<Int> = emptySet(),
    val original: Set<Int> = emptySet(),
    val search: String = "",
    val loading: Boolean = true,
    val saving: Boolean = false,
)

enum class ClientSort { NAME, EMAIL, PROJECTS, UPDATED }

data class ClientsUiState(
    val clients: List<ClientFullDto> = emptyList(),
    val loading: Boolean = true,
    val error: GxError? = null,
    val message: Msg? = null,
    val search: String = "",
    val sort: ClientSort = ClientSort.NAME,
    val ascending: Boolean = true,
    val form: ClientForm? = null,
    val confirmDelete: ClientFullDto? = null,
    val links: ClientLinks? = null,
) {
    /** The page's table sort (getComparator on the column), plus a search the phone adds. */
    val shown: List<ClientFullDto>
        get() {
            val q = search.trim()
            val filtered = if (q.isEmpty()) clients else clients.filter { c ->
                listOfNotNull(c.name, c.email, c.phone, c.notes, c.location).any { it.contains(q, ignoreCase = true) }
            }
            val sorted = when (sort) {
                ClientSort.NAME -> filtered.sortedBy { it.name.lowercase() }
                ClientSort.EMAIL -> filtered.sortedBy { it.email.orEmpty().lowercase() }
                ClientSort.PROJECTS -> filtered.sortedBy { it.projectCount ?: 0 }
                ClientSort.UPDATED -> filtered.sortedBy { it.updatedAt.orEmpty() }
            }
            return if (ascending) sorted else sorted.reversed()
        }
}

/**
 * ClientPage, ClientActionModal and LinkingModal: the clients with their counts, add, edit
 * (contact details, logo, the RAG training fields), delete after the page's confirmation, and
 * linking projects to a client. The page has no live feed; it reloads after each change.
 */
@HiltViewModel
class ClientsViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    store: MachineStore,
    connections: Connections,
) : MachineViewModel(store, connections) {
    private val _state = MutableStateFlow(ClientsUiState())
    val state: StateFlow<ClientsUiState> = _state.asStateFlow()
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
                val list = c.on(c.clients, "/api/clients") { list() }
                _state.update { it.copy(clients = list, loading = false, error = null) }
            } catch (e: GxError) {
                _state.update { it.copy(loading = false, error = e) }
            }
        }.also { loadJob = it }
    }

    fun dismiss() = _state.update { it.copy(message = null, error = null) }
    fun setSearch(q: String) = _state.update { it.copy(search = q) }

    /** handleSortRequest: the same column again flips the order. */
    fun sortBy(s: ClientSort) = _state.update { it.copy(sort = s, ascending = if (it.sort == s) !it.ascending else true) }

    fun edit(c: ClientFullDto?) = _state.update { it.copy(form = c?.let(ClientForm::of) ?: ClientForm()) }
    fun updateForm(f: ClientForm) = _state.update { it.copy(form = f.copy(errorKey = null)) }
    fun closeForm() = _state.update { s -> if (s.form?.saving == true) s else s.copy(form = null) }

    /** ClientActionModal.handleSaveClick, then ClientPage.handleSaveClient's payload, then the logo. */
    fun save() = viewModelScope.launch {
        val f = _state.value.form ?: return@launch
        if (f.name.isBlank()) { _state.update { it.copy(form = f.copy(errorKey = "dialogs.clientAction.nameRequired")) }; return@launch }
        if (f.emailInvalid) { _state.update { it.copy(form = f.copy(errorKey = "dialogs.clientAction.invalidEmail")) }; return@launch }
        val c = client() ?: return@launch
        _state.update { it.copy(form = f.copy(saving = true)) }
        fun str(v: String) = v.ifEmpty { null }?.let { JsonPrimitive(it) } ?: JsonNull
        fun list(v: List<String>) = JsonArray(v.map { JsonPrimitive(it) })
        val body = buildJsonObject {
            put("name", f.name)
            put("notes", str(f.notes))
            put("email", str(f.email))
            put("phone", str(f.phone))
            put("location", str(f.location))
            put("industry", list(f.industry))
            put("target_audience", list(f.targetAudience))
            put("unique_selling_points", list(f.uniqueSellingPoints))
            put("competitor_urls", list(f.competitorUrls))
            put("brand_voice_examples", str(f.brandVoiceExamples))
            put("keywords", list(f.keywords))
            put("content_goals", list(f.contentGoals))
            put("regulatory_constraints", str(f.regulatoryConstraints))
            put("geographic_coverage", list(f.geographicCoverage))
        }
        // Set once the client exists, so a retry after a failed logo upload updates it instead of creating it again.
        var savedId = f.id
        try {
            val saved = if (f.id != null) c.on(c.clients, "/api/clients/${f.id}") { update(f.id, body) }
            else c.on(c.clients, "/api/clients/") { create(body) }
            savedId = saved.id.takeIf { it != 0 } ?: f.id
            f.newLogo?.let { uri ->
                val id = savedId ?: return@let
                val file = describe(context, uri)
                val bytes = try {
                    kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { context.contentResolver.openInputStream(uri)?.use { it.readBytes() } }
                } catch (e: Exception) {
                    if (e is kotlinx.coroutines.CancellationException) throw e
                    throw GxError.from(e)
                } ?: return@let
                val part = MultipartBody.Part.createFormData(
                    "file", file.name,
                    bytes.toRequestBody((file.mime ?: "image/*").toMediaTypeOrNull()),
                )
                c.on(c.clients, "/api/clients/$id/logo") { uploadLogo(id, part) }
            }
            _state.update { it.copy(form = null, message = Msg.of(if (f.id != null) "clients.page.updated" else "clients.page.created")) }
            refresh()
        } catch (e: GxError) {
            _state.update { it.copy(form = f.copy(id = savedId, originalName = if (savedId != null) f.name else f.originalName, saving = false), error = e) }
            if (savedId != null && f.id == null) refresh()
        }
    }

    fun askDelete(c: ClientFullDto?) = _state.update { it.copy(confirmDelete = c) }

    /** handleDeleteClient after clients.page.deleteConfirm; the backend refuses while projects are linked. */
    fun confirmDelete() = viewModelScope.launch {
        val target = _state.value.confirmDelete ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(confirmDelete = null) }
        try {
            c.on(c.clients, "/api/clients/${target.id}") { delete(target.id) }
            _state.update { s ->
                s.copy(
                    message = Msg.of("clients.page.deleted", "name" to target.name),
                    form = s.form?.takeIf { it.id != target.id },
                )
            }
            refresh()
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    // LinkingModal

    fun openLinks(client: ClientFullDto) = viewModelScope.launch {
        val c = client() ?: return@launch
        _state.update { it.copy(form = null, links = ClientLinks(client)) }
        try {
            // coroutineScope: a failed read is thrown here, not handed to the view model's scope.
            val (all, ids) = coroutineScope {
                val all = async { c.on(c.clients, "/api/projects") { allProjects() } }
                val linked = async { c.on(c.clients, "/api/clients/${client.id}/projects") { projectsOf(client.id) } }
                all.await() to linked.await().map { it.id }.toSet()
            }
            _state.update { s -> s.copy(links = s.links?.copy(projects = all.sortedBy { it.name.lowercase() }, selected = ids, original = ids, loading = false)) }
        } catch (e: GxError) {
            _state.update { it.copy(links = null, message = Msg.of("clients.page.projectsFetchError", "error" to (e.message ?: ""), error = true), error = e as? GxError.Refused) }
        }
    }

    fun updateLinks(change: (ClientLinks) -> ClientLinks) = _state.update { s -> s.copy(links = s.links?.let(change)) }
    fun closeLinks() = _state.update { s -> if (s.links?.saving == true) s else s.copy(links = null) }

    /** updateClientProjectLinks: set client_id on the newly ticked projects, clear it on the unticked ones. */
    fun saveLinks() = viewModelScope.launch {
        val l = _state.value.links ?: return@launch
        val c = client() ?: return@launch
        _state.update { it.copy(links = l.copy(saving = true)) }
        try {
            coroutineScope {
                val link = (l.selected - l.original).map { id ->
                    async { c.on(c.clients, "/api/projects/$id") { setProjectClient(id, buildJsonObject { put("client_id", l.client.id) }) } }
                }
                val unlink = (l.original - l.selected).map { id ->
                    async { c.on(c.clients, "/api/projects/$id") { setProjectClient(id, buildJsonObject { put("client_id", JsonNull) }) } }
                }
                (link + unlink).awaitAll()
            }
            _state.update { it.copy(links = null, message = Msg.of("clients.page.linksUpdated")) }
            refresh()
        } catch (e: GxError) {
            _state.update {
                it.copy(
                    links = l.copy(saving = false),
                    message = Msg.of("clients.page.linksError", "error" to (e.message ?: ""), error = true),
                    error = e as? GxError.Refused,
                )
            }
        }
    }
}
