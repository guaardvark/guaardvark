package com.guaardvark.mobile.voice

import com.guaardvark.mobile.net.FakeSocketIoServer
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.SocketState
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.json.JSONArray
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64
import kotlin.math.PI
import kotlin.math.sin

/**
 * The voice stream against a fake Socket.IO server. The server's answers are the payloads of
 * backend/socketio_events.py:handle_voice_stream_end (`voice:final_transcript {text, session_id,
 * processing_time}`, `voice:error {message, session_id}`); the bytes the server collects are
 * exactly what handle_voice_stream_chunk appends to its buffer.
 */
class VoiceStreamTest {
    private val fake = FakeSocketIoServer().also { it.start() }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var socket: GxSocket? = null

    @After fun stop() {
        scope.cancel()
        socket?.disconnect()
        fake.shutdown()
    }

    private suspend fun connected(): GxSocket {
        val s = GxSocket(GxClient(MachineAddress(fake.server.hostName, fake.server.port), { null })).also { socket = it }
        s.connect()
        withTimeout(15_000) { s.state.first { it is SocketState.Connected } }
        return s
    }

    /** Each voice:stream_chunk's binary attachment, in order: the server's buffer for [id]. */
    private fun bufferFor(id: String): ByteArray {
        val out = ByteArrayOutputStream()
        val packets = fake.received.toList()
        var i = 0
        while (i < packets.size) {
            val p = packets[i]
            if (p.startsWith("451-[") && p.contains("\"voice:stream_chunk\"")) {
                val payload = JSONArray(p.substringAfter("451-")).getJSONObject(1)
                if (payload.getString("session_id") == id) {
                    // The audio field is a placeholder; the bytes follow as a base64 binary packet.
                    assertTrue(payload.getJSONObject("audio").getBoolean("_placeholder"))
                    val bin = packets[i + 1]
                    assertTrue("binary attachment expected after $p", bin.startsWith("b"))
                    // engine.io-client wraps base64 at 76 columns; python-engineio's b64decode skips the line breaks.
                    out.write(Base64.getMimeDecoder().decode(bin.substring(1)))
                }
            }
            i++
        }
        return out.toByteArray()
    }

    /** Answers stream_end for [id] as handle_voice_stream_end does, once it arrives. */
    private fun answerEnd(id: String, json: String) = scope.launch {
        while (fake.events("voice:stream_end").none { it.contains(id) }) delay(20)
        fake.push(json.substringBefore('|'), json.substringAfter('|'))
    }

    @Test fun streamsAWavFileTheHandlerCanDecodeAndReturnsTheTranscript() = runBlocking {
        val s = connected()
        val stream = VoiceStream.start(s, scope, "voice_1_abcde")!!
        val second = sine(16_000)
        // Recorder frames of 100 ms, as VoiceRecorder delivers them.
        second.toList().chunked(1600).forEach { stream.send(Wav.pcmBytes(it.toShortArray())) }
        answerEnd(stream.id, """voice:final_transcript|{"text":" Hello there ","session_id":"voice_1_abcde","processing_time":0.42}""")
        val result = stream.finish(10_000)

        assertEquals(Transcript.Heard("Hello there", 0.42), result)
        assertEquals(1, fake.events("voice:stream_start").count { it.contains("voice_1_abcde") })
        val bytes = bufferFor("voice_1_abcde")
        assertEquals(44 + 32_000, bytes.size)
        assertEquals(stream.bytesSent, bytes.size.toLong())
        assertArrayEquals(Wav.streamingHeader(), bytes.copyOfRange(0, 44))
        val le = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(16_000, le.getInt(24))
        assertEquals(1.toShort(), le.getShort(22))
        assertEquals(16.toShort(), le.getShort(34))
        // Kept for tools/voice_decode_check.py, which runs the backend's decode_audio on it.
        File("build/voice").mkdirs()
        File("build/voice/streamed.wav").writeBytes(bytes)
    }

    @Test fun anErrorForThisStreamIsTheMachinesOwnWords() = runBlocking {
        val s = connected()
        val stream = VoiceStream.start(s, scope, "voice_2_abcde")!!
        stream.send(Wav.pcmBytes(sine(1600)))
        answerEnd(stream.id, """voice:error|{"message":"faster-whisper not available","session_id":"voice_2_abcde"}""")
        assertEquals(Transcript.Failed("faster-whisper not available"), stream.finish(10_000))
    }

    @Test fun anAnswerForAnotherStreamIsIgnored() = runBlocking {
        val s = connected()
        val stream = VoiceStream.start(s, scope, "voice_3_abcde")!!
        answerEnd(stream.id, """voice:final_transcript|{"text":"not mine","session_id":"voice_other"}""")
        assertEquals(Transcript.TimedOut, stream.finish(1_500))
    }

    @Test fun nothingIsStartedWithoutAConnection() {
        val s = GxSocket(GxClient(MachineAddress(fake.server.hostName, fake.server.port), { null })).also { socket = it }
        assertNull(VoiceStream.start(s, scope))
        assertTrue(fake.received.isEmpty())
    }

    private fun sine(n: Int) = ShortArray(n) { (sin(2 * PI * 440 * it / 16_000.0) * 8000).toInt().toShort() }
}
