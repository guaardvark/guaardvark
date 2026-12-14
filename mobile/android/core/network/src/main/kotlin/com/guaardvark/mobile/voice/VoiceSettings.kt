package com.guaardvark.mobile.voice

import kotlinx.serialization.Serializable

/** frontend/src/config/voiceDefaults.js ACTIVATION_MODES: what a tap on a mic does. Holding always talks. */
enum class ActivationMode(val id: String) {
    PUSH("push"), TOGGLE("toggle"), HANDSFREE("handsfree");

    companion object {
        fun of(id: String?) = entries.firstOrNull { it.id == id } ?: HANDSFREE
    }
}

/** A slider's range and step (voiceDefaults.js VOICE_LIMITS). */
data class Limit(val min: Long, val max: Long, val step: Long)

/**
 * The voice settings the web UI exposes (Voice page, Settings → Voice), with its defaults
 * (voiceDefaults.js VOICE_DEFAULTS) and limits. The web UI keeps them per browser in
 * localStorage; the app keeps them per phone. The reply voice and the speech model are the
 * machine's (/api/voice/voices, /api/voice/speech-model), not stored here, except the chosen
 * reply voice id, which the web UI also keeps on the client.
 */
@Serializable
data class VoiceSettings(
    val activation: String = ActivationMode.HANDSFREE.id,
    val ttsEnabled: Boolean = true,
    /** null: the engine's default voice (/api/voice/voices default_voice). */
    val voice: String? = null,
    val silenceThreshold: Double = 0.03,
    val silenceTimeout: Long = 1500,
    val maxSegmentDuration: Long = 30_000,
    val minSpeechDuration: Long = 300,
    val bargeIn: Boolean = false,
    /** Keep listening with the screen off (a microphone foreground service). Off by default. */
    val keepListening: Boolean = false,
) {
    val mode: ActivationMode get() = ActivationMode.of(activation)

    /** voiceDefaults.js normalizeVoiceSettings: every number clamped to its limits. */
    fun normalized() = copy(
        activation = mode.id,
        silenceThreshold = silenceThreshold.coerceIn(THRESHOLD_MIN, THRESHOLD_MAX).takeIf { it.isFinite() } ?: 0.03,
        silenceTimeout = SILENCE.clamp(silenceTimeout),
        maxSegmentDuration = MAX_SEGMENT.clamp(maxSegmentDuration),
        minSpeechDuration = MIN_SPEECH.clamp(minSpeechDuration),
    )

    /** voiceDefaults.js vadConfigFrom. */
    fun vad(): VadConfig = normalized().let {
        VadConfig(
            threshold = it.silenceThreshold,
            silenceMs = it.silenceTimeout,
            minSpeechMs = it.minSpeechDuration,
            maxSegmentMs = it.maxSegmentDuration,
        )
    }

    companion object {
        const val THRESHOLD_MIN = 0.01
        const val THRESHOLD_MAX = 0.2
        const val THRESHOLD_STEP = 0.01
        val SILENCE = Limit(1000, 5000, 500)
        val MAX_SEGMENT = Limit(10_000, 60_000, 5000)
        val MIN_SPEECH = Limit(100, 2000, 100)
        /** While a reply is spoken, talking over it must be this much louder (voiceSessionEngine.js BARGE_IN_MULTIPLIER). */
        const val BARGE_IN_MULTIPLIER = 2.5
        /** voiceSessionEngine.js MIN_PUSH_MS: a shorter hold is a tap, not speech. */
        const val MIN_PUSH_MS = 250L
        /** voiceSessionEngine.js NO_SPEECH_TIMEOUT_MS: tap-to-talk gives up after this much silence. */
        const val NO_SPEECH_TIMEOUT_MS = 8000L
        /** voiceSessionEngine.js PLAYBACK_TAIL_MS: speakers ring on after a reply ends. */
        const val PLAYBACK_TAIL_MS = 300L
    }
}

private fun Limit.clamp(v: Long) = v.coerceIn(min, max)
