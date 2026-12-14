package com.guaardvark.mobile.voice

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

/**
 * The audio the app streams to voice:stream_chunk: 16 kHz mono 16-bit PCM in a WAV container.
 *
 * backend/socketio_events.py:handle_voice_stream_end concatenates every chunk of a stream and
 * hands the bytes to backend/utils/faster_whisper_utils.py:decode_audio, which opens them with
 * PyAV (`av.open`), so the chunks together must be one file a demuxer can probe. Raw PCM has no
 * header and is not probed; the web UI's WebM/Opus needs an Opus encoder that MediaRecorder only
 * has from Android 10. WAV needs no encoder at all, so every supported phone (API 26 up) sends the
 * same thing. The header goes out first, before the length is known: its RIFF and data sizes are
 * 0xFFFFFFFF, which FFmpeg's WAV demuxer reads as "until the end of the input".
 *
 * 16 kHz is the rate decode_audio resamples to, so nothing is resampled on the machine.
 */
object Wav {
    const val SAMPLE_RATE = 16_000
    const val CHANNELS = 1
    const val BITS = 16
    const val BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * BITS / 8
    private const val UNKNOWN = -1 // 0xFFFFFFFF as an unsigned 32-bit size

    /** The 44-byte header of a stream whose length is not known yet. */
    fun streamingHeader(sampleRate: Int = SAMPLE_RATE, channels: Int = CHANNELS): ByteArray =
        header(sampleRate, channels, UNKNOWN, UNKNOWN)

    /** The header of a finished file with [dataBytes] of samples. */
    fun header(dataBytes: Int, sampleRate: Int = SAMPLE_RATE, channels: Int = CHANNELS): ByteArray =
        header(sampleRate, channels, 36 + dataBytes, dataBytes)

    private fun header(sampleRate: Int, channels: Int, riffSize: Int, dataSize: Int): ByteArray {
        val blockAlign = channels * BITS / 8
        return ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray(Charsets.US_ASCII)); putInt(riffSize)
            put("WAVE".toByteArray(Charsets.US_ASCII))
            put("fmt ".toByteArray(Charsets.US_ASCII)); putInt(16)
            putShort(1) // PCM
            putShort(channels.toShort())
            putInt(sampleRate)
            putInt(sampleRate * blockAlign)
            putShort(blockAlign.toShort())
            putShort(BITS.toShort())
            put("data".toByteArray(Charsets.US_ASCII)); putInt(dataSize)
        }.array()
    }

    /** Little-endian bytes of [samples], [count] of them. */
    fun pcmBytes(samples: ShortArray, count: Int = samples.size): ByteArray {
        val b = ByteBuffer.allocate(count * 2).order(ByteOrder.LITTLE_ENDIAN)
        for (i in 0 until count) b.putShort(samples[i])
        return b.array()
    }

    /**
     * RMS level 0..1 of [count] samples: the number the web UI's vad-processor worklet reports
     * and its silence threshold (0.03 by default) is measured against.
     */
    fun level(samples: ShortArray, count: Int = samples.size): Double {
        if (count <= 0) return 0.0
        var sum = 0.0
        for (i in 0 until count) {
            val v = samples[i] / 32768.0
            sum += v * v
        }
        return sqrt(sum / count)
    }
}
