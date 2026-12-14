package com.guaardvark.mobile.voice

import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.ByteArrayOutputStream

/**
 * One utterance sent the way the web UI's microphone sends it: the whole recording as one
 * multipart POST /api/voice/speech-to-text with an `audio` part (voiceService.js:
 * transcribeUtterance). That route, unlike voice:stream_*, uses the machine's whisper-server
 * when configured, refuses while the machine is overloaded (503), rate-limits (429) and names a
 * missing speech model (409 SPEECH_MODEL_MISSING); backend/api/voice_api.py:_speech_to_text_response.
 *
 * The file is a WAV of the PCM handed to [send] ([Wav]): "wav" is in the route's
 * SUPPORTED_AUDIO_FORMATS and PyAV decodes it without an encoder on the phone.
 */
class VoiceUpload(private val client: GxClient) : Utterance {
    private val pcm = ByteArrayOutputStream()
    private var cancelled = false

    val bytes: Int get() = pcm.size()

    override fun send(bytes: ByteArray) {
        if (!cancelled) pcm.write(bytes)
    }

    override fun cancel() {
        cancelled = true
        pcm.reset()
    }

    /** The recording as the route receives it. */
    fun wav(): ByteArray = Wav.header(pcm.size()) + pcm.toByteArray()

    override suspend fun finish(timeoutMs: Long): Transcript {
        // voiceSessionEngine.js MIN_BLOB_BYTES: a fragment this small is not sent.
        if (cancelled || pcm.size() < MIN_PCM_BYTES) return Transcript.Heard("", null)
        val part = MultipartBody.Part.createFormData(
            "audio", FILE_NAME, wav().toRequestBody("audio/wav".toMediaType()),
        )
        return withTimeoutOrNull(timeoutMs) {
            try {
                val r = client.on(client.voice, PATH) { speechToText(part) }
                Transcript.Heard((r.text ?: r.transcribedText).orEmpty().trim(), r.processingTime)
            } catch (e: GxError) {
                classify(e)
            }
        } ?: Transcript.TimedOut
    }

    companion object {
        const val PATH = "/api/voice/speech-to-text"
        const val FILE_NAME = "utterance.wav"
        const val MIN_PCM_BYTES = 1000

        /** The route's refusals as voiceSessionEngine.js:_onSttError sorts them. */
        fun classify(e: GxError): Transcript = when (e) {
            is GxError.Refused -> Transcript.Refused(e)
            is GxError.Server -> when {
                e.status == 400 && e.serverMessage?.contains("no speech", ignoreCase = true) == true -> Transcript.Heard("", null)
                e.status == 409 || e.code == "SPEECH_MODEL_MISSING" -> Transcript.ModelMissing(e.serverMessage ?: "")
                e.status == 429 -> Transcript.RateLimited
                e.status == 503 -> Transcript.Busy
                else -> Transcript.Failed(e.serverMessage ?: "HTTP ${e.status}")
            }
            is GxError.Unreachable, is GxError.HomeNetworkOnly, is GxError.Untrusted -> Transcript.Unreachable
            is GxError.NotFound -> Transcript.Failed(e.message ?: PATH)
            is GxError.Malformed -> Transcript.Failed(e.message ?: "")
        }
    }
}
