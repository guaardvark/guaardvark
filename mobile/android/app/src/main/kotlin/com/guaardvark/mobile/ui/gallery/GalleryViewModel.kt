package com.guaardvark.mobile.ui.gallery

import android.content.Context
import android.content.Intent
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.AwayRetry
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.Lists
import com.guaardvark.mobile.data.SavedLists
import com.guaardvark.mobile.data.isAway
import com.guaardvark.mobile.data.HandOff
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SaveFolder
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.saveToPhone
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.kindOf
import com.guaardvark.mobile.ui.common.PullRefresh
import com.guaardvark.mobile.ui.library.AppMsg
import com.guaardvark.mobile.ui.library.Msg
import com.guaardvark.mobile.ui.library.Transfer
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.util.UUID
import javax.inject.Inject

/** The media kinds the web UI's Media page filters on (desktopView.js MEDIA_KINDS). */
val MEDIA_KINDS = listOf("image", "video", "audio")

data class GalleryUiState(
    val machine: SavedMachine? = null,
    val items: List<FileDto> = emptyList(),
    /** Empty means every media kind (media_only=1). */
    val kinds: Set<String> = emptySet(),
    val search: String = "",
    val hasMore: Boolean = false,
    val loading: Boolean = false,
    val viewing: FileDto? = null,
    val transfers: List<Transfer> = emptyList(),
    val error: GxError? = null,
    val message: Msg? = null,
    /** A next page is loading (the grid's last cell shows it). */
    val appending: Boolean = false,
    /** Set while the grid is the saved copy because the machine did not answer. */
    val savedAt: Long? = null,
    /** Ids of the tiles picked by a long press, to share or save together. */
    val selected: Set<String> = emptySet(),
)

/**
 * The Media page's library (pages/ImagesPage.jsx: FileDesktop with media_only, opening
 * in Thumbnails, newest first) as a grid: every picture, video and sound below the
 * root, a page at a time, filtered by kind and searched on names and prompts.
 */
@HiltViewModel
class GalleryViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val saved: SavedLists,
    away: AwayRetry,
    private val viewerRequest: ViewerRequest,
) : ViewModel() {
    private val _state = MutableStateFlow(GalleryUiState())
    val state: StateFlow<GalleryUiState> = _state.asStateFlow()
    private val _launch = MutableStateFlow<Intent?>(null)
    val launch: StateFlow<Intent?> = _launch.asStateFlow()
    private var loadJob: Job? = null
    val pulls = PullRefresh(viewModelScope)

    init {
        viewModelScope.launch {
            val m = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first() ?: return@launch
            _state.update { it.copy(machine = m, viewing = viewerRequest.take()) }
            showSaved()
            reload()
        }
        // A request made while the page is already open (kept in the back stack) opens it too.
        viewModelScope.launch {
            viewerRequest.pending.collect { f -> if (f != null) _state.update { it.copy(viewing = viewerRequest.take()) } }
        }
        away.retryWhileAway(viewModelScope, { _state.value.savedAt != null }) { load(append = false).join() }
    }

    /** The saved first page for the current kind filter, shown before the network answers. */
    private suspend fun showSaved() {
        val s = _state.value
        val m = s.machine ?: return
        if (s.search.isNotBlank()) return
        val rows = saved.load(m.id, Lists.media(s.kinds), FileDto.serializer())?.items ?: return
        _state.update { it.copy(items = rows, hasMore = rows.size >= PAGE) }
    }

    fun client(): GxClient? = _state.value.machine?.let { connections.client(it) }

    fun consumeLaunch() { _launch.value = null }

    fun reload() = load(append = false)

    /**
     * Pull to refresh: the filter and search shown, read again as far down as the grid has
     * loaded, in one request, so the grid stays where it was and nothing picked is dropped.
     */
    fun pull() = pulls.pull { load(append = false, keepLoaded = true).join() }

    fun loadMore() {
        if (_state.value.hasMore && !_state.value.loading) load(append = true)
    }

    /** files_api.py:browse_folder with recursive=1, fields=media and media_only or kinds, sorted by date, newest first. */
    private fun load(append: Boolean, debounceMs: Long = 0, keepLoaded: Boolean = false): Job {
        loadJob?.cancel()
        return viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            val c = client() ?: return@launch
            val s = _state.value
            val m = s.machine ?: return@launch
            val offset = if (append) s.items.size else 0
            val limit = if (keepLoaded) maxOf(PAGE, (s.items.size + PAGE - 1) / PAGE * PAGE) else PAGE
            _state.update { it.copy(loading = true, appending = append, error = null) }
            try {
                val b = c.on(c.library, "/api/files/browse") {
                    browse(
                        path = "/", fields = "media", recursive = "1",
                        mediaOnly = if (s.kinds.isEmpty()) "1" else null, kinds = s.kinds.takeIf { it.isNotEmpty() }?.sorted()?.joinToString(","),
                        query = s.search.trim().ifEmpty { null }, sortBy = "date", sortDir = "desc", offset = offset, limit = limit,
                    )
                }.data
                val rows = b?.documents.orEmpty()
                if (!append && s.search.isBlank()) saved.save(m.id, Lists.media(s.kinds), rows.take(PAGE), FileDto.serializer())
                _state.update {
                    val items = if (append) (it.items + rows).distinctBy { r -> r.id.toString() } else rows
                    val ids = items.map { r -> r.id.toString() }.toSet()
                    it.copy(items = items, hasMore = b?.hasMore == true, loading = false, appending = false, savedAt = null,
                        selected = if (keepLoaded) it.selected.filterTo(mutableSetOf()) { id -> id in ids } else it.selected)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: GxError) {
                if (e.isAway() && _state.value.items.isNotEmpty()) {
                    val at = saved.load(m.id, Lists.media(s.kinds), FileDto.serializer())?.savedAt
                    _state.update { it.copy(loading = false, appending = false, savedAt = at ?: it.savedAt, hasMore = false) }
                } else {
                    _state.update { it.copy(error = e, loading = false, appending = false) }
                }
            }
        }.also { loadJob = it }
    }

    fun toggleKind(kind: String) = viewModelScope.launch {
        _state.update { it.copy(kinds = if (kind in it.kinds) it.kinds - kind else it.kinds + kind, items = emptyList()) }
        showSaved()
        reload()
    }

    fun allKinds() = viewModelScope.launch {
        _state.update { it.copy(kinds = emptySet(), items = emptyList()) }
        showSaved()
        reload()
    }

    fun setSearch(q: String) {
        _state.update { it.copy(search = q) }
        load(append = false, debounceMs = 300)
    }

    fun view(f: FileDto?) = _state.update { it.copy(viewing = f) }
    fun dismiss() = _state.update { it.copy(error = null, message = null) }
    fun dismissTransfer(id: String) = _state.update { s -> s.copy(transfers = s.transfers.filterNot { it.id == id }) }

    /** Saves the file into Pictures, Movies or Music/Guaardvark by kind. */
    fun save(f: FileDto) = transfer(f) { c, id, progress ->
        saveToPhone(context, c, downloadPath(id), f.filename, kindOf(f), progress)
        _state.update { it.copy(message = Msg(AppMsg.SAVED, mapOf("name" to f.filename, "folder" to SaveFolder.forKind(kindOf(f)).shown))) }
    }

    /** Android's share sheet with the file itself, fetched into the app's cache first; [withPrompt] adds what it was made from as the text. */
    fun share(f: FileDto, withPrompt: Boolean = false) = transfer(f) { c, id, progress ->
        _launch.value = HandOff.shareIntent(
            HandOff.fetch(context, c, downloadPath(id), f.filename, progress), f.filename,
            text = f.prompt?.takeIf { withPrompt && it.isNotBlank() },
        )
    }

    fun toggleSelect(f: FileDto) = _state.update { s ->
        val id = f.id.toString()
        s.copy(selected = if (id in s.selected) s.selected - id else s.selected + id)
    }

    fun clearSelection() = _state.update { it.copy(selected = emptySet()) }

    fun selectedFiles(): List<FileDto> = _state.value.let { s -> s.items.filter { it.id.toString() in s.selected } }

    /** The picked files in one share: each is fetched into the app's cache, then the sheet opens once with all of them. */
    fun shareSelected() {
        val files = selectedFiles().filter { it.intId != null }
        if (files.isEmpty()) return
        if (files.size == 1) { share(files.first()); clearSelection(); return }
        viewModelScope.launch {
            val c = client() ?: return@launch
            val tid = UUID.randomUUID().toString()
            val total = files.sumOf { it.size ?: 0L }.takeIf { it > 0 }
            _state.update { it.copy(transfers = it.transfers + Transfer(tid, files.first().filename, total = total)) }
            var before = 0L
            val err = try {
                val uris = files.mapIndexed { i, f ->
                    // Two files of one name must not overwrite each other in the cache.
                    val uri = HandOff.fetch(context, c, downloadPath(f.intId!!), "${i + 1}_${f.filename}") { d, _ ->
                        _state.update { s -> s.copy(transfers = s.transfers.map { if (it.id == tid) it.copy(done = before + d) else it }) }
                    }
                    before += f.size ?: 0L
                    uri
                }
                _launch.value = HandOff.shareManyIntent(uris, files.map { it.filename })
                null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                GxError.from(e)
            }
            _state.update { s ->
                s.copy(
                    selected = if (err == null) emptySet() else s.selected,
                    transfers = if (err == null) s.transfers.filterNot { it.id == tid } else s.transfers.map { if (it.id == tid) it.copy(finished = true, failed = err) else it },
                )
            }
        }
    }

    private fun transfer(f: FileDto, block: suspend (GxClient, Int, com.guaardvark.mobile.net.TransferProgress) -> Unit) = viewModelScope.launch {
        val c = client() ?: return@launch
        val id = f.intId ?: return@launch
        val tid = UUID.randomUUID().toString()
        _state.update { it.copy(transfers = it.transfers + Transfer(tid, f.filename, total = f.size)) }
        val err = try {
            block(c, id) { d, t -> _state.update { s -> s.copy(transfers = s.transfers.map { if (it.id == tid) it.copy(done = d, total = t ?: it.total) else it }) } }
            null
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            GxError.from(e)
        }
        _state.update { s -> s.copy(transfers = if (err == null) s.transfers.filterNot { it.id == tid } else s.transfers.map { if (it.id == tid) it.copy(finished = true, failed = err) else it }) }
    }

    companion object {
        const val PAGE = 60
    }
}
