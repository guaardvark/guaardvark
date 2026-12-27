package com.guaardvark.mobile.ui.notes

import com.guaardvark.mobile.ui.common.SearchField
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.PushPin
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.Note
import com.guaardvark.mobile.net.NoteText
import com.guaardvark.mobile.net.NotesBoard
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.errorText
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject
import java.time.Instant
import javax.inject.Inject

enum class SaveState { SAVING, SAVED, FAILED }

data class NotesUiState(
    val loading: Boolean = true,
    val open: List<Note> = emptyList(),
    val closed: List<Note> = emptyList(),
    val editing: String? = null,
    val save: SaveState? = null,
    val error: GxError? = null,
    val search: String = "",
)

/**
 * Notes (StickyNotesPage.jsx) as a list and an editor. Every change reads the board fresh and
 * writes it back with only that change, so the web UI's layout, colours and other notes survive.
 */
@HiltViewModel
class NotesViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(NotesUiState())
    val state: StateFlow<NotesUiState> = _state.asStateFlow()
    private var machine: SavedMachine? = null
    private val writes = Mutex()
    private var pending: Job? = null
    /** Edits the machine does not have yet, by note id; they outlive a failed save, a closed note and this screen. */
    private val unsaved = MutableStateFlow<Map<String, Edited>>(emptyMap())
    private var loading: Job? = null
    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    private suspend fun client(): GxClient? {
        val m = machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            ?.also { machine = it } ?: return null
        return connections.client(m)
    }

    init { load() }

    private suspend fun read(c: GxClient): JsonObject = try {
        // Never saved: a bare null, which is an empty board.
        c.on(c.notes, "/api/state/sticky-notes") { get() } as? JsonObject ?: JsonObject(emptyMap())
    } catch (e: GxError.Server) {
        // 404 before the first save: an empty board.
        if (e.status == 404) JsonObject(emptyMap()) else throw e
    } catch (e: GxError.NotFound) {
        JsonObject(emptyMap())
    }

    private fun show(doc: JsonObject) = _state.update { it.copy(loading = false, open = NotesBoard.open(doc).map(::withEdits), closed = NotesBoard.closed(doc), error = null) }

    private fun withEdits(n: Note): Note = unsaved.value[n.id]?.let { n.copy(title = it.title, html = it.html) } ?: n

    /** Pull to refresh, and Retry: the board read again. */
    fun pull() = pulls.pull { load().join() }

    /** Reads the board; a newer read replaces one still under way. */
    fun load(): Job {
        loading?.cancel()
        return readBoard().also { loading = it }
    }

    private fun readBoard() = viewModelScope.launch {
        val c = client() ?: return@launch
        saveEdits()
        try { show(read(c)) } catch (e: GxError) { _state.update { it.copy(loading = false, error = e) } }
    }

    /** True when the machine took the change. */
    private suspend fun change(op: (JsonObject, String) -> JsonObject): Boolean = writes.withLock {
        val c = client() ?: return@withLock false
        _state.update { it.copy(save = SaveState.SAVING) }
        try {
            val next = op(read(c), Instant.now().toString())
            c.on(c.notes, "/api/state/sticky-notes") { save(next) }
            show(next)
            _state.update { it.copy(save = SaveState.SAVED) }
            true
        } catch (e: GxError) {
            _state.update { it.copy(save = SaveState.FAILED, error = e as? GxError.Refused ?: it.error) }
            false
        }
    }

    /** Sends every edit the machine lacks; one typed over meanwhile stays for the next save. */
    private suspend fun saveEdits() {
        val edits = unsaved.value
        if (edits.isEmpty()) return
        val saved = change { d, now -> edits.entries.fold(d) { doc, (id, e) -> NotesBoard.edit(doc, id, e.title, e.html, now) } }
        if (saved) unsaved.update { m -> m.filterNot { (id, e) -> edits[id] === e } }
    }

    fun search(q: String) = _state.update { it.copy(search = q) }

    /** Opens a note, or the list with null; leaving a note saves it without the typing pause. */
    fun open(id: String?) {
        _state.update { it.copy(editing = id, save = null) }
        if (unsaved.value.isEmpty()) return
        pending?.cancel()
        pending = viewModelScope.launch { saveEdits() }
    }

    fun add() = viewModelScope.launch {
        val id = NotesBoard.newId(System.currentTimeMillis())
        change { d, now -> NotesBoard.add(d, id, "", "", now) }
        _state.update { it.copy(editing = id) }
    }

    /** The web UI saves 500 ms after typing stops; so does the phone. */
    fun edit(id: String, title: String, plain: String, original: Note) {
        val html = if (plain == NoteText.toPlain(original.html)) original.html else NoteText.toHtml(plain)
        unsaved.update { it + (id to Edited(title, html)) }
        // The list, and the editor after the phone is turned, show what was typed rather than what was saved.
        _state.update { s -> s.copy(open = s.open.map(::withEdits)) }
        pending?.cancel()
        pending = viewModelScope.launch {
            delay(500)
            saveEdits()
        }
    }

    fun delete(id: String) = viewModelScope.launch {
        pending?.cancel()
        unsaved.update { it - id }
        change { d, now -> NotesBoard.delete(d, id, now) }
        _state.update { it.copy(editing = null) }
    }

    fun reopen(id: String) = viewModelScope.launch { change { d, now -> NotesBoard.reopen(d, id, now) } }

    override fun onCleared() {
        // The screen is gone and its scope with it: the last words go out on their own.
        if (unsaved.value.isNotEmpty()) flushScope.launch { saveEdits() }
    }

    private class Edited(val title: String, val html: String)

    private companion object {
        val flushScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}

data class NotesActions(
    val open: (String?) -> Unit = {},
    val add: () -> Unit = {},
    val edit: (String, String, String, Note) -> Unit = { _, _, _, _ -> },
    val delete: (String) -> Unit = {},
    val reopen: (String) -> Unit = {},
    val search: (String) -> Unit = {},
    val retry: () -> Unit = {},
    val addKey: () -> Unit = {},
)

@Composable
fun NotesScreen(onAddKey: () -> Unit, vm: NotesViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val refreshing by vm.pulls.refreshing.collectAsStateWithLifecycle()
    BackHandler(state.editing != null) { vm.open(null) }
    NotesContent(state, NotesActions(
        open = vm::open, add = { vm.add() }, edit = vm::edit, delete = { vm.delete(it) }, reopen = { vm.reopen(it) },
        search = vm::search, retry = { vm.pull() }, addKey = onAddKey,
    ), refreshing)
}

@Composable
fun NotesContent(state: NotesUiState, actions: NotesActions, refreshing: Boolean = false) {
    val editing = state.editing?.let { id -> state.open.firstOrNull { it.id == id } }
    if (editing != null) {
        NoteEditor(editing, state.save, actions)
        return
    }
    val q = state.search.trim().lowercase()
    fun match(n: Note) = q.isEmpty() || n.title.lowercase().contains(q) || NoteText.toPlain(n.html).lowercase().contains(q)
    com.guaardvark.mobile.ui.common.RefreshBox(refreshing, actions.retry, Modifier.fillMaxSize()) {
    LazyColumn(Modifier.fillMaxSize().testTag("notes"), contentPadding = PaddingValues(vertical = 8.dp)) {
        item {
            Row(Modifier.padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                SearchField(state.search, actions.search, tr("notes.toolbar.searchPlaceholder"), Modifier.weight(1f))
                IconButton(onClick = actions.add, modifier = Modifier.testTag("addNote")) { Icon(Icons.Default.Add, tr("notes.toolbar.addNote")) }
            }
        }
        state.error?.let { e ->
            item {
                Column(Modifier.padding(12.dp)) {
                    if (e is GxError.Refused) RefusalNotice(e, actions.addKey) else Text(errorText(e), color = MaterialTheme.colorScheme.error)
                    TextButton(onClick = actions.retry) { Text(tr("common.retry")) }
                }
            }
        }
        if (state.loading) item { Text(tr("notes.loading"), Modifier.padding(16.dp)) }
        if (!state.loading && state.error == null && state.open.isEmpty() && state.closed.isEmpty()) {
            item { Text(tr("clients.page.noNotes"), Modifier.padding(16.dp).testTag("notesEmpty"), color = MaterialTheme.colorScheme.onSurfaceVariant) }
        }
        items(state.open.filter(::match), key = { it.id }) { n -> NoteRow(n) { actions.open(n.id) } }
        val closed = state.closed.filter(::match)
        if (closed.isNotEmpty()) {
            item { Text(tr("notes.closed.heading"), Modifier.padding(16.dp).semantics { heading() }, style = MaterialTheme.typography.titleSmall) }
            items(closed, key = { "closed-" + it.id }) { n ->
                Row(Modifier.fillMaxWidth().padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(n.title.ifBlank { preview(n) }, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton(onClick = { actions.reopen(n.id) }) { Text(stringResource(R.string.notes_reopen)) }
                }
            }
        }
    }
    }
}

@Composable
private fun preview(n: Note): String = NoteText.toPlain(n.html).lineSequence().firstOrNull { it.isNotBlank() }?.take(200) ?: tr("notes.emptyNote")

@Composable
private fun NoteRow(n: Note, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).heightIn(min = 56.dp).padding(horizontal = 16.dp, vertical = 10.dp).testTag("note-${n.id}"), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(n.title.ifBlank { tr("notes.untitled") }, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(preview(n), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        if (n.pinned) Icon(Icons.Default.PushPin, tr("notes.menu.unpin"), Modifier.padding(start = 8.dp))
    }
    HorizontalDivider(thickness = 0.5.dp, color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
private fun NoteEditor(n: Note, save: SaveState?, actions: NotesActions) {
    var title by remember(n.id) { mutableStateOf(n.title) }
    var body by remember(n.id) { mutableStateOf(NoteText.toPlain(n.html)) }
    var confirmDelete by remember { mutableStateOf(false) }
    // The note as opened: unchanged text keeps its web formatting when the title alone changes.
    val original = remember(n.id) { n }
    LaunchedEffect(title, body) {
        if (title != original.title || body != NoteText.toPlain(original.html)) actions.edit(n.id, title, body, original)
    }
    Column(Modifier.fillMaxSize().padding(12.dp).testTag("noteEditor"), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { actions.open(null) }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, tr("notes.note.close")) }
            Text(
                when (save) { SaveState.SAVING -> tr("notes.toolbar.saving"); SaveState.SAVED -> tr("notes.toolbar.allSaved"); SaveState.FAILED -> tr("notes.toolbar.saveFailed"); null -> "" },
                Modifier.weight(1f), style = MaterialTheme.typography.labelMedium,
                color = if (save == SaveState.FAILED) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Box {
                var menu by remember { mutableStateOf(false) }
                IconButton(onClick = { menu = true }, modifier = Modifier.testTag("noteMenu")) { Icon(Icons.Default.MoreVert, tr("common.open")) }
                androidx.compose.material3.DropdownMenu(menu, { menu = false }) {
                    androidx.compose.material3.DropdownMenuItem({ Text(tr("notes.actions.delete")) },
                        { menu = false; confirmDelete = true }, modifier = Modifier.testTag("deleteNote"))
                }
            }
        }
        OutlinedTextField(title, { title = it }, Modifier.fillMaxWidth().testTag("noteTitle"), placeholder = { Text(tr("notes.renameDialog.placeholder")) }, singleLine = true)
        OutlinedTextField(body, { body = it }, Modifier.fillMaxWidth().weight(1f).testTag("noteBody"), placeholder = { Text(tr("notes.note.bodyPlaceholder")) })
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            text = { Text(stringResource(R.string.notes_delete_confirm, title.ifBlank { tr("notes.untitled") })) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; actions.delete(n.id) }, modifier = Modifier.testTag("confirmDeleteNote")) { Text(tr("notes.actions.delete")) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(tr("notes.actions.cancel")) } },
        )
    }
}
