package com.guaardvark.mobile.ui.chat

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import android.util.Base64
import androidx.core.graphics.scale
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.chat.ApprovalAnswer
import com.guaardvark.mobile.chat.ApprovalCard
import com.guaardvark.mobile.chat.ChatEvent
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.TurnStatus
import com.guaardvark.mobile.chat.answer
import com.guaardvark.mobile.chat.approvalResponse
import com.guaardvark.mobile.chat.complete
import com.guaardvark.mobile.chat.reduce
import com.guaardvark.mobile.data.ChatDocuments
import com.guaardvark.mobile.data.ChatRepository
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.ApprovePlanBody
import com.guaardvark.mobile.net.ContinuePlanBody
import com.guaardvark.mobile.net.EditPlanBody
import com.guaardvark.mobile.net.EditStep
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.PlanDto
import com.guaardvark.mobile.net.PlanModeBody
import com.guaardvark.mobile.net.SendBody
import com.guaardvark.mobile.net.SetModelBody
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.chatModels
import com.guaardvark.mobile.net.pendingApprovals
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.util.UUID
import javax.inject.Inject

/** A picture waiting to go with the next message, already downscaled. */
data class Attachment(val id: String, val name: String, val base64: String, val byteLength: Int)

data class ChatUiState(
    val machine: SavedMachine? = null,
    val sessionId: String? = null,
    val items: List<ChatItem> = emptyList(),
    val live: ChatTurn? = null,
    val socket: SocketState = SocketState.Idle,
    val models: List<String> = emptyList(),
    val currentModel: String? = null,
    val modelSwitch: String? = null,
    val planMode: Boolean = false,
    val planModeAvailable: Boolean = false,
    val planModeReason: String? = null,
    val attachments: List<Attachment> = emptyList(),
    val attachmentMaxBytes: Long = ATTACHMENT_FALLBACK_BYTES,
    val uploading: String? = null,
    val error: GxError? = null,
    val loading: Boolean = false,
    /** Text the composer should show (a plan's "keep planning" or replan prompt). */
    val prefill: String? = null,
    /** A message that did not go out, for the composer to take back beside whatever was typed since. */
    val unsent: String? = null,
    /** True when no computer is saved, so there is nothing to send to yet. */
    val noMachine: Boolean = false,
) {
    val busy: Boolean get() = live != null && !live.finished
}

/** utils/chatAttachment.js: 2048 px longest edge, JPEG 0.9, four pictures, 8 MB until /api/chat/config says. */
const val ATTACHMENT_MAX_EDGE = 2048
const val ATTACHMENT_MAX_IMAGES = 4
const val ATTACHMENT_FALLBACK_BYTES = 8L * 1024 * 1024

@HiltViewModel
class ChatViewModel @Inject constructor(
    savedState: SavedStateHandle,
    private val store: MachineStore,
    private val repo: ChatRepository,
    private val connections: Connections,
    private val voiceController: com.guaardvark.mobile.voice.VoiceController,
) : ViewModel() {

    /** The voice session's state and settings, for the mic in the composer and the Voice tool. */
    val voice = voiceController.state
    val voiceSettings = voiceController.settings

    /** The request id of a voice turn whose reply is spoken when it ends. */
    private var voiceRequestId: String? = null
    private var voiceAwaiting = false
    /** A transcript that arrived while a turn was running; sent when it ends (the web UI's sink waits too). */
    private var queuedVoice: String? = null
    /** Uploaded documents to announce once the running turn ends, one message each. */
    private val queuedNotices = ArrayDeque<String>()

    private val voiceSink = object : com.guaardvark.mobile.voice.VoiceSink {
        override val client get() = repo.client(requireNotNull(_state.value.machine))
        override val socket get() = connections.socket(requireNotNull(_state.value.machine))
        override fun deliver(text: String) = sendVoice(text)
    }

    /** This chat takes what the mic hears while it is on screen. */
    fun attachVoice() {
        if (_state.value.machine != null) voiceController.attach(voiceSink)
    }

    fun detachVoice() = voiceController.detach(voiceSink)

    fun voicePressStart() { attachVoice(); voiceController.pressStart() }
    fun voiceHoldConfirmed() = voiceController.holdConfirmed()
    fun voicePressEnd() = voiceController.pressEnd()
    fun voiceStop() = voiceController.stop()
    fun voiceStopSpeaking() = voiceController.stopSpeaking()
    fun voiceClearNotice() = voiceController.clearNotice()
    fun updateVoiceSettings(t: (com.guaardvark.mobile.voice.VoiceSettings) -> com.guaardvark.mobile.voice.VoiceSettings) = voiceController.updateSettings(t)

    /** A transcript from the mic: sent as a voice message (is_voice_message), its reply spoken. */
    fun sendVoice(text: String) {
        if (_state.value.busy) {
            queuedVoice = text
            return
        }
        send(text, voice = true)
    }

    private val _state = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = _state.asStateFlow()

    private val requestedSession: String? = savedState["session"]
    private val requestedPrefill: String? = savedState["prefill"]
    private val requestedPlan: Boolean = savedState["plan"] ?: false
    private var eventsJob: Job? = null
    private var recoveryJob: Job? = null
    private var socket: GxSocket? = null

    init {
        viewModelScope.launch {
            requestedPrefill?.let { prefill(it) }
            open(requestedSession?.takeIf { it != "new" })
            if (requestedPlan) setPlanModeNow(true)
        }
    }

    private suspend fun currentMachine(): SavedMachine? =
        combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }.first()

    /** Opens [sessionId], or a new chat; cached history first, then the server's. */
    suspend fun open(sessionId: String?) {
        val machine = currentMachine() ?: run {
            // The chat opens by itself once a computer is added; what was typed stays in the composer.
            _state.update { it.copy(noMachine = true) }
            store.machines.first { it.isNotEmpty() }
            currentMachine() ?: return
        }
        val sid = sessionId ?: UUID.randomUUID().toString()
        eventsJob?.cancel()
        _state.update { ChatUiState(machine = machine, sessionId = sid, loading = sessionId != null, prefill = it.prefill) }
        if (sessionId != null) {
            val cached = repo.cachedHistory(machine, sid)
            if (cached.isNotEmpty()) _state.update { it.copy(items = historyToItems(cached)) }
            refreshHistory()
        }
        connectSocket(machine, sid)
        loadModelsAndMode()
    }

    private fun refreshHistory() = viewModelScope.launch {
        val s = _state.value
        val machine = s.machine ?: return@launch
        val sid = s.sessionId ?: return@launch
        try {
            val messages = repo.refreshHistory(machine, sid)
            _state.update { it.copy(items = historyToItems(messages), loading = false) }
        } catch (e: GxError) {
            _state.update { it.copy(loading = false, error = if (it.items.isEmpty()) e else it.error) }
        }
    }

    private fun connectSocket(machine: SavedMachine, sid: String) {
        val sock = connections.socket(machine).also { socket = it }
        eventsJob = viewModelScope.launch {
            sock.connect()
            sock.joinChat(sid)
            launch { sock.state.collect(::onSocketState) }
            // A paired machine's Remote Access service holds back answers that would run code until
            // this phone is allowed to; it says so in the machine's own words.
            launch {
                sock.on(REMOTE_ACCESS_REFUSED).collect { arg ->
                    (arg as? JSONObject)?.optString("message")?.takeIf { it.isNotBlank() }?.let { notice(it, true) }
                }
            }
            val names = ChatEvent.NAMES + "model_switch"
            merge(*names.map { name -> sock.on(name).map { name to it } }.toTypedArray()).collect { (name, arg) ->
                val json = (arg as? JSONObject)?.toString() ?: return@collect
                if (name == "model_switch") onModelSwitch(json) else ChatEvent.parse(name, json)?.let(::onEvent)
            }
        }
    }

    private fun onSocketState(s: SocketState) {
        val before = _state.value.socket
        _state.update { st ->
            val gap = st.live?.let { l -> if (!l.finished && s is SocketState.Reconnecting) l.copy(streamGap = true) else l }
            st.copy(socket = s, live = gap)
        }
        if (s is SocketState.Connected && before !is SocketState.Connected) catchUpApprovals()
        val live = _state.value.live
        // After a reconnect the room is joined again (GxSocket keeps chat:join sticky); the
        // turn's own chat:complete still carries the whole reply. If that was missed too,
        // the saved reply is read from history, as a page reload would.
        if (s is SocketState.Connected && before is SocketState.Reconnecting && live != null && !live.finished) {
            scheduleRecovery(15_000)
        }
        if ((s is SocketState.Refused || s is SocketState.SignInFailed || s is SocketState.Lost) && live != null && !live.finished) {
            scheduleRecovery(3_000, repeat = true)
        }
    }

    /** The Retry beside "lost the live connection": signs in again and opens a new socket. */
    fun reconnect() {
        val sock = socket ?: return
        viewModelScope.launch { sock.connect() }
    }

    /** Shows a card that went out while this chat was away; the socket sends each one only once. */
    private fun catchUpApprovals() = viewModelScope.launch {
        val s = _state.value
        val machine = s.machine ?: return@launch
        val session = s.sessionId ?: return@launch
        val cards = runCatching { repo.client(machine).pendingApprovals(session) }.getOrNull().orEmpty()
        cards.filter { it.sessionId == s.sessionId }.forEach { card ->
            val shown = _state.value.live?.toolCalls.orEmpty().any { it.approval?.approvalId == card.approvalId }
            if (!shown) onEvent(card)
        }
    }

    private fun scheduleRecovery(after: Long, repeat: Boolean = false) {
        recoveryJob?.cancel()
        recoveryJob = viewModelScope.launch {
            var tries = 0
            do {
                delay(after)
                val live = _state.value.live ?: return@launch
                if (live.finished) return@launch
                recoverFromHistory(live)
                tries++
            } while (repeat && tries < 200 && _state.value.live?.finished == false)
        }
    }

    /** Finishes the live turn from the saved assistant row with the same request id, if it is there yet. */
    private suspend fun recoverFromHistory(live: ChatTurn) {
        val s = _state.value
        val machine = s.machine ?: return
        val sid = s.sessionId ?: return
        val messages = runCatching { repo.refreshHistory(machine, sid) }.getOrNull() ?: return
        val saved = historyToItems(messages).filterIsInstance<ChatItem.Assistant>()
            .lastOrNull { live.requestId != null && it.turn.requestId == live.requestId } ?: return
        finishLive(saved.turn.copy(streamGap = false))
    }

    private fun onEvent(e: ChatEvent) {
        val sid = _state.value.sessionId
        if (e.sessionId != null && e.sessionId != sid) return
        when (e) {
            is ChatEvent.PlanMode -> _state.update { it.copy(planMode = e.on) }
            is ChatEvent.PlanUpdate -> _state.update { st ->
                st.copy(items = st.items.withPlan(e.plan), live = st.live?.let { reduce(it, e) })
            }
            is ChatEvent.PlanStepDone -> _state.update { st ->
                // One step of an approved plan finished: it becomes its own message and the run streams on.
                val done = complete(ChatTurn(requestId = st.live?.requestId), e.payload)
                st.copy(items = st.items + ChatItem.Assistant("step${System.nanoTime()}", done),
                    live = st.live?.let { ChatTurn(requestId = it.requestId, status = TurnStatus.THINKING, plan = it.plan) })
            }
            else -> {
                val live = _state.value.live ?: if (e is ChatEvent.Thinking || e is ChatEvent.Token || e is ChatEvent.ToolCall || e is ChatEvent.ApprovalRequest) {
                    ChatTurn(status = TurnStatus.THINKING) // a turn started elsewhere (the web UI, a plan run)
                } else return
                val next = reduce(live, e)
                if (next.finished) finishLive(next) else _state.update { it.copy(live = next) }
            }
        }
    }

    private fun finishLive(turn: ChatTurn) {
        recoveryJob?.cancel()
        _state.update { st ->
            st.copy(items = st.items + ChatItem.Assistant("live${System.nanoTime()}", turn), live = null)
        }
        val machine = _state.value.machine ?: return
        if (voiceAwaiting && (voiceRequestId == null || turn.requestId == null || turn.requestId == voiceRequestId)) {
            voiceTurnEnded(machine, turn.content.takeIf { turn.status == TurnStatus.COMPLETE })
        }
        queuedVoice?.let { q -> queuedVoice = null; send(q, voice = true) }
        if (!_state.value.busy) queuedNotices.removeFirstOrNull()?.let(::announce)
        viewModelScope.launch { runCatching { repo.refreshSessions(machine) } }
    }

    private fun List<ChatItem>.withPlan(plan: PlanDto) = map {
        if (it is ChatItem.Assistant && it.turn.plan?.id == plan.id) it.copy(turn = it.turn.copy(plan = plan)) else it
    }

    private fun onModelSwitch(json: String) {
        val o = runCatching { org.json.JSONObject(json) }.getOrNull() ?: return
        val status = o.optString("status")
        _state.update {
            it.copy(
                modelSwitch = if (status == "complete") null else o.optString("message").ifEmpty { status },
                currentModel = if (status == "complete") o.optString("model").ifEmpty { it.currentModel } else it.currentModel,
            )
        }
    }

    private fun loadModelsAndMode() = viewModelScope.launch {
        val s = _state.value
        val machine = s.machine ?: return@launch
        val c = repo.client(machine)
        runCatching { c.chatModels()?.models?.map { it.name } }.getOrNull()?.let { m ->
            _state.update { it.copy(models = m) }
        }
        runCatching { c.on(c.chat, "/api/model/") { currentModel() }.data?.model }.getOrNull()?.let { m ->
            _state.update { it.copy(currentModel = m, models = if (m in it.models) it.models else listOf(m) + it.models) }
        }
        runCatching { c.on(c.chat, "/api/chat/config") { config() }.data?.attachmentMaxBytes }.getOrNull()?.let { b ->
            _state.update { it.copy(attachmentMaxBytes = b) }
        }
        s.sessionId?.let { sid ->
            runCatching { c.on(c.chat, "/api/chat-sessions/$sid/mode") { sessionMode(sid) } }.getOrNull()?.let { m ->
                _state.update { it.copy(planMode = m.planMode, planModeAvailable = m.planModeAvailable, planModeReason = m.planModeReason) }
            }
        }
    }

    fun client(machine: SavedMachine) = repo.client(machine)

    fun dismissError() = _state.update { it.copy(error = null) }
    fun consumePrefill() = _state.update { it.copy(prefill = null) }
    fun consumeUnsent() = _state.update { it.copy(unsent = null) }

    /** Sends [text] (and the attached pictures) as ChatPage does; "/plan …" is handled here like the web UI's slash command. */
    fun send(text: String, voice: Boolean = false) {
        val s = _state.value
        val machine = s.machine ?: return
        val sid = s.sessionId ?: return
        if (s.busy) return
        val trimmed = text.trim()
        val plan = Regex("""^/plan(?:\s+(.*))?$""", RegexOption.DOT_MATCHES_ALL).matchEntire(trimmed)
        if (plan != null) {
            handlePlanCommand(plan.groupValues[1].trim())
            return
        }
        if (trimmed.isEmpty() && s.attachments.isEmpty()) return
        val total = s.attachments.sumOf { it.byteLength.toLong() }
        if (total > s.attachmentMaxBytes) {
            notice("Attachments total ${"%.1f".format(total / 1048576.0)} MB; the limit is ${s.attachmentMaxBytes / 1048576} MB.", true)
            if (trimmed.isNotEmpty()) _state.update { it.copy(unsent = trimmed) }
            return
        }
        deliver(machine, sid, trimmed, s.attachments, voice)
    }

    /**
     * Tells the model about an uploaded document, after the running turn when there is one. Pictures
     * waiting in the composer stay there for the person's own message.
     */
    private fun announce(text: String) {
        val s = _state.value
        val machine = s.machine ?: return
        val sid = s.sessionId ?: return
        if (s.busy) queuedNotices.addLast(text) else deliver(machine, sid, text, emptyList(), voice = false, fromPerson = false)
    }

    private fun deliver(machine: SavedMachine, sid: String, trimmed: String, attached: List<Attachment>, voice: Boolean, fromPerson: Boolean = true) {
        val pictures = attached.map { it.base64 }
        val bubble = "u${System.nanoTime()}"
        _state.update {
            it.copy(
                items = it.items + ChatItem.User(bubble, trimmed, localImages = pictures.size),
                attachments = it.attachments - attached.toSet(),
                live = ChatTurn(status = TurnStatus.SENDING),
                error = null,
            )
        }
        viewModelScope.launch {
            val c = repo.client(machine)
            val body = SendBody(
                sessionId = sid,
                message = trimmed,
                options = buildJsonObject {
                    put("agent_screen_active", false)
                    put("screen_viewer_open", false)
                    put("agent_mode", false)
                    put("image_model", "auto")
                },
                image = pictures.singleOrNull(),
                images = pictures.takeIf { it.size > 1 },
                isVoiceMessage = voice,
            )
            if (voice) {
                voiceAwaiting = true
                voiceRequestId = null
            }
            try {
                val ack = c.on(c.chat, "/api/chat/unified") { send(body) }
                if (voice) voiceRequestId = ack.requestId
                _state.update { st -> st.copy(live = st.live?.copy(requestId = ack.requestId, status = if (st.live.status == TurnStatus.SENDING) TurnStatus.THINKING else st.live.status)) }
                if (_state.value.socket !is SocketState.Connected) scheduleRecovery(3_000, repeat = true)
            } catch (e: GxError) {
                _state.update { st ->
                    // Still SENDING: nothing of a reply arrived, so the message goes back to the composer.
                    if (fromPerson && st.live?.status == TurnStatus.SENDING) st.copy(
                        live = null, error = e,
                        items = st.items.filterNot { it.key == bubble },
                        attachments = attached + st.attachments,
                        unsent = trimmed.ifEmpty { null },
                    ) else st.copy(live = null, error = e)
                }
                if (voice) voiceTurnEnded(machine, null)
            }
        }
    }

    private fun voiceTurnEnded(machine: SavedMachine, reply: String?) {
        voiceAwaiting = false
        voiceRequestId = null
        voiceController.replyFinished(repo.client(machine), reply)
    }

    private fun notice(text: String, error: Boolean = false) =
        _state.update { it.copy(items = it.items + ChatItem.Notice("n${System.nanoTime()}", text, error)) }

    /** hooks/slashCommandHandlers.js:handlePlan: /plan toggles, /plan on|off sets, /plan <request> plans it. */
    private fun handlePlanCommand(arg: String) {
        val on = when {
            arg.isEmpty() -> !_state.value.planMode
            arg.equals("off", ignoreCase = true) -> false
            else -> true
        }
        viewModelScope.launch {
            if (setPlanModeNow(on) && arg.isNotEmpty() && !arg.equals("on", true) && !arg.equals("off", true)) send(arg)
        }
    }

    fun setPlanMode(on: Boolean) = viewModelScope.launch { setPlanModeNow(on) }

    private suspend fun setPlanModeNow(on: Boolean): Boolean {
        val s = _state.value
        val machine = s.machine ?: return false
        val sid = s.sessionId ?: return false
        val c = repo.client(machine)
        return try {
            val m = c.on(c.chat, "/api/chat-sessions/$sid/plan-mode") { setPlanMode(sid, PlanModeBody(on)) }
            _state.update { it.copy(planMode = m.planMode, planModeAvailable = m.planModeAvailable, planModeReason = m.planModeReason) }
            true
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
            false
        }
    }

    /** Stop, as chatStopService.js: abort the turn and kill any agent task; what streamed so far stays. */
    fun stop() {
        val s = _state.value
        val machine = s.machine ?: return
        val sid = s.sessionId ?: return
        s.live?.let { finishLive(it.copy(status = TurnStatus.ABORTED)) }
        viewModelScope.launch {
            val c = repo.client(machine)
            val failures = listOf(
                runCatching { c.on(c.chat, "/api/chat/unified/$sid/abort") { abort(sid) } },
                runCatching { c.on(c.chat, "/api/agent-control/kill") { killAgent() } },
            ).mapNotNull { it.exceptionOrNull() as? GxError }
            failures.firstOrNull()?.let { e -> _state.update { it.copy(error = e) } }
        }
    }

    /** Sends the answer; risky answers reach here only after the screen's strong-auth gate passed. */
    fun answerApproval(tool: String, card: ApprovalCard, answer: ApprovalAnswer): Boolean {
        val s = _state.value
        val sid = s.sessionId ?: return false
        val sock = socket ?: return false
        if (s.socket !is SocketState.Connected) {
            notice("The answer needs the live connection to the machine; it is not connected now.", true)
            return false
        }
        sock.emit("chat:tool_approval_response", approvalResponse(sid, card, tool, answer))
        _state.update { st -> st.copy(live = st.live?.let { answer(it, card.approvalId, answer) }) }
        return true
    }

    // Plan card actions, as components/chat/PlanCard.jsx and planModeService.js make them.

    private fun planCall(block: suspend (com.guaardvark.mobile.net.GxClient) -> Unit) = viewModelScope.launch {
        val machine = _state.value.machine ?: return@launch
        try {
            block(repo.client(machine))
        } catch (e: GxError) {
            _state.update { it.copy(error = e) }
        }
    }

    private fun updatePlan(plan: PlanDto) = _state.update { it.copy(items = it.items.withPlan(plan), live = it.live?.let { l -> if (l.plan?.id == plan.id) l.copy(plan = plan) else l }) }

    private fun startPlanRun(requestId: String?) = _state.update { it.copy(live = ChatTurn(requestId = requestId, status = TurnStatus.THINKING)) }

    fun approvePlan(plan: PlanDto, mode: String) = planCall { c ->
        val res = c.on(c.chat, "/api/chat/plans/${plan.id}/approve") { approvePlan(plan.id, ApprovePlanBody(mode, plan.revision)) }
        updatePlan(plan.copy(status = "executing", approvalMode = mode))
        startPlanRun(res.str("request_id"))
    }

    fun rejectPlan(plan: PlanDto) = planCall { c ->
        c.on(c.chat, "/api/chat/plans/${plan.id}/reject") { rejectPlan(plan.id) }
        updatePlan(plan.copy(status = "rejected"))
    }

    fun continuePlan(plan: PlanDto, action: String) = planCall { c ->
        val res = c.on(c.chat, "/api/chat/plans/${plan.id}/continue") { continuePlan(plan.id, ContinuePlanBody(action)) }
        updatePlan(plan.copy(status = "executing", pausedReason = null))
        startPlanRun(res.str("request_id"))
    }

    /** "Plan the rest again": plan mode on, the replan prompt in the composer for the person to send. */
    fun replan(plan: PlanDto, prompt: String) = planCall { c ->
        c.on(c.chat, "/api/chat/plans/${plan.id}/replan") { replan(plan.id) }
        _state.update { it.copy(planMode = true, prefill = prompt) }
    }

    fun keepPlanning() = _state.update { it.copy(prefill = "") }

    fun editPlan(plan: PlanDto, goal: String, steps: List<EditStep>) = planCall { c ->
        val res = c.on(c.chat, "/api/chat/plans/${plan.id}/edit") { editPlan(plan.id, EditPlanBody(plan.revision, goal, steps)) }
        updatePlan(plan.copy(status = "superseded"))
        res.plan?.let { p ->
            _state.update { it.copy(items = it.items + ChatItem.Assistant("plan${p.id}", ChatTurn(status = TurnStatus.COMPLETE, content = p.markdown.orEmpty(), plan = p))) }
        }
    }

    fun selectModel(name: String) = viewModelScope.launch {
        val machine = _state.value.machine ?: return@launch
        val c = repo.client(machine)
        _state.update { it.copy(modelSwitch = "…") }
        try {
            c.on(c.chat, "/api/model/set") { setModel(SetModelBody(name)) }
        } catch (e: GxError) {
            _state.update { it.copy(error = e, modelSwitch = null) }
        }
    }

    /** Downscales a picture as utils/chatAttachment.js does before it is attached. */
    fun addImage(name: String, bytes: ByteArray) = viewModelScope.launch {
        if (_state.value.attachments.size >= ATTACHMENT_MAX_IMAGES) {
            notice("Maximum $ATTACHMENT_MAX_IMAGES images allowed", true)
            return@launch
        }
        val encoded = withContext(Dispatchers.Default) { downscale(bytes) }
        if (encoded == null) {
            notice("Could not prepare this image", true)
            return@launch
        }
        _state.update { it.copy(attachments = it.attachments + Attachment(UUID.randomUUID().toString(), name, Base64.encodeToString(encoded, Base64.NO_WRAP), encoded.size)) }
    }

    /** [addImage] for a picked or shared picture; one that cannot be read is said in the chat. */
    fun addPicture(name: String, read: () -> ByteArray?) = viewModelScope.launch {
        val bytes = withContext(Dispatchers.IO) { runCatching { read() }.getOrNull() }
        if (bytes == null) notice("Could not prepare this image", true) else addImage(name, bytes).join()
    }

    fun removeAttachment(id: String) = _state.update { it.copy(attachments = it.attachments.filterNot { a -> a.id == id }) }

    /** A document: refused with the web UI's notice, or uploaded, indexed and announced in the chat. */
    fun addDocument(name: String, size: Long, mime: String?, read: suspend () -> ByteArray) = viewModelScope.launch {
        ChatDocuments.refusal(name, size, mime)?.let { notice(it, true); return@launch }
        val s = _state.value
        val machine = s.machine ?: return@launch
        val sid = s.sessionId ?: return@launch
        val c = repo.client(machine)
        _state.update { it.copy(uploading = name) }
        try {
            val bytes = read()
            val id = ChatDocuments.upload(c, sid, name, bytes, mime)
            val (outcome, reason) = ChatDocuments.waitForIndexing(c, id)
            _state.update { it.copy(uploading = null) }
            announce(ChatDocuments.notice(name, bytes.size.toLong(), id, outcome, reason))
        } catch (e: CancellationException) {
            throw e
        } catch (e: GxError) {
            _state.update { it.copy(uploading = null) }
            notice("**File Upload Failed**\n\n**File:** $name\n**Error:** ${e.message}\n\nPlease try uploading the file again.", true)
        }
    }

    /** Puts [text] in the composer (shared from another app); it is sent only when the person sends it. */
    fun prefill(text: String) = _state.update { it.copy(prefill = text) }

    /** [addDocument] for a file streamed from [open] (a shared or picked content URI), with upload progress. */
    fun addDocumentStream(name: String, size: Long?, mime: String?, open: () -> java.io.InputStream) = viewModelScope.launch {
        ChatDocuments.refusal(name, size ?: 0, mime)?.let { notice(it, true); return@launch }
        val s = _state.value
        val machine = s.machine ?: return@launch
        val sid = s.sessionId ?: return@launch
        val c = repo.client(machine)
        _state.update { it.copy(uploading = name) }
        try {
            var sent = 0L
            val id = withContext(Dispatchers.IO) { ChatDocuments.uploadStream(c, sid, name, mime, size, { d, _ -> sent = d }, open) }
            val (outcome, reason) = ChatDocuments.waitForIndexing(c, id)
            _state.update { it.copy(uploading = null) }
            announce(ChatDocuments.notice(name, size ?: sent, id, outcome, reason))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            _state.update { it.copy(uploading = null) }
            notice("**File Upload Failed**\n\n**File:** $name\n**Error:** ${GxError.from(e).message}\n\nPlease try uploading the file again.", true)
        }
    }

    override fun onCleared() {
        detachVoice()
        eventsJob?.cancel()
        socket?.unstick("chat:${_state.value.sessionId}")
    }

    private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull
}

/** Upright, longest edge to 2048 px, JPEG quality 90; null when the bytes are not a picture. */
fun downscale(bytes: ByteArray): ByteArray? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
    var sample = 1
    while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= ATTACHMENT_MAX_EDGE) sample *= 2
    val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = sample }) ?: return null
    val scale = minOf(1f, ATTACHMENT_MAX_EDGE.toFloat() / maxOf(bmp.width, bmp.height))
    val scaled = if (scale < 1f) bmp.scale((bmp.width * scale).toInt(), (bmp.height * scale).toInt()) else bmp
    val out = uprightMatrix(bytes)?.let { Bitmap.createBitmap(scaled, 0, 0, scaled.width, scaled.height, it, true) } ?: scaled
    return ByteArrayOutputStream().use { os -> out.compress(Bitmap.CompressFormat.JPEG, 90, os); os.toByteArray() }
}

/** How to turn the pixels upright: a camera stores them as the sensor saw them and the turn in EXIF, which the new JPEG lacks. */
private fun uprightMatrix(bytes: ByteArray): Matrix? {
    val orientation = runCatching {
        ExifInterface(bytes.inputStream()).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)
    }.getOrDefault(ExifInterface.ORIENTATION_NORMAL)
    val m = Matrix()
    when (orientation) {
        ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> m.postScale(-1f, 1f)
        ExifInterface.ORIENTATION_ROTATE_180 -> m.postRotate(180f)
        ExifInterface.ORIENTATION_FLIP_VERTICAL -> m.postScale(1f, -1f)
        ExifInterface.ORIENTATION_TRANSPOSE -> { m.postRotate(90f); m.postScale(-1f, 1f) }
        ExifInterface.ORIENTATION_ROTATE_90 -> m.postRotate(90f)
        ExifInterface.ORIENTATION_TRANSVERSE -> { m.postRotate(270f); m.postScale(-1f, 1f) }
        ExifInterface.ORIENTATION_ROTATE_270 -> m.postRotate(270f)
        else -> return null
    }
    return m
}

/** The event a paired machine's Remote Access service sends when it held a message back (gvremote/socketio.py). */
private const val REMOTE_ACCESS_REFUSED = "remote_access:refused"
