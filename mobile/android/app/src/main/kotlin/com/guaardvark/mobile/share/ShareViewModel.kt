package com.guaardvark.mobile.share

import android.content.Context
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.data.ChatRepository
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MACHINE_UPLOAD_LIMIT_BYTES
import com.guaardvark.mobile.net.ProjectDto
import com.guaardvark.mobile.net.SessionDto
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import javax.inject.Inject

/** Where shared content goes. */
sealed interface ShareDestination {
    data object NewChat : ShareDestination
    data class Chat(val sessionId: String) : ShareDestination
    /** The machine's documents: the library root, or a project (files_api.py:upload_file project_id). */
    data class Documents(val projectId: Int? = null) : ShareDestination
}

data class ShareUiState(
    val content: SharedContent = SharedContent(),
    val files: List<LocalFile> = emptyList(),
    val machines: List<SavedMachine> = emptyList(),
    val machine: SavedMachine? = null,
    val destination: ShareDestination = ShareDestination.NewChat,
    val sessions: List<SessionDto> = emptyList(),
    val projects: List<ProjectDto> = emptyList(),
    val listsError: GxError? = null,
    val loaded: Boolean = false,
) {
    /** Files over the machine's 100 MB request limit; they cannot be sent and are named before sending. */
    val tooLarge: List<LocalFile> get() = files.filter { (it.size ?: 0) > MACHINE_UPLOAD_LIMIT_BYTES }
    val canSend: Boolean get() = machine != null && !content.isEmpty && tooLarge.isEmpty()
}

/** What the share screen hands to the activity once the person confirms. */
sealed interface ShareOutcome {
    /** Open the chat ([session] null for a new one) on [machineId]; the content waits in [ShareInbox]. */
    data class OpenChat(val machineId: String, val session: String?) : ShareOutcome
    /** The upload service was started. */
    data class Uploading(val machine: SavedMachine) : ShareOutcome
}

/**
 * The share sheet target: pick the machine and where the content goes (a new or
 * existing chat, or documents with an optional project), then send. Nothing
 * leaves the phone before the person taps Send.
 */
@HiltViewModel
class ShareViewModel @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: MachineStore,
    private val connections: Connections,
    private val chats: ChatRepository,
) : ViewModel() {
    private val _state = MutableStateFlow(ShareUiState())
    val state: StateFlow<ShareUiState> = _state.asStateFlow()

    fun receive(content: SharedContent) {
        if (_state.value.loaded) return
        viewModelScope.launch {
            val files = withContext(Dispatchers.IO) { content.uris.map { describe(context, it) } }
            val machines = store.machines.first()
            val selected = combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()
            // A plain note or link goes to chat by default; files go to documents.
            val dest = if (content.uris.isEmpty()) ShareDestination.NewChat else ShareDestination.Documents()
            _state.update { it.copy(content = content, files = files, machines = machines, machine = selected, destination = dest, loaded = true) }
            selected?.let { loadLists(it) }
        }
    }

    fun pickMachine(m: SavedMachine) {
        _state.update { it.copy(machine = m, sessions = emptyList(), projects = emptyList(), listsError = null,
            destination = if (it.destination is ShareDestination.Chat) ShareDestination.NewChat else if (it.destination is ShareDestination.Documents) ShareDestination.Documents() else it.destination) }
        loadLists(m)
    }

    fun pickDestination(d: ShareDestination) = _state.update { it.copy(destination = d) }

    /** Recent chats and the projects, for the two pickers; a refusal is shown, the rest still works. */
    private fun loadLists(m: SavedMachine) = viewModelScope.launch {
        val c = connections.client(m)
        try {
            val sessions = c.on(c.chat, "/api/enhanced-chat/sessions") { sessions(limit = 20) }.sessions
            val projects = runCatching { c.on(c.library, "/api/projects") { projects() } }.getOrDefault(emptyList())
            _state.update { if (it.machine?.id == m.id) it.copy(sessions = sessions, projects = projects) else it }
        } catch (e: GxError) {
            _state.update { if (it.machine?.id == m.id) it.copy(listsError = e) else it }
        }
    }

    /** Sends: chat content waits in [ShareInbox] for the chat screen; documents go to [ShareUploadService]. */
    suspend fun send(): ShareOutcome? {
        val s = _state.value
        val m = s.machine ?: return null
        if (!s.canSend) return null
        store.select(m.id)
        return when (val d = s.destination) {
            is ShareDestination.Documents -> {
                val textFile = s.content.fullText?.let { writeText(it, s.content.isLink) }
                ShareUploadService.start(context, m.id, d.projectId, s.content.uris, textFile)
                ShareOutcome.Uploading(m)
            }
            ShareDestination.NewChat, is ShareDestination.Chat -> {
                ShareInbox.put(PendingChatShare(m.id, s.content.fullText, s.files))
                ShareOutcome.OpenChat(m.id, (d as? ShareDestination.Chat)?.sessionId)
            }
        }
    }

    /** Shared text becomes a .txt document ("Shared note 2026-10-31 14.05.txt" or "Shared link …"), in the cache until uploaded; one whose upload failed is kept a week. */
    private suspend fun writeText(text: String, link: Boolean): File = withContext(Dispatchers.IO) {
        val dir = File(context.cacheDir, "share-text").apply { mkdirs() }
        dir.listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > KEEP_FAILED_MS }?.forEach { it.deleteRecursively() }
        val stamp = SimpleDateFormat("yyyy-MM-dd HH.mm", Locale.ROOT).format(Date())
        val name = "${if (link) "Shared link" else "Shared note"} $stamp.txt"
        File(File(dir, UUID.randomUUID().toString()).apply { mkdirs() }, name).apply { writeText(text) }
    }

    private companion object {
        const val KEEP_FAILED_MS = 7L * 24 * 60 * 60 * 1000
    }
}
