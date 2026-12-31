package com.guaardvark.mobile.ui.agent

import android.graphics.BitmapFactory
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.guaardvark.mobile.agent.AttemptState
import com.guaardvark.mobile.agent.LearningEvent
import com.guaardvark.mobile.agent.learningAnswer
import com.guaardvark.mobile.agent.reduceAttempt
import com.guaardvark.mobile.agent.stepConfirm
import com.guaardvark.mobile.agent.stepCorrect
import com.guaardvark.mobile.agent.stepVerdict
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.AnswerBody
import com.guaardvark.mobile.net.DemonstrationDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.StartRecordingBody
import com.guaardvark.mobile.net.asText
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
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
import org.json.JSONObject
import javax.inject.Inject

/** Why the frame is missing, as AgentScreenViewer words it (agents.screen.*). */
enum class CaptureProblem { EMPTY_FRAME, NOT_RUNNING, FAILED, CONNECTION_LOST, START_FAILED }

data class AgentUiState(
    val machine: SavedMachine? = null,
    val frame: ImageBitmap? = null,
    val starting: Boolean = false,
    val displayReady: Boolean = false,
    val problem: CaptureProblem? = null,
    val problemStatus: Int? = null,
    val startError: String? = null,
    val streaming: Boolean = true,
    /** Frames per second: AgentScreenViewer's default 2, slider 1 to 10. */
    val fps: Int = 2,
    val learning: Boolean = false,
    val stepsRecorded: Int = 0,
    val demos: List<DemonstrationDto> = emptyList(),
    val attempt: AttemptState? = null,
    val question: LearningEvent.Question? = null,
    val error: GxError? = null,
)

/**
 * The agent screen (components/agent/AgentScreenViewer.jsx) and the trainer's
 * guided-attempt and question flows (components/agent/TrainingFloater.jsx).
 */
@HiltViewModel
class AgentViewModel @Inject constructor(
    private val store: MachineStore,
    private val connections: Connections,
) : ViewModel() {
    private val _state = MutableStateFlow(AgentUiState())
    val state: StateFlow<AgentUiState> = _state.asStateFlow()
    private var capture: Job? = null
    private var statusPoll: Job? = null
    private var socket: GxSocket? = null
    private var entered = false

    private suspend fun client(): GxClient? {
        val m = _state.value.machine ?: combine(store.machines, store.selectedId) { l, s -> l.firstOrNull { it.id == s } ?: l.firstOrNull() }.first()?.also { m ->
            _state.update { it.copy(machine = m) }
        } ?: return null
        return connections.client(m)
    }

    /** Opening the viewer: cancel the idle shutdown, start the display, load the demonstrations, listen. */
    fun enter() {
        if (entered) return
        entered = true
        viewModelScope.launch {
            val c = client() ?: return@launch
            runCatching { c.on(c.ops, "x") { disarmIdle() } }
            _state.update { it.copy(starting = true, problem = null, startError = null) }
            try {
                val r = c.on(c.ops, "/api/agent-control/start-display") { startDisplay() }
                val ok = r["success"].asText() == "true" || r["display_running"].asText() == "true"
                _state.update { it.copy(starting = false, displayReady = ok, problem = if (ok) null else CaptureProblem.START_FAILED, startError = r["error"].asText()) }
            } catch (e: GxError) {
                _state.update { it.copy(starting = false, problem = CaptureProblem.START_FAILED, startError = (e as? GxError.Server)?.serverMessage, error = e as? GxError.Refused) }
            }
            loadDemos()
            listen()
        }
    }

    /** Leaving the viewer arms the display's idle shutdown (300 s), as the web UI does on close. */
    fun leave() {
        if (!entered) return
        entered = false
        setActive(false)
        // Outlives the view model: leaving is often the moment it is cleared.
        val m = _state.value.machine ?: return
        val c = connections.client(m)
        kotlinx.coroutines.CoroutineScope(Dispatchers.IO + NonCancellable).launch {
            runCatching { c.on(c.ops, "x") { armIdle() } }
        }
    }

    /** Frames are fetched only while the screen is shown: off when the app is in the background or the screen is off. */
    fun setActive(active: Boolean) {
        capture?.cancel()
        statusPoll?.cancel()
        if (!active) return
        capture = viewModelScope.launch {
            while (true) {
                val s = _state.value
                if (s.displayReady && s.streaming) captureOnce()
                delay(1000L / s.fps.coerceIn(1, 10))
            }
        }
        // TrainingFloater and the viewer poll learn/status every 2 s while open.
        statusPoll = viewModelScope.launch {
            while (true) {
                val c = client() ?: break
                runCatching { c.on(c.ops, "x") { learnStatus() } }.getOrNull()?.takeIf { it.success }?.let { l ->
                    _state.update { it.copy(learning = l.learning, stepsRecorded = if (l.learning) l.stepsCount else it.stepsRecorded) }
                }
                delay(2_000)
            }
        }
    }

    private suspend fun captureOnce() {
        val c = client() ?: return
        try {
            val bytes = c.captureFrame(60)
            if (bytes.size < 100) {
                _state.update { it.copy(problem = CaptureProblem.EMPTY_FRAME) }
                return
            }
            val bmp = withContext(Dispatchers.Default) { BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap() }
            _state.update { it.copy(frame = bmp ?: it.frame, problem = if (bmp == null) CaptureProblem.EMPTY_FRAME else null) }
        } catch (e: GxError) {
            val p = when {
                e is GxError.Server && e.status == 503 -> CaptureProblem.NOT_RUNNING
                e is GxError.Unreachable -> CaptureProblem.CONNECTION_LOST
                else -> CaptureProblem.FAILED
            }
            _state.update { it.copy(problem = p, problemStatus = (e as? GxError.Server)?.status ?: (e as? GxError.Refused)?.status, error = e as? GxError.Refused ?: it.error) }
        }
    }

    fun setStreaming(on: Boolean) = _state.update { it.copy(streaming = on) }
    fun setFps(fps: Int) = _state.update { it.copy(fps = fps.coerceIn(1, 10)) }

    private suspend fun loadDemos() {
        val c = client() ?: return
        runCatching { c.on(c.ops, "x") { demonstrations() }.demonstrations }.getOrNull()?.let { d -> _state.update { it.copy(demos = d) } }
    }

    private fun listen() {
        val m = _state.value.machine ?: return
        val sock = connections.socket(m).also { socket = it }
        viewModelScope.launch {
            sock.connect()
            merge(*LearningEvent.NAMES.map { n -> sock.on(n).map { n to it } }.toTypedArray()).collect { (name, arg) ->
                val e = (arg as? JSONObject)?.toString()?.let { LearningEvent.parse(name, it) } ?: return@collect
                when (e) {
                    is LearningEvent.Started -> _state.update { it.copy(learning = true, stepsRecorded = 0) }
                    is LearningEvent.Stopped -> { _state.update { it.copy(learning = false, stepsRecorded = e.stepCount) }; loadDemos() }
                    is LearningEvent.Question -> _state.update { it.copy(question = e) }
                    is LearningEvent.AttemptComplete -> {
                        _state.update { s -> s.copy(attempt = s.attempt?.let { reduceAttempt(it, e) }) }
                        // TrainingFloater keeps the result up for three seconds.
                        delay(3_000)
                        _state.update { it.copy(attempt = null) }
                        loadDemos()
                    }
                    else -> _state.update { s -> s.copy(attempt = s.attempt?.let { reduceAttempt(it, e) }) }
                }
            }
        }
    }

    fun startRecording(name: String) = act { c ->
        c.on(c.ops, "x") { startRecording(StartRecordingBody(name.ifBlank { null })) }
        _state.update { it.copy(learning = true, stepsRecorded = 0) }
    }

    fun stopRecording() = act { c ->
        val r = c.on(c.ops, "x") { stopRecording() }
        _state.update { it.copy(learning = false, stepsRecorded = r["steps_recorded"].asText()?.toIntOrNull() ?: it.stepsRecorded) }
        loadDemos()
    }

    fun attempt(demo: DemonstrationDto) = act { c ->
        val r = c.on(c.ops, "x") { attempt(demo.id) }
        if (r["success"].asText() == "true") {
            _state.update {
                it.copy(attempt = AttemptState(demo.name ?: demo.description.orEmpty(), r["autonomy_level"].asText(), demo.steps.size))
            }
        }
    }

    fun deleteDemo(demo: DemonstrationDto) = act { c ->
        c.on(c.ops, "x") { deleteDemonstration(demo.id) }
        loadDemos()
    }

    /** agent:learning_answer over the socket, or POST learn/answer without one, as TrainingFloater does. */
    fun answer(text: String) {
        val q = _state.value.question ?: return
        val sock = socket
        if (sock != null && sock.state.value is SocketState.Connected) {
            sock.emit("agent:learning_answer", learningAnswer(q.questionId, text))
        } else {
            act { c -> c.on(c.ops, "x") { answer(AnswerBody(q.questionId, text)) } }
        }
        _state.update { it.copy(question = null) }
    }

    fun confirmStep() {
        val a = _state.value.attempt ?: return
        socket?.emit("agent:step_confirm", stepConfirm(a.stepIndex))
        _state.update { it.copy(attempt = a.copy(awaitingConfirm = false)) }
    }

    /**
     * The verdict on a step that ran: "ok" (Worked), "retry" (Try again) or "stop". Stop goes as
     * agent:step_correct, which the backend reads as the verdict "stop" for that step.
     */
    fun reviewStep(verdict: String) {
        val a = _state.value.attempt ?: return
        val r = a.review ?: return
        if (verdict == "stop") socket?.emit("agent:step_correct", stepCorrect(r.stepIndex))
        else socket?.emit("agent:step_confirm", stepVerdict(r.stepIndex, verdict))
        _state.update { it.copy(attempt = a.copy(review = null)) }
    }

    fun correctStep() {
        val a = _state.value.attempt ?: return
        socket?.emit("agent:step_correct", stepCorrect(a.stepIndex))
        _state.update { it.copy(attempt = a.copy(awaitingConfirm = false)) }
    }

    private fun act(block: suspend (GxClient) -> Any?) = viewModelScope.launch {
        val c = client() ?: return@launch
        try { block(c) } catch (e: GxError) { _state.update { it.copy(error = e) } }
    }

    fun clearError() = _state.update { it.copy(error = null) }

    override fun onCleared() {
        leave()
    }
}
