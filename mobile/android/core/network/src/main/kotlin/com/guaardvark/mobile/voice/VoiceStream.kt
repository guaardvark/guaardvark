package com.guaardvark.mobile.voice

import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.SocketState
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject
import java.util.UUID

/** How one spoken utterance ended. */
sealed interface Transcript {
    /** voice:final_transcript; [text] is empty when nothing was said. */
    data class Heard(val text: String, val processingTime: Double?) : Transcript

    /** voice:error: the machine's own words ("faster-whisper not available", a decoder error). */
    data class Failed(val message: String) : Transcript

    /** The socket is not connected, so the machine never saw the audio. */
    data object NotConnected : Transcript

    /** No answer within the wait (the machine may still be transcribing). */
    data object TimedOut : Transcript

    /**
     * 409 SPEECH_MODEL_MISSING from POST /api/voice/speech-to-text: [message] names the model to
     * install. The web UI stops the session (voiceSessionEngine.js:_onSttError, "model").
     */
    data class ModelMissing(val message: String) : Transcript

    /** 429 from the route's rate limit: this utterance was skipped. */
    data object RateLimited : Transcript

    /** 503: the machine reports itself overloaded; this utterance was skipped. */
    data object Busy : Transcript

    /** The machine refused the call (auth_guard, host check); shown as the web UI shows refusals. */
    data class Refused(val error: com.guaardvark.mobile.net.GxError.Refused) : Transcript

    /** The machine did not answer at all. */
    data object Unreachable : Transcript
}

/** One utterance on its way to the machine: audio goes in with [send], the transcript comes out of [finish]. */
interface Utterance {
    /** Appends 16 kHz mono 16-bit PCM (after any header the transport needs). */
    fun send(bytes: ByteArray)

    suspend fun finish(timeoutMs: Long = VoiceStream.DEFAULT_TIMEOUT_MS): Transcript

    fun cancel()
}

/**
 * Not used by the app's microphone, which sends each utterance to POST /api/voice/speech-to-text
 * ([VoiceUpload]) as the web UI does; kept for the live check's comparison of the two paths.
 *
 * One utterance streamed over Socket.IO as the web UI's voiceService.js streams it
 * (startVoiceStream, sendVoiceChunk, stopVoiceStream), handled by backend/socketio_events.py:
 *
 * - `voice:stream_start {session_id}` makes an empty buffer and joins room voice_<id>;
 * - `voice:stream_chunk {session_id, audio: bytes}` appends the bytes (socket.io-client sends a
 *   ByteArray as a binary attachment, which python-socketio hands the handler as `bytes`);
 * - `voice:stream_end {session_id}` decodes the whole buffer (PyAV) and transcribes it with the
 *   speech model chosen in Settings → Voice, answering `voice:final_transcript {text, session_id,
 *   processing_time}` or `voice:error {message, session_id}` in that room.
 *
 * The id is unique per utterance (voiceService.js: `<session>_<time>_<random>`), because the
 * answer may arrive after the next utterance began. The first chunk is [Wav.streamingHeader];
 * the rest are PCM ([Wav]).
 */
class VoiceStream private constructor(
    private val socket: GxSocket,
    val id: String,
    private val answer: CompletableDeferred<Transcript>,
    private val listeners: Job,
) : Utterance {
    var bytesSent = 0L
        private set

    /** Appends [bytes] to the machine's buffer for this utterance. */
    override fun send(bytes: ByteArray) {
        if (bytes.isEmpty()) return
        socket.emit("voice:stream_chunk", JSONObject().put("session_id", id).put("audio", bytes))
        bytesSent += bytes.size
    }

    /** Ends the utterance and waits for its transcript. */
    override suspend fun finish(timeoutMs: Long): Transcript {
        if (socket.state.value !is SocketState.Connected) {
            listeners.cancel()
            return Transcript.NotConnected
        }
        socket.emit("voice:stream_end", JSONObject().put("session_id", id))
        val result = withTimeoutOrNull(timeoutMs) { answer.await() } ?: Transcript.TimedOut
        listeners.cancel()
        return result
    }

    /** Drops the utterance: the machine is told it ended, and whatever it answers is ignored. */
    override fun cancel() {
        if (socket.state.value is SocketState.Connected) socket.emit("voice:stream_end", JSONObject().put("session_id", id))
        listeners.cancel()
    }

    companion object {
        /** Transcribing 30 s on a CPU-only machine takes a while; the web UI waits without a limit. */
        const val DEFAULT_TIMEOUT_MS = 120_000L

        fun newId(prefix: String = "voice"): String =
            "${prefix}_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(5)}"

        /**
         * Starts an utterance on [socket] and sends the WAV header. Returns null when the socket
         * is not connected (nothing is sent; say so rather than recording into nothing).
         */
        fun start(socket: GxSocket, scope: CoroutineScope, id: String = newId()): VoiceStream? {
            if (socket.state.value !is SocketState.Connected) return null
            val answer = CompletableDeferred<Transcript>()
            // Listening starts before stream_start goes out, so a fast answer is not missed.
            val listeners = scope.launch(start = CoroutineStart.UNDISPATCHED) {
                launch(start = CoroutineStart.UNDISPATCHED) {
                    socket.on("voice:final_transcript").collect { arg ->
                        val o = arg as? JSONObject ?: return@collect
                        if (o.optString("session_id") != id) return@collect
                        val time = if (o.has("processing_time") && !o.isNull("processing_time")) o.optDouble("processing_time") else null
                        answer.complete(Transcript.Heard(o.optString("text", "").trim(), time))
                    }
                }
                launch(start = CoroutineStart.UNDISPATCHED) {
                    socket.on("voice:error").collect { arg ->
                        val o = arg as? JSONObject ?: return@collect
                        if (o.optString("session_id") != id) return@collect
                        answer.complete(Transcript.Failed(o.optString("message").ifBlank { "Speech recognition failed" }))
                    }
                }
            }
            socket.emit("voice:stream_start", JSONObject().put("session_id", id))
            return VoiceStream(socket, id, answer, listeners).also { it.send(Wav.streamingHeader()) }
        }
    }
}
