package com.guaardvark.mobile.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The ports of the web UI's voice logic, against the cases its own code describes. */
class VoiceLogicTest {
    private val vad = VoiceSettings().vad()

    /** Feeds [level] every 10 ms from [from] to [to] and returns the events. */
    private fun VadSegmenter.feed(level: Double, from: Long, to: Long) =
        (from until to step 10).mapNotNull { push(level, it) }

    @Test fun defaultsMatchVoiceDefaultsJs() {
        assertEquals(VadConfig(threshold = 0.03, hysteresis = 0.6, startConfirmMs = 60, silenceMs = 1500, minSpeechMs = 300, maxSegmentMs = 30_000), vad)
        assertEquals(ActivationMode.HANDSFREE, VoiceSettings().mode)
    }

    @Test fun normalizeClampsToTheSliderLimits() {
        val n = VoiceSettings(activation = "nonsense", silenceThreshold = 5.0, silenceTimeout = 10, maxSegmentDuration = 999_999, minSpeechDuration = 0).normalized()
        assertEquals("handsfree", n.activation)
        assertEquals(0.2, n.silenceThreshold, 0.0)
        assertEquals(1000, n.silenceTimeout)
        assertEquals(60_000, n.maxSegmentDuration)
        assertEquals(100, n.minSpeechDuration)
    }

    @Test fun aClickDoesNotStartSpeech() {
        val s = VadSegmenter(vad)
        assertTrue(s.feed(0.5, 0, 40).isEmpty())
        assertTrue(s.feed(0.0, 40, 100).isEmpty())
        assertTrue(!s.speaking)
    }

    @Test fun speechStartsAfterConfirmAndEndsAfterSilence() {
        val s = VadSegmenter(vad)
        val start = s.feed(0.1, 0, 1000)
        assertEquals(listOf(VadEvent.SpeechStart(0)), start)
        // A dip above threshold × hysteresis keeps it going.
        assertTrue(s.feed(0.02, 1000, 2000).isEmpty())
        val end = s.feed(0.0, 2000, 4000)
        assertEquals(VadEvent.SpeechEnd("silence", 1990), end.single())
    }

    @Test fun tooShortIsADiscard() {
        val s = VadSegmenter(vad)
        s.feed(0.1, 0, 200)
        val end = s.feed(0.0, 200, 2000)
        assertTrue(end.single() is VadEvent.Discard)
    }

    @Test fun longSpeechIsCutAtTheMaximum() {
        val s = VadSegmenter(vad.copy(maxSegmentMs = 10_000))
        val events = s.feed(0.1, 0, 10_050)
        assertEquals(VadEvent.SpeechEnd("max", 10_000), events.last())
    }

    @Test fun replyChunksFollowReplySpeechJs() {
        val text = "One. Two! Three? Four. Five."
        assertEquals(listOf("One. Two! Three?", "Four. Five."), ReplySpeech.chunks(text))
        val long = "a".repeat(400) + ". Short."
        assertEquals(listOf("a".repeat(400) + ".", "Short."), ReplySpeech.chunks(long))
        assertTrue(ReplySpeech.chunks("   ").isEmpty())
    }

    @Test fun cleaningDropsMarkdownButKeepsWords() {
        val md = "# Title\n\n**Bold** and `code` with a [link](http://x).\n\n```\nprint(1)\n```\n- item one\n- well-known item"
        val spoken = ReplySpeech.clean(md)
        assertTrue(spoken, !spoken.contains("**") && !spoken.contains("`") && !spoken.contains("http"))
        assertTrue(spoken, spoken.contains("Bold and code with a link"))
        assertTrue(spoken, spoken.contains("well-known"))
        assertTrue(spoken.endsWith("."))
    }

    @Test fun wavHeaderOfAFinishedFileHasItsSizes() {
        val h = Wav.header(32_000)
        assertEquals("RIFF", String(h, 0, 4))
        assertEquals(36 + 32_000, java.nio.ByteBuffer.wrap(h).order(java.nio.ByteOrder.LITTLE_ENDIAN).getInt(4))
        assertEquals(0.0, Wav.level(ShortArray(10)), 0.0)
        assertEquals(1.0, Wav.level(ShortArray(4) { Short.MIN_VALUE }), 1e-9)
    }
}
