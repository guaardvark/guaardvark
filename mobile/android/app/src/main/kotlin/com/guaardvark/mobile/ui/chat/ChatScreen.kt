package com.guaardvark.mobile.ui.chat

import com.guaardvark.mobile.data.isDemo
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.draw.clip
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.background
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.BasicTextField
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.AttachFile
import androidx.compose.material.icons.filled.Image
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.R
import com.guaardvark.mobile.chat.ApprovalAnswer
import com.guaardvark.mobile.chat.ApprovalCard
import com.guaardvark.mobile.chat.ToolCallState
import com.guaardvark.mobile.chat.ToolRisk
import com.guaardvark.mobile.data.ChatRepository
import com.guaardvark.mobile.data.ChatSessionEntity
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.ui.common.edgeFade
import com.guaardvark.mobile.ui.common.pickable
import com.guaardvark.mobile.i18n.tr
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.ui.common.RefusalNotice
import com.guaardvark.mobile.ui.common.StrongAuthResult
import com.guaardvark.mobile.ui.common.errorText
import com.guaardvark.mobile.ui.common.rememberStrongAuth
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import javax.inject.Inject

@HiltViewModel
class ChatsViewModel @Inject constructor(
    private val store: MachineStore,
    private val repo: ChatRepository,
    private val archive: com.guaardvark.mobile.data.ChatArchive,
) : ViewModel() {
    val machine: StateFlow<SavedMachine?> = combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }
        .stateIn(viewModelScope, SharingStarted.Eagerly, null)

    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    val sessions: StateFlow<List<ChatSessionEntity>> = machine.flatMapLatest { m -> m?.let { repo.cachedSessions(it) } ?: emptyFlow() }
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptyList())

    /** The sessions this phone archived on the current machine. */
    @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
    val archived: StateFlow<Set<String>> = machine.flatMapLatest { m -> m?.let { archive.archived(it.id) } ?: kotlinx.coroutines.flow.flowOf(emptySet()) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, emptySet())

    private val _error = kotlinx.coroutines.flow.MutableStateFlow<GxError?>(null)
    val error: StateFlow<GxError?> = _error

    private val _loaded = kotlinx.coroutines.flow.MutableStateFlow(false)
    /** True once the machine answered, or refused, or there is none to ask. */
    val loaded: StateFlow<Boolean> = _loaded

    private var loading: kotlinx.coroutines.Job? = null
    val pulls = com.guaardvark.mobile.ui.common.PullRefresh(viewModelScope)

    /** Pull to refresh: the session list read again from the machine. */
    fun pull() = pulls.pull { refresh().join() }

    /** Reads the sessions; a read already under way is the answer. */
    fun refresh(): kotlinx.coroutines.Job {
        loading?.takeIf { it.isActive }?.let { return it }
        return viewModelScope.launch {
            val m = machine.value
                ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { x -> x.id == s } ?: l.firstOrNull() }.first()
                ?: run { _loaded.value = true; return@launch }
            _error.value = try { repo.refreshSessions(m); null } catch (e: GxError) { e }
            _loaded.value = true
        }.also { loading = it }
    }

    fun setArchived(sessionIds: Collection<String>, archived: Boolean) {
        val m = machine.value ?: return
        archive.set(m.id, sessionIds, archived)
    }

    /** Deletes the chats and their messages on the machine; stops at the first refusal and shows it. */
    fun delete(sessionIds: Collection<String>) = viewModelScope.launch {
        val m = machine.value ?: return@launch
        for (id in sessionIds) {
            try { repo.deleteSession(m, id); archive.forget(m.id, listOf(id)) } catch (e: GxError) { _error.value = e; break }
        }
    }
}

/** What the chat list can do; the screen is stateless for its tests. */
data class ChatsActions(
    val open: (String) -> Unit = {},
    val create: () -> Unit = {},
    val refresh: () -> Unit = {},
    val addKey: () -> Unit = {},
    val archive: (Collection<String>, Boolean) -> Unit = { _, _ -> },
    val delete: (Collection<String>) -> Unit = {},
)

/** The chat sessions on the current machine, newest first. */
@Composable
fun ChatsScreen(onOpen: (String) -> Unit, onAddKey: (String) -> Unit, vm: ChatsViewModel = hiltViewModel()) {
    val sessions by vm.sessions.collectAsStateWithLifecycle()
    val archived by vm.archived.collectAsStateWithLifecycle()
    val error by vm.error.collectAsStateWithLifecycle()
    val machine by vm.machine.collectAsStateWithLifecycle()
    val pulling by vm.pulls.refreshing.collectAsStateWithLifecycle()
    val loaded by vm.loaded.collectAsStateWithLifecycle()
    LaunchedEffect(machine?.id) { vm.refresh() }
    ChatsContent(
        sessions, archived, error, pulling,
        ChatsActions(
            open = onOpen, create = { onOpen("new") }, refresh = { vm.pull() }, addKey = { machine?.let { onAddKey(it.id) } },
            archive = vm::setArchived, delete = { vm.delete(it) },
        ),
        loaded,
    )
}

/**
 * The chat list as the phone's own messaging apps have it: swipe a chat either way to archive it
 * (Undo brings it back), press and hold to pick several, then Archive or Delete them from the bar.
 * Archived chats are one tap away under Archived. Delete asks first and says it removes the
 * messages from the machine.
 */
@Composable
fun ChatsContent(
    sessions: List<ChatSessionEntity>,
    archived: Set<String>,
    error: GxError?,
    pulling: Boolean,
    actions: ChatsActions,
    /** False until the machine answered once, so an empty list is not called empty too early. */
    loaded: Boolean = true,
) {
    var showArchived by rememberSaveable { mutableStateOf(false) }
    var picked by rememberSaveable { mutableStateOf(emptySet<String>()) }
    var confirmDelete by remember { mutableStateOf<Set<String>?>(null) }
    // The chats the last swipe or Archive moved, for Undo.
    var undo by remember { mutableStateOf<Pair<Set<String>, Boolean>?>(null) }
    val shown = sessions.filter { (it.sessionId in archived) == showArchived }
    // Picks that left the list (archived, deleted, another view) are dropped.
    val livePicked = picked.intersect(shown.map { it.sessionId }.toSet())
    fun toggle(id: String) { picked = if (id in livePicked) livePicked - id else livePicked + id }
    fun move(ids: Set<String>) {
        actions.archive(ids, !showArchived)
        undo = ids to !showArchived
        picked = emptySet()
    }
    androidx.activity.compose.BackHandler(enabled = livePicked.isNotEmpty()) { picked = emptySet() }
    Column(Modifier.fillMaxSize()) {
        if (livePicked.isNotEmpty()) {
            com.guaardvark.mobile.ui.common.SelectionBar(
                livePicked.size, onClose = { picked = emptySet() },
                onSelectAll = { picked = shown.map { it.sessionId }.toSet() }.takeIf { livePicked.size < shown.size },
            ) {
                com.guaardvark.mobile.ui.common.SelectionAction(
                    stringResource(if (showArchived) R.string.chat_unarchive else R.string.chat_archive), "archivePicked",
                ) { move(livePicked) }
                com.guaardvark.mobile.ui.common.SelectionAction(com.guaardvark.mobile.ui.common.deleteWord(), "deletePicked") { confirmDelete = livePicked }
            }
        } else if (showArchived || archived.any { id -> sessions.any { it.sessionId == id } }) {
            // Chats and Archived: shown once something is archived, so a first-time list stays plain.
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(!showArchived, { showArchived = false; picked = emptySet() }, label = { Text(tr("navigation.items.chat")) }, modifier = Modifier.testTag("chatsMain"))
                FilterChip(showArchived, { showArchived = true; picked = emptySet() }, label = {
                    Text(stringResource(R.string.chat_archived_count, sessions.count { it.sessionId in archived }))
                }, modifier = Modifier.testTag("chatsArchived"))
            }
        }
        Box(Modifier.weight(1f)) {
            com.guaardvark.mobile.ui.common.RefreshBox(pulling, actions.refresh, Modifier.fillMaxSize()) {
                LazyColumn(Modifier.fillMaxSize().testTag("chatSessions"), contentPadding = PaddingValues(bottom = 96.dp)) {
                    item {
                        when (error) {
                            null -> Unit
                            is GxError.Refused -> RefusalNotice(error, actions.addKey, Modifier.padding(16.dp))
                            else -> Text(errorText(error), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(16.dp))
                        }
                    }
                    if (showArchived && shown.isEmpty()) item {
                        Text(stringResource(R.string.chat_archived_empty), Modifier.padding(16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                    if (loaded && !showArchived && shown.isEmpty() && error == null) item {
                        Column(Modifier.fillMaxWidth().padding(32.dp).testTag("chatsEmpty"), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
                            if (sessions.isEmpty()) Text(stringResource(R.string.chats_empty), color = MaterialTheme.colorScheme.onSurfaceVariant)
                            Button(onClick = actions.create, modifier = Modifier.testTag("newChat")) { Text(stringResource(R.string.chats_new)) }
                        }
                    }
                    items(shown, key = { it.sessionId }) { s ->
                        com.guaardvark.mobile.ui.common.SwipeToArchive(showArchived, enabled = livePicked.isEmpty(), onSwipe = { move(setOf(s.sessionId)) }) {
                            ListItem(
                                headlineContent = { Text(plainPreview(s.preview).ifEmpty { s.sessionId.take(8) }, maxLines = 2, overflow = TextOverflow.Ellipsis) },
                                supportingContent = { Text(plainPreview(s.responsePreview), maxLines = 1, overflow = TextOverflow.Ellipsis) },
                                modifier = Modifier.fillMaxWidth()
                                    .pickable(s.sessionId in livePicked, livePicked.isNotEmpty(), onOpen = { actions.open(s.sessionId) }, onToggle = { toggle(s.sessionId) })
                                    .testTag("chat-${s.sessionId}"),
                                colors = if (s.sessionId in livePicked) androidx.compose.material3.ListItemDefaults.colors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
                                else androidx.compose.material3.ListItemDefaults.colors(),
                            )
                        }
                        HorizontalDivider()
                    }
                }
            }
            undo?.let { (ids, toArchive) ->
                androidx.compose.runtime.LaunchedEffect(ids, toArchive) { kotlinx.coroutines.delay(UNDO_MS); undo = null }
                Row(
                    Modifier.align(Alignment.BottomCenter).padding(12.dp).fillMaxWidth()
                        .background(MaterialTheme.colorScheme.inverseSurface, RoundedCornerShape(10.dp)).padding(start = 16.dp)
                        .testTag("archiveUndoBar"),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        androidx.compose.ui.res.pluralStringResource(if (toArchive) R.plurals.chats_archived else R.plurals.chats_unarchived, ids.size, ids.size),
                        Modifier.weight(1f), color = MaterialTheme.colorScheme.inverseOnSurface,
                    )
                    TextButton(onClick = { actions.archive(ids, !toArchive); undo = null }, modifier = Modifier.testTag("archiveUndo")) {
                        Text(tr("imageEdit.area.undo"), color = MaterialTheme.colorScheme.inversePrimary)
                    }
                }
            }
        }
    }
    confirmDelete?.let { ids ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            title = { Text(androidx.compose.ui.res.pluralStringResource(R.plurals.chats_delete_title, ids.size, ids.size)) },
            text = { Text(androidx.compose.ui.res.pluralStringResource(R.plurals.chats_delete_body, ids.size, ids.size)) },
            confirmButton = {
                TextButton(onClick = { actions.delete(ids); picked = emptySet(); confirmDelete = null }, modifier = Modifier.testTag("confirmDeleteChats")) {
                    Text(com.guaardvark.mobile.ui.common.deleteWord())
                }
            },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text(tr("common.cancel")) } },
        )
    }
}

private const val UNDO_MS = 5_000L

/** Everything the conversation screen can ask for. */
data class ChatActions(
    val send: (String) -> Unit = {},
    val stop: () -> Unit = {},
    val answer: (ToolCallState, ApprovalCard, ApprovalAnswer) -> Unit = { _, _, _ -> },
    val plan: PlanActions = PlanActions(),
    val planMode: (Boolean) -> Unit = {},
    val model: (String) -> Unit = {},
    val pickImages: () -> Unit = {},
    val pickDocument: () -> Unit = {},
    val removeAttachment: (String) -> Unit = {},
    val dismissError: () -> Unit = {},
    val addKey: () -> Unit = {},
    val consumePrefill: () -> Unit = {},
    val consumeUnsent: () -> Unit = {},
    /** Opens the screen that adds a computer. */
    val addMachine: () -> Unit = {},
    /** Opens the live connection again after it was [SocketState.Lost]. */
    val reconnect: () -> Unit = {},
)

/** The voice controls a chat shows: the composer's mic, and in the Voice tool the large panel. */
data class VoiceSlots(
    val state: com.guaardvark.mobile.voice.VoiceState,
    val settings: com.guaardvark.mobile.voice.VoiceSettings,
    val actions: com.guaardvark.mobile.ui.voice.VoiceActions,
    val gate: com.guaardvark.mobile.ui.voice.MicGate,
    val panel: Boolean = false,
    val onSettings: () -> Unit = {},
)

/** A chat. [voiceMode] is Chat's Voice tool: the same conversation with a large mic above it. */
@Composable
fun ChatScreen(onAddKey: (String) -> Unit, voiceMode: Boolean = false, vm: ChatViewModel = hiltViewModel()) {
    val state by vm.state.collectAsStateWithLifecycle()
    val voiceState by vm.voice.collectAsStateWithLifecycle()
    val voiceSettings by vm.voiceSettings.collectAsStateWithLifecycle()
    val micGate = com.guaardvark.mobile.ui.voice.rememberMicGate()
    var voiceSheet by remember { mutableStateOf(false) }
    // This chat takes the mic's transcripts while it is on screen (the web UI's voice sink).
    androidx.compose.runtime.DisposableEffect(state.machine?.id) {
        vm.attachVoice()
        onDispose { vm.detachVoice() }
    }
    val voiceActions = com.guaardvark.mobile.ui.voice.VoiceActions(
        pressStart = vm::voicePressStart,
        holdConfirmed = { vm.voiceHoldConfirmed() },
        pressEnd = { vm.voicePressEnd() },
        stop = { vm.voiceStop() },
        stopSpeaking = { vm.voiceStopSpeaking() },
        clearNotice = vm::voiceClearNotice,
        settings = { t -> vm.updateVoiceSettings(t) },
    )
    val voice = VoiceSlots(voiceState, voiceSettings, voiceActions, micGate, panel = voiceMode, onSettings = { voiceSheet = true })
    if (voiceSheet) {
        com.guaardvark.mobile.ui.voice.VoiceSettingsSheet(voiceState, voiceSettings, voiceActions, onClose = { voiceSheet = false })
    }
    val context = LocalContext.current
    val strongAuth = rememberStrongAuth()
    var authMessage by remember { mutableStateOf<String?>(null) }
    val authTitle = stringResource(R.string.strong_auth_title)
    val unavailable = stringResource(R.string.strong_auth_unavailable)
    val failed = stringResource(R.string.strong_auth_failed)

    val machine = state.machine
    // Pictures load through the machine's own client: its key, cookie and home-network checks.
    val loader = remember(machine?.id) {
        machine?.let { m -> com.guaardvark.mobile.ui.gallery.mediaCaches(context).imageLoader(m.id, vm.client(m)) }
    }
    val images = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(ATTACHMENT_MAX_IMAGES)) { uris ->
        uris.forEach { uri -> vm.addPicture(pickedFile(context, uri).name) { readAll(context, uri) } }
    }
    val document = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri ?: return@rememberLauncherForActivityResult
        val f = pickedFile(context, uri)
        if (f.mime?.startsWith("image/") == true) vm.addPicture(f.name) { readAll(context, uri) }
        else vm.addDocumentStream(f.name, f.size, f.mime) {
            context.contentResolver.openInputStream(uri) ?: throw java.io.FileNotFoundException(f.name)
        }
    }

    // Content shared from another app (share/ShareActivity): text into the composer, pictures attached, other files uploaded.
    val pendingShare by com.guaardvark.mobile.share.ShareInbox.state.collectAsStateWithLifecycle()
    LaunchedEffect(machine?.id, state.sessionId, pendingShare) {
        val m = machine ?: return@LaunchedEffect
        if (state.sessionId == null) return@LaunchedEffect
        val share = com.guaardvark.mobile.share.ShareInbox.take(m.id) ?: return@LaunchedEffect
        share.text?.let { vm.prefill(it) }
        // take() changes pendingShare and so ends this effect: the reading belongs to the view model.
        share.files.forEach { f ->
            if (f.mime?.startsWith("image/") == true) {
                vm.addPicture(f.name) { readAll(context, f.uri) }
            } else {
                vm.addDocumentStream(f.name, f.size, f.mime) { context.contentResolver.openInputStream(f.uri) ?: throw java.io.FileNotFoundException(f.name) }
            }
        }
    }

    val actions = ChatActions(
        send = vm::send,
        stop = vm::stop,
        answer = { tc, card, answer ->
            val calls = state.live?.toolCalls.orEmpty()
            if (ToolRisk.batchNeedsStrongAuth(calls, tc.tool, card, answer)) {
                val subject = ToolRisk.batch(calls, card).map { it.tool }.distinct().ifEmpty { listOf(tc.tool) }.joinToString()
                strongAuth.request(authTitle, subject) { r ->
                    when (r) {
                        StrongAuthResult.PASSED -> vm.answerApproval(tc.tool, card, answer)
                        StrongAuthResult.FAILED -> authMessage = failed
                        StrongAuthResult.UNAVAILABLE -> authMessage = unavailable
                    }
                }
            } else {
                vm.answerApproval(tc.tool, card, answer)
            }
        },
        plan = PlanActions(
            approve = { plan, mode ->
                // Allowing the plan's own tools for the run grants every tool it names; one that
                // runs code needs the same proof as an approval card for it.
                if (mode == "allow_plan_tools" && plan.tools.any { it in ToolRisk.RUNS_CODE }) {
                    strongAuth.request(authTitle, plan.tools.joinToString()) { r ->
                        when (r) {
                            StrongAuthResult.PASSED -> vm.approvePlan(plan, mode)
                            StrongAuthResult.FAILED -> authMessage = failed
                            StrongAuthResult.UNAVAILABLE -> authMessage = unavailable
                        }
                    }
                } else vm.approvePlan(plan, mode)
            },
            reject = vm::rejectPlan,
            cont = vm::continuePlan,
            replan = vm::replan,
            keepPlanning = vm::keepPlanning,
            edit = vm::editPlan,
            stop = vm::stop,
        ),
        planMode = { vm.setPlanMode(it) },
        model = { vm.selectModel(it) },
        pickImages = { images.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
        pickDocument = { document.launch(arrayOf("*/*")) },
        removeAttachment = vm::removeAttachment,
        dismissError = vm::dismissError,
        addKey = { machine?.let { onAddKey(it.id) } },
        consumePrefill = vm::consumePrefill,
        consumeUnsent = vm::consumeUnsent,
        addMachine = {
            context.startActivity(
                android.content.Intent(context, com.guaardvark.mobile.MainActivity::class.java)
                    .addFlags(android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP or android.content.Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    .putExtra(com.guaardvark.mobile.notify.Notifier.EXTRA_ROUTE, "machines/add"),
            )
        },
        reconnect = vm::reconnect,
    )
    val media = com.guaardvark.mobile.ui.gallery.rememberMachineMedia(machine?.id, machine?.let { vm.client(it) })
    CompositionLocalProvider(
        LocalUrlResolver provides { url -> machine?.let { vm.client(it).resolve(url) } ?: url },
        LocalMachineImageLoader provides loader,
        com.guaardvark.mobile.ui.gallery.LocalMachineMedia provides media,
    ) {
        ChatContent(state, actions, voice)
    }
    authMessage?.let { msg ->
        AlertDialog(
            onDismissRequest = { authMessage = null },
            text = { Text(msg) },
            confirmButton = { TextButton(onClick = { authMessage = null }) { Text(stringResource(android.R.string.ok)) } },
        )
    }
}

/** What the system says about a picked file; an app that refuses to say still leaves a name to show. */
private fun pickedFile(context: android.content.Context, uri: Uri): com.guaardvark.mobile.data.LocalFile =
    runCatching { com.guaardvark.mobile.data.describe(context, uri) }
        .getOrElse { com.guaardvark.mobile.data.LocalFile(uri, "file", null, null) }

private fun readAll(context: android.content.Context, uri: Uri): ByteArray? =
    context.contentResolver.openInputStream(uri)?.use { it.readBytes() }

/** The conversation, stateless, so it can be tested with any state. */
@Composable
fun ChatContent(state: ChatUiState, actions: ChatActions, voice: VoiceSlots? = null) {
    var input by rememberSaveable(stateSaver = TextFieldValue.Saver) { mutableStateOf(TextFieldValue("")) }
    val composer = remember { FocusRequester() }
    LaunchedEffect(state.prefill) {
        state.prefill?.let {
            input = TextFieldValue(it, TextRange(it.length))
            actions.consumePrefill()
            runCatching { composer.requestFocus() }
        }
    }
    LaunchedEffect(state.unsent) {
        state.unsent?.let {
            val text = if (input.text.isBlank()) it else it + "\n" + input.text
            input = TextFieldValue(text, TextRange(text.length))
            actions.consumeUnsent()
        }
    }
    // Set by a send with no computer saved: the text stays and the line above the composer says why.
    var needsMachine by rememberSaveable { mutableStateOf(false) }
    fun send(text: String) {
        if (state.sessionId != null) {
            actions.send(text)
            input = TextFieldValue("")
        } else {
            input = TextFieldValue(text, TextRange(text.length))
            needsMachine = state.noMachine
        }
    }
    val list = rememberLazyListState()
    val count = state.items.size + (if (state.live != null) 1 else 0)
    LaunchedEffect(count, state.live?.content?.length) { if (count > 0) list.animateScrollToItem(count - 1) }

    Column(Modifier.fillMaxSize().imePadding()) {
        ChatHeader(state, actions)
        // The demo has no speech models to listen with, so the Voice tool says what it needs instead of offering a mic.
        if (voice?.panel == true && state.machine?.isDemo == true) com.guaardvark.mobile.ui.voice.VoiceNeedsMachine()
        else if (voice?.panel == true) com.guaardvark.mobile.ui.voice.VoicePanel(voice.state, voice.settings, voice.actions, voice.gate, voice.onSettings)
        when (val s = state.socket) {
            is SocketState.Refused -> Card(Modifier.fillMaxWidth().padding(8.dp), colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.errorContainer)) {
                Column(Modifier.padding(12.dp)) {
                    Text(stringResource(if (s.keySaved) R.string.socket_refused_with_key else R.string.socket_refused_no_key))
                    Text(s.serverMessage, style = MaterialTheme.typography.bodySmall)
                    if (!s.keySaved) TextButton(onClick = actions.addKey) { Text(stringResource(R.string.refusal_add_key)) }
                }
            }
            is SocketState.SignInFailed -> (s.error as? GxError.Refused)?.let { RefusalNotice(it, actions.addKey, Modifier.padding(8.dp)) }
                ?: Text(errorText(s.error), color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(8.dp))
            is SocketState.Reconnecting -> Text(stringResource(R.string.socket_reconnecting), style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(horizontal = 12.dp))
            SocketState.Lost -> Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp).testTag("socketLost"), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.socket_lost), style = MaterialTheme.typography.labelSmall, modifier = Modifier.weight(1f))
                TextButton(onClick = actions.reconnect) { Text(stringResource(R.string.retry)) }
            }
            else -> Unit
        }
        LazyColumn(
            Modifier.weight(1f).fillMaxWidth().testTag("chatList"),
            state = list,
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (state.loading && state.items.isEmpty()) item { CircularProgressIndicator() }
            if (!state.loading && state.items.isEmpty() && state.live == null && state.attachments.isEmpty() && input.text.isBlank() && voice?.panel != true) {
                item(key = "starters") { Starters(::send) }
            }
            items(state.items, key = { it.key }) { item ->
                when (item) {
                    is ChatItem.User -> UserBubble(item)
                    is ChatItem.Assistant -> AssistantTurn(item.turn, actions.answer, actions.plan)
                    is ChatItem.Notice -> NoticeLine(item)
                }
            }
            state.live?.let { live -> item(key = "live") { AssistantTurn(live, actions.answer, actions.plan) } }
        }
        state.error?.let { e ->
            Column(Modifier.padding(horizontal = 8.dp)) {
                if (e is GxError.Refused) RefusalNotice(e, actions.addKey)
                else Text(errorText(e), color = MaterialTheme.colorScheme.error, modifier = Modifier.testTag("chatError"))
                TextButton(onClick = actions.dismissError) { Text(tr("common.dismiss")) }
            }
        }
        state.uploading?.let { Text(tr("chat.input.uploading", "name" to it), style = MaterialTheme.typography.labelSmall, modifier = Modifier.padding(horizontal = 12.dp)) }
        if (state.attachments.isNotEmpty()) {
            val strip = rememberLazyListState()
            LazyRow(Modifier.padding(horizontal = 8.dp).edgeFade(strip), state = strip, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                items(state.attachments, key = { it.id }) { a ->
                    InputChip(selected = false, onClick = { actions.removeAttachment(a.id) },
                        label = { Text("${a.name} · ${a.byteLength / 1024} KB") },
                        trailingIcon = { Icon(Icons.Default.Close, tr("dialogs.shared.remove"), Modifier.size(18.dp)) })
                }
            }
        }
        if (needsMachine && state.noMachine) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp).testTag("needsMachine"), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.chat_add_computer_first), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                TextButton(onClick = actions.addMachine, modifier = Modifier.testTag("addComputer")) { Text(stringResource(R.string.chat_add_computer)) }
            }
        }
        voice?.let { com.guaardvark.mobile.ui.voice.VoiceStrip(it.state, it.actions, showPhase = !it.panel) }
        Composer(state, actions, voice, input, { input = it }, ::send, composer)
    }
}

/** What a new chat can be asked, each sent with a tap. */
@Composable
private fun Starters(onSend: (String) -> Unit) {
    Column(Modifier.testTag("chatStarters"), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        listOf(R.string.chat_starter_what, R.string.chat_starter_picture, R.string.chat_starter_week).forEach { id ->
            val text = stringResource(id)
            SuggestionChip(onClick = { onSend(text) }, label = { Text(text, Modifier.padding(vertical = 8.dp)) })
        }
    }
}

/**
 * The message box: one rounded field that grows with the text, a Plus for a photo or
 * a file, and on the right whichever one action applies now: the mic while the field
 * is empty, Send once there is something to send, Stop while a reply is running.
 */
@Composable
private fun Composer(
    state: ChatUiState,
    actions: ChatActions,
    voice: VoiceSlots?,
    input: TextFieldValue,
    onInput: (TextFieldValue) -> Unit,
    onSend: (String) -> Unit,
    focus: FocusRequester,
) {
    val colors = MaterialTheme.colorScheme
    var attachOpen by remember { mutableStateOf(false) }
    val canSend = input.text.isNotBlank() || state.attachments.isNotEmpty()
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 8.dp, top = 6.dp, bottom = 8.dp), verticalAlignment = Alignment.Bottom) {
        Box {
            IconButton(onClick = { attachOpen = true }, modifier = Modifier.testTag("attach")) { Icon(Icons.Default.Add, tr("chat.input.attach")) }
            DropdownMenu(attachOpen, { attachOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.chat_attach_photo)) }, leadingIcon = { Icon(Icons.Default.Image, null) },
                    onClick = { attachOpen = false; actions.pickImages() }, modifier = Modifier.testTag("attachPhoto"),
                )
                DropdownMenuItem(
                    text = { Text(stringResource(R.string.chat_attach_file)) }, leadingIcon = { Icon(Icons.Default.AttachFile, null) },
                    onClick = { attachOpen = false; actions.pickDocument() }, modifier = Modifier.testTag("attachFile"),
                )
            }
        }
        BasicTextField(
            input, onInput,
            Modifier.weight(1f).padding(bottom = 2.dp).focusRequester(focus).testTag("composer"),
            textStyle = MaterialTheme.typography.bodyLarge.copy(color = colors.onSurface),
            cursorBrush = SolidColor(colors.primary),
            maxLines = 6,
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
            decorationBox = { inner ->
                Box(
                    Modifier.fillMaxWidth().background(colors.surfaceContainer, RoundedCornerShape(22.dp))
                        .heightIn(min = 44.dp).padding(horizontal = 16.dp, vertical = 10.dp),
                    contentAlignment = Alignment.CenterStart,
                ) {
                    if (input.text.isEmpty()) {
                        Text(
                            if (state.planMode) tr("chat.input.placeholderPlan") else stringResource(R.string.chat_hint),
                            style = MaterialTheme.typography.bodyLarge, color = colors.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                    inner()
                }
            },
        )
        Spacer(Modifier.width(6.dp))
        when {
            state.busy -> RoundAction(Icons.Default.Stop, tr("chat.input.stop"), colors.error, colors.onError, "stop", onClick = actions.stop)
            voice != null && !voice.panel && !canSend ->
                com.guaardvark.mobile.ui.voice.MicButton(voice.state, voice.actions, voice.gate, Modifier.padding(bottom = 2.dp), size = 44.dp)
            else -> RoundAction(
                Icons.Default.ArrowUpward, tr("chat.input.send"),
                if (canSend) colors.primary else colors.surfaceContainer, if (canSend) colors.onPrimary else colors.onSurfaceVariant,
                "send", enabled = canSend,
            ) { onSend(input.text) }
        }
    }
}

@Composable
private fun RoundAction(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    container: androidx.compose.ui.graphics.Color,
    content: androidx.compose.ui.graphics.Color,
    tag: String,
    enabled: Boolean = true,
    onClick: () -> Unit,
) {
    Box(
        Modifier.padding(bottom = 2.dp).size(44.dp).clip(CircleShape).background(container)
            .clickable(enabled = enabled, role = Role.Button, onClickLabel = label, onClick = onClick)
            .semantics { contentDescription = label }.testTag(tag),
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, Modifier.size(22.dp), tint = content) }
}

@Composable
private fun ChatHeader(state: ChatUiState, actions: ChatActions) {
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box {
            TextButton(onClick = { open = true }, modifier = Modifier.testTag("modelPicker")) {
                Text(tr("chatPage.header.model", "model" to (state.currentModel ?: tr("chatPage.header.modelDefault"))), maxLines = 1)
            }
            DropdownMenu(open, { open = false }) {
                state.models.forEach { m ->
                    DropdownMenuItem(text = { Text(m) }, onClick = { open = false; if (m != state.currentModel) actions.model(m) })
                }
            }
        }
        state.modelSwitch?.let { Text(it, style = MaterialTheme.typography.labelSmall, modifier = Modifier.weight(1f, fill = false), maxLines = 1) }
        Box(Modifier.weight(1f))
        FilterChip(
            selected = state.planMode,
            onClick = { actions.planMode(!state.planMode) },
            enabled = state.planModeAvailable || state.planMode,
            label = { Text(tr("chat.input.planModeToggle")) },
            modifier = Modifier.testTag("planMode"),
        )
    }
}
