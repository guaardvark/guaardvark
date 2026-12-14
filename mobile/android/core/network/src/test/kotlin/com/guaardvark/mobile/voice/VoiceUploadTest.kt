package com.guaardvark.mobile.voice

import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.InetAddress

/**
 * Utterances sent to POST /api/voice/speech-to-text. Each answer is copied from
 * backend/api/voice_api.py:_speech_to_text_response (and speech_to_text for 429, whose body is
 * backend/utils/response_utils.py:error_response).
 */
class VoiceUploadTest {
    private val server = MockWebServer().also { it.start(InetAddress.getByName("127.0.0.1"), 0) }
    private val client = GxClient(MachineAddress(server.hostName, server.port), { null })

    @After fun stop() = server.shutdown()

    private fun answer(code: Int, body: String) =
        server.enqueue(MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body))

    private fun utterance(seconds: Double = 0.5) = VoiceUpload(client).apply {
        send(Wav.pcmBytes(ShortArray((16_000 * seconds).toInt()) { (it % 200 - 100).toShort() }))
    }

    @Test fun sendsOneWavFileInTheAudioPartAndReadsTheText() = runBlocking {
        // _speech_to_text_response: the faster-whisper success body.
        answer(200, """{"text":"hello there","transcribed_text":"hello there","duration":0.5,"processing_time":0.21,"model_used":"base.en","engine":"faster-whisper"}""")
        val u = utterance()
        assertEquals(Transcript.Heard("hello there", 0.21), u.finish(10_000))
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/voice/speech-to-text", req.path)
        assertTrue(req.getHeader("Content-Type")!!.startsWith("multipart/form-data"))
        val body = req.body.readByteArray()
        val text = String(body, Charsets.ISO_8859_1)
        assertTrue(text.contains("""name="audio"; filename="utterance.wav""""))
        assertTrue(text.contains("Content-Type: audio/wav"))
        // A finished WAV: RIFF size and data size are the real lengths, not the streaming 0xFFFFFFFF.
        val riff = text.indexOf("RIFF")
        val wav = body.copyOfRange(riff, riff + 44 + 16_000)
        val bb = java.nio.ByteBuffer.wrap(wav).order(java.nio.ByteOrder.LITTLE_ENDIAN)
        assertEquals(36 + 16_000, bb.getInt(4))
        assertEquals(16_000, bb.getInt(40))
        assertEquals(16_000, bb.getInt(24))
    }

    @Test fun noSpeechIsAnEmptyTranscriptNotAnError() = runBlocking {
        answer(400, """{"error": "No speech detected in audio"}""")
        assertEquals(Transcript.Heard("", null), utterance().finish(10_000))
    }

    @Test fun missingModelKeepsTheMachinesWords() = runBlocking {
        // _speech_model_missing_response with faster_whisper_utils.SPEECH_MODEL_MISSING_MESSAGE.
        answer(409, """{"error":"Install the speech model to use voice","code":"SPEECH_MODEL_MISSING","model_type":"whisper","model_id":"base.en"}""")
        assertEquals(Transcript.ModelMissing("Install the speech model to use voice"), utterance().finish(10_000))
    }

    @Test fun overloadAndRateLimitAreSkippedNotFailed() = runBlocking {
        answer(503, """{"error":"System is currently overloaded. Please wait before making voice requests.","system_status":{"system_overloaded":true}}""")
        assertEquals(Transcript.Busy, utterance().finish(10_000))
        answer(429, """{"success":false,"timestamp":"2026-10-30T10:00:00","status_code":429,"message":"Rate limit exceeded: Too many requests","error":{"code":"RATE_LIMITED","message":"Rate limit exceeded: Too many requests"}}""")
        assertEquals(Transcript.RateLimited, utterance().finish(10_000))
    }

    @Test fun otherFailuresCarryTheServerText() = runBlocking {
        answer(500, """{"error":"Speech recognition failed: bad header"}""")
        assertEquals(Transcript.Failed("Speech recognition failed: bad header"), utterance().finish(10_000))
    }

    @Test fun aFragmentOrACancelledUtteranceIsNeverSent() = runBlocking {
        val tiny = VoiceUpload(client).apply { send(ByteArray(100)) }
        assertEquals(Transcript.Heard("", null), tiny.finish(10_000))
        val gone = utterance().apply { cancel() }
        assertEquals(Transcript.Heard("", null), gone.finish(10_000))
        assertEquals(0, server.requestCount)
    }
}
