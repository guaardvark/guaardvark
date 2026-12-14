package com.guaardvark.mobile.voice

import android.content.Context
import android.os.SystemClock
import com.guaardvark.mobile.R
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.TtsBody
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

/** What the voice session is doing, for the mic buttons and the Voice tool. */
enum class VoicePhase { OFF, LISTENING, HEARING, TRANSCRIBING, WAITING, SPEAKING }

/** How the mic was opened: held down, one utterance (tap to talk), or hands-free. */
enum class MicKind { HOLD, TOGGLE, HANDSFREE }

/**
 * A line for the person: what went wrong or what to do. Shown from [webKey] (the web UI's
 * translation, with [args]) when it has one, else the app's string [res], else [text] (the
 * machine's own words).
 */
data class VoiceNotice(
    val error: Boolean,
    val webKey: String? = null,
    val res: Int? = null,
    val text: String? = null,
    val args: Map<String, String> = emptyMap(),
)

data class VoiceState(
    val phase: VoicePhase = VoicePhase.OFF,
    val mic: MicKind? = null,
    /** RMS 0..1 of the last frame, for the meter. */
    val level: Float = 0f,
    /** The last transcripts, newest last (VoiceChatPage "Recently heard"). */
    val heard: List<String> = emptyList(),
    val notice: VoiceNotice? = null,
    /** The mic would not open; DENIED means the permission is off in system settings. */
    val micProblem: MicUnavailable.Reason? = null,
)

/**
 * Where transcripts go: the chat on screen (the web UI's voice sink, VoiceSessionContext's
 * useVoiceSink). It sends each as a voice message and reports the reply's end with
 * [VoiceController.replyFinished].
 */
interface VoiceSink {
    val client: GxClient
    val socket: GxSocket
    fun deliver(text: String)
}

/**
 * The app's one microphone session, as contexts/voiceSessionEngine.js is the web UI's: it
 * owns the mic, segments speech, sends each finished utterance to the machine (POST
 * /api/voice/speech-to-text, [VoiceUpload]), hands transcripts to the chat, and speaks the reply. The mic is gated while
 * a reply is spoken so the speakers are not transcribed (unless barge-in is on and the person
 * talks clearly louder).
 *
 * Everything runs on one thread, so no two events race over the utterance being built.
 */
@Singleton
@OptIn(ExperimentalCoroutinesApi::class)
class VoiceController @Inject constructor(
    @ApplicationContext private val context: Context,
    private val store: VoiceSettingsStore,
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
    val settings: StateFlow<VoiceSettings> = store.settings.stateIn(scope, SharingStarted.Eagerly, VoiceSettings())

    private val _state = MutableStateFlow(VoiceState())
    val state: StateFlow<VoiceState> = _state.asStateFlow()

    private var sink: VoiceSink? = null
    private var micJob: Job? = null
    private var speakJob: Job? = null
    private val player = ReplyPlayer(context)

    // The utterance being built (touched on the controller's thread only).
    private val preroll = ArrayDeque<ShortArray>()
    private var pending = mutableListOf<ShortArray>()
    private var stream: Utterance? = null
    private var speechStart = 0L
    private var holdConfirmed = false
    private var micOpenedAt = 0L
    private var heardSpeech = false

    fun updateSettings(transform: (VoiceSettings) -> VoiceSettings) = scope.launch { store.update(transform) }

    fun attach(s: VoiceSink) = scope.launch { sink = s }

    /** The chat left: its mic stops. */
    fun detach(s: VoiceSink) = scope.launch {
        if (sink === s) {
            sink = null
            stopNow()
        }
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    // --- Gestures -------------------------------------------------------------------------

    /** A finger went down on a mic: record at once, so the first word is kept if it becomes a hold. */
    fun pressStart() = scope.launch {
        if (_state.value.mic == MicKind.HANDSFREE || _state.value.mic == MicKind.TOGGLE) return@launch
        stopSpeakingNow()
        holdConfirmed = false
        openMic(MicKind.HOLD)
    }

    /** The press became a hold (push to talk): keep what was recorded and keep recording. */
    fun holdConfirmed() = scope.launch {
        if (_state.value.mic != MicKind.HOLD) return@launch
        holdConfirmed = true
        _state.update { it.copy(phase = VoicePhase.HEARING) }
        val s = openStream() ?: return@launch closeMic()
        pending.forEach { s.send(Wav.pcmBytes(it)) }
        pending.clear()
    }

    /** The finger lifted: a hold sends the utterance; a tap does what the activation mode says. */
    fun pressEnd() = scope.launch {
        if (_state.value.mic != MicKind.HOLD) {
            tapNow()
            return@launch
        }
        val held = holdConfirmed
        val duration = SystemClock.elapsedRealtime() - micOpenedAt
        val s = stream
        val rest = pending.toList()
        stream = null
        pending.clear()
        closeMic()
        if (!held) {
            s?.cancel()
            tapNow()
            return@launch
        }
        if (s == null) return@launch
        if (duration < VoiceSettings.MIN_PUSH_MS) {
            s.cancel()
            web("messages.voiceSession.holdLonger", false)
            return@launch
        }
        rest.forEach { s.send(Wav.pcmBytes(it)) }
        transcribe(s, MicKind.HOLD)
    }

    fun tap() = scope.launch { tapNow() }

    private fun tapNow() {
        val st = _state.value
        when {
            st.phase == VoicePhase.SPEAKING && st.mic == null -> stopSpeakingNow()
            st.mic == MicKind.HANDSFREE || st.mic == MicKind.TOGGLE -> stopNow()
            else -> when (settings.value.mode) {
                ActivationMode.PUSH -> web("messages.voiceSession.pushToTalkHint", false)
                ActivationMode.TOGGLE -> openMic(MicKind.TOGGLE)
                ActivationMode.HANDSFREE -> openMic(MicKind.HANDSFREE)
            }
        }
    }

    /** Stops listening, speaking and any utterance in progress. */
    fun stop() = scope.launch { stopNow() }

    fun stopSpeaking() = scope.launch { stopSpeakingNow() }

    /**
     * The chat's voice turn ended; [reply] is its text, spoken when Speak replies is on. Null
     * (stopped, failed) only resumes listening.
     */
    fun replyFinished(client: GxClient, reply: String?) = scope.launch {
        val text = reply?.takeIf { it.isNotBlank() }
        if (text == null || !settings.value.ttsEnabled) {
            resumeAfterTurn()
            return@launch
        }
        speakNow(client, text)
    }

    // --- The microphone -------------------------------------------------------------------

    private fun openMic(kind: MicKind) {
        if (micJob?.isActive == true) return
        if (sink == null) {
            web("messages.voiceSession.noChatOpen", true)
            return
        }
        val vad = VadSegmenter(settings.value.vad())
        resetUtterance()
        micOpenedAt = SystemClock.elapsedRealtime()
        heardSpeech = false
        _state.update {
            it.copy(mic = kind, phase = if (kind == MicKind.HOLD) VoicePhase.HEARING else VoicePhase.LISTENING, notice = null, micProblem = null)
        }
        if (kind == MicKind.HANDSFREE && settings.value.keepListening) VoiceService.start(context)
        micJob = scope.launch {
            try {
                Microphone.frames().collect { frame -> onFrame(kind, vad, frame) }
            } catch (e: MicUnavailable) {
                _state.update { it.copy(micProblem = e.reason) }
                when (e.reason) {
                    MicUnavailable.Reason.DENIED -> app(R.string.voice_mic_denied, true)
                    MicUnavailable.Reason.NO_DEVICE -> web("messages.voiceSession.noMic", true)
                    MicUnavailable.Reason.BUSY -> web("messages.voiceSession.micBusy", true)
                }
                closeMic()
            }
        }
    }

    private fun onFrame(kind: MicKind, vad: VadSegmenter, frame: ShortArray) {
        val now = SystemClock.elapsedRealtime()
        val level = Wav.level(frame)
        _state.update { it.copy(level = level.toFloat()) }
        if (kind == MicKind.HOLD) {
            val s = stream
            if (s == null) pending += frame else batch(s, frame)
            return
        }
        val st = _state.value
        val cfg = settings.value
        // Gated while a reply is spoken or awaited: the speakers must not be transcribed.
        if (st.phase == VoicePhase.SPEAKING) {
            if (cfg.bargeIn && level >= cfg.silenceThreshold * VoiceSettings.BARGE_IN_MULTIPLIER) {
                stopSpeakingNow()
            } else {
                vad.reset()
                return
            }
        }
        if (st.phase == VoicePhase.WAITING || st.phase == VoicePhase.TRANSCRIBING && kind == MicKind.TOGGLE) {
            vad.reset()
            return
        }
        if (!vad.speaking) {
            preroll.addLast(frame)
            while (preroll.size > PREROLL_FRAMES) preroll.removeFirst()
        }
        when (val e = vad.push(level, now)) {
            is VadEvent.SpeechStart -> {
                heardSpeech = true
                speechStart = now
                pending = preroll.toMutableList()
                preroll.clear()
                _state.update { it.copy(phase = VoicePhase.HEARING) }
                return
            }
            is VadEvent.SpeechEnd -> {
                pending += frame
                val s = stream ?: openStream()
                if (s != null) {
                    pending.forEach { s.send(Wav.pcmBytes(it)) }
                    transcribe(s, kind)
                }
                resetUtterance()
                if (kind == MicKind.TOGGLE) closeMic(keepPhase = true)
                return
            }
            is VadEvent.Discard -> {
                stream?.cancel()
                resetUtterance()
                _state.update { it.copy(phase = VoicePhase.LISTENING) }
                return
            }
            null -> Unit
        }
        if (vad.speaking) {
            val s = stream
            if (s != null) {
                batch(s, frame)
            } else {
                pending += frame
                // Collecting starts once it is clearly speech; a cough is discarded and never sent.
                if (now - speechStart >= cfg.minSpeechDuration) {
                    val opened = openStream()
                    if (opened == null) {
                        resetUtterance()
                        return
                    }
                    pending.forEach { opened.send(Wav.pcmBytes(it)) }
                    pending.clear()
                }
            }
        } else if (kind == MicKind.TOGGLE && !heardSpeech && now - micOpenedAt > VoiceSettings.NO_SPEECH_TIMEOUT_MS) {
            web("messages.voiceSession.noSpeechTimeout", false)
            closeMic()
        }
    }

    /** Frames are sent about four times a second (voiceSessionEngine.js RECORDER_TIMESLICE_MS). */
    private fun batch(s: Utterance, frame: ShortArray) {
        pending += frame
        if (pending.size >= BATCH_FRAMES) {
            val joined = ShortArray(pending.sumOf { it.size })
            var at = 0
            pending.forEach { f -> f.copyInto(joined, at); at += f.size }
            s.send(Wav.pcmBytes(joined))
            pending.clear()
        }
    }

    /** A new utterance for the chat's machine, sent to POST /api/voice/speech-to-text when it ends. */
    private fun openStream(): Utterance? {
        val target = sink ?: return null
        return VoiceUpload(target.client).also { stream = it }
    }

    private fun transcribe(s: Utterance, kind: MicKind) {
        stream = null
        _state.update { it.copy(phase = VoicePhase.TRANSCRIBING) }
        scope.launch {
            when (val t = s.finish()) {
                is Transcript.Heard -> if (t.text.isEmpty()) {
                    app(R.string.voice_nothing_heard, false)
                    resumeAfterTurn()
                } else {
                    _state.update { it.copy(heard = (it.heard + t.text).takeLast(HEARD_HISTORY)) }
                    val target = sink
                    if (target == null) {
                        web("messages.voiceSession.noChatOpen", true)
                        resumeAfterTurn()
                    } else {
                        _state.update { it.copy(phase = VoicePhase.WAITING) }
                        target.deliver(t.text)
                    }
                }
                is Transcript.Failed -> {
                    web("messages.voiceSession.transcribeFailed", true, mapOf("reason" to t.message))
                    resumeAfterTurn()
                }
                Transcript.NotConnected -> {
                    app(R.string.voice_not_connected, true)
                    resumeAfterTurn()
                }
                Transcript.TimedOut -> {
                    app(R.string.voice_timed_out, true)
                    resumeAfterTurn()
                }
                // voiceSessionEngine.js:_onSttError: a missing model stops the session, in the machine's words.
                is Transcript.ModelMissing -> {
                    _state.update { it.copy(notice = VoiceNotice(true, text = t.message.ifBlank { null }, webKey = "messages.voiceSession.sttFailed".takeIf { t.message.isBlank() })) }
                    stopNow()
                }
                Transcript.RateLimited -> {
                    web("messages.voiceSession.rateLimited", false)
                    resumeAfterTurn()
                }
                Transcript.Busy -> {
                    web("messages.voiceSession.busy", false)
                    resumeAfterTurn()
                }
                Transcript.Unreachable -> {
                    web("messages.voiceSession.backendOffline", true)
                    resumeAfterTurn()
                }
                is Transcript.Refused -> {
                    _state.update { it.copy(notice = VoiceNotice(true, text = t.error.serverMessage)) }
                    resumeAfterTurn()
                }
            }
            if (_state.value.phase == VoicePhase.WAITING) {
                delay(AWAIT_REPLY_TIMEOUT_MS)
                if (_state.value.phase == VoicePhase.WAITING) resumeAfterTurn()
            }
        }
    }

    private fun resumeAfterTurn() {
        _state.update {
            it.copy(phase = if (it.mic == MicKind.HANDSFREE) VoicePhase.LISTENING else if (it.mic == MicKind.HOLD) VoicePhase.HEARING else VoicePhase.OFF)
        }
    }

    private fun resetUtterance() {
        stream = null
        pending = mutableListOf()
        preroll.clear()
    }

    private fun closeMic(keepPhase: Boolean = false) {
        val kind = _state.value.mic
        micJob?.cancel()
        micJob = null
        if (kind == MicKind.HANDSFREE) VoiceService.stop(context)
        _state.update {
            it.copy(mic = null, level = 0f, phase = if (keepPhase || it.phase == VoicePhase.SPEAKING || it.phase == VoicePhase.WAITING) it.phase else VoicePhase.OFF)
        }
    }

    private fun stopNow() {
        stream?.cancel()
        resetUtterance()
        closeMic()
        stopSpeakingNow()
        _state.update { it.copy(phase = VoicePhase.OFF) }
    }

    // --- Speaking replies -----------------------------------------------------------------

    private fun stopSpeakingNow() {
        speakJob?.cancel()
        speakJob = null
        if (_state.value.phase == VoicePhase.SPEAKING) resumeAfterTurn()
    }

    /** VoiceContext.speak: chunks synthesized one ahead of the one playing. */
    private fun speakNow(client: GxClient, text: String) {
        speakJob?.cancel()
        val chunks = ReplySpeech.chunks(ReplySpeech.clean(text))
        if (chunks.isEmpty()) return resumeAfterTurn()
        _state.update { it.copy(phase = VoicePhase.SPEAKING) }
        speakJob = scope.launch {
            try {
                var next: Deferred<String?>? = async { synthesize(client, chunks[0]) }
                for (i in chunks.indices) {
                    val url = next?.await() ?: break
                    next = if (i + 1 < chunks.size) async { synthesize(client, chunks[i + 1]) } else null
                    if (!player.play(client, url)) {
                        app(R.string.voice_playback_failed, true)
                        next?.cancel()
                        break
                    }
                }
                delay(VoiceSettings.PLAYBACK_TAIL_MS)
            } catch (e: CancellationException) {
                throw e
            } finally {
                if (_state.value.phase == VoicePhase.SPEAKING) resumeAfterTurn()
            }
        }
    }

    /** POST /api/voice/text-to-speech; a refusal or "no voice installed" is shown in the machine's words. */
    private suspend fun synthesize(client: GxClient, chunk: String): String? = try {
        client.on(client.voice, "/api/voice/text-to-speech") { textToSpeech(TtsBody(chunk, settings.value.voice)) }.audioUrl
            ?: null.also { app(R.string.voice_playback_failed, true) }
    } catch (e: GxError) {
        _state.update { it.copy(notice = VoiceNotice(true, text = e.message, res = R.string.voice_playback_failed.takeIf { e.message == null })) }
        null
    }

    private fun web(key: String, error: Boolean, args: Map<String, String> = emptyMap()) =
        _state.update { it.copy(notice = VoiceNotice(error, webKey = key, args = args)) }

    private fun app(res: Int, error: Boolean) = _state.update { it.copy(notice = VoiceNotice(error, res = res)) }

    companion object {
        /** 300 ms kept from before speech started, so its first sound is not cut. */
        private const val PREROLL_FRAMES = 15
        private const val BATCH_FRAMES = 12
        private const val HEARD_HISTORY = 20
        /** voiceSessionEngine.js AWAIT_REPLY_TIMEOUT_MS: a reply that never ends stops holding the mic. */
        private const val AWAIT_REPLY_TIMEOUT_MS = 180_000L
    }
}
