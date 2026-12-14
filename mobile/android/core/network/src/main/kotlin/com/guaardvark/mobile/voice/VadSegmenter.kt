package com.guaardvark.mobile.voice

/** frontend/src/config/voiceDefaults.js:vadConfigFrom, the hands-free listener's parameters. */
data class VadConfig(
    val threshold: Double,
    val hysteresis: Double = 0.6,
    val startConfirmMs: Long = 60,
    val silenceMs: Long,
    val minSpeechMs: Long,
    val maxSegmentMs: Long,
)

sealed interface VadEvent {
    data class SpeechStart(val at: Long) : VadEvent
    data class SpeechEnd(val reason: String, val speechMs: Long) : VadEvent
    data class Discard(val speechMs: Long) : VadEvent
}

/**
 * frontend/src/utils/vadSegmenter.js, line for line: fed one RMS level per audio frame, it
 * reports where an utterance starts and ends. Speech must stay above the threshold for
 * startConfirmMs to start, keeps going while above threshold × hysteresis, and ends after
 * silenceMs below that; shorter than minSpeechMs is a discard, maxSegmentMs cuts it.
 */
class VadSegmenter(var config: VadConfig) {
    var speaking = false
        private set
    private var candidateSince: Long? = null
    private var speechStart = 0L
    private var lastLoud = 0L

    val pending: Boolean get() = candidateSince != null

    fun reset() {
        speaking = false
        candidateSince = null
        speechStart = 0L
        lastLoud = 0L
    }

    fun push(level: Double, now: Long): VadEvent? {
        val value = if (level.isFinite()) level else 0.0
        if (!speaking) {
            if (value >= config.threshold) {
                val since = candidateSince ?: now.also { candidateSince = it }
                if (now - since >= config.startConfirmMs) {
                    speaking = true
                    speechStart = since
                    lastLoud = now
                    candidateSince = null
                    return VadEvent.SpeechStart(speechStart)
                }
            } else {
                candidateSince = null
            }
            return null
        }
        if (value >= config.threshold * config.hysteresis) lastLoud = now
        val speechMs = lastLoud - speechStart
        if (now - speechStart >= config.maxSegmentMs) {
            reset()
            return VadEvent.SpeechEnd("max", speechMs)
        }
        if (now - lastLoud >= config.silenceMs) {
            reset()
            return if (speechMs >= config.minSpeechMs) VadEvent.SpeechEnd("silence", speechMs) else VadEvent.Discard(speechMs)
        }
        return null
    }
}
