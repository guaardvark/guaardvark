package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import retrofit2.Response
import retrofit2.http.Body
import okhttp3.MultipartBody
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.Part

/** The voice routes the native Voice tool uses (pages/VoiceChatPage.jsx, api/voiceService.js). */
interface VoiceApi {
    /** backend/api/voice_api.py:voice_status */
    @GET("api/voice/status")
    suspend fun status(): Response<VoiceStatusDto>

    /** backend/api/voice_api.py:get_available_voices; the engine that will speak and its voices. */
    @GET("api/voice/voices")
    suspend fun voices(): Response<VoicesDto>

    /** backend/api/voice_api.py:get_speech_model_route */
    @GET("api/voice/speech-model")
    suspend fun speechModel(): Response<Envelope<SpeechModelDto>>

    /** backend/api/voice_api.py:set_speech_model_route; only an installed model is accepted. */
    @POST("api/voice/speech-model")
    suspend fun setSpeechModel(@Body body: SpeechModelBody): Response<Envelope<SpeechModelDto>>

    /**
     * backend/api/voice_api.py:text_to_speech without `stream`: JSON with an audio_url
     * (/api/voice/audio/<file> from Kokoro, /api/voice/stream-tts/<id> from Piper), or 503
     * {"error", "code": "no_voice_installed"}.
     */
    @POST("api/voice/text-to-speech")
    suspend fun textToSpeech(@Body body: TtsBody): Response<TtsDto>

    /**
     * backend/api/voice_api.py:speech_to_text: one recording in the `audio` part. 200 {text,
     * transcribed_text, duration, processing_time, model_used, engine}; 400 "No speech detected
     * in audio"; 409 SPEECH_MODEL_MISSING; 429 rate limited; 503 overloaded; 500 failed.
     */
    @Multipart
    @POST("api/voice/speech-to-text")
    suspend fun speechToText(@Part audio: MultipartBody.Part): Response<SttDto>
}

@Serializable
data class SttDto(
    val text: String? = null,
    @SerialName("transcribed_text") val transcribedText: String? = null,
    val duration: Double? = null,
    @SerialName("processing_time") val processingTime: Double? = null,
    @SerialName("model_used") val modelUsed: String? = null,
    val engine: String? = null,
)

@Serializable
data class VoiceStatusDto(
    val status: String? = null,
    @SerialName("speech_recognition") val speechRecognition: Boolean = false,
    @SerialName("text_to_speech") val textToSpeech: Boolean = false,
    @SerialName("speech_model_id") val speechModelId: String? = null,
    @SerialName("speech_model_installed") val speechModelInstalled: Boolean = false,
    @SerialName("ffmpeg_available") val ffmpegAvailable: Boolean = false,
    @SerialName("available_voices") val availableVoices: List<String> = emptyList(),
    val engine: String? = null,
    val error: String? = null,
)

@Serializable
data class VoiceDto(
    val id: String,
    val name: String? = null,
    val description: String? = null,
    val available: Boolean = false,
    val engine: String? = null,
)

@Serializable
data class VoicesDto(
    val voices: List<VoiceDto> = emptyList(),
    @SerialName("default_voice") val defaultVoice: String? = null,
    val engine: String? = null,
    @SerialName("models_installed") val modelsInstalled: Boolean = false,
)

@Serializable
data class SpeechModelChoice(val id: String, val name: String? = null, val description: String? = null)

@Serializable
data class SpeechModelDto(
    val model: String? = null,
    @SerialName("model_name") val modelName: String? = null,
    @SerialName("in_use") val inUse: String? = null,
    @SerialName("default_model") val defaultModel: String? = null,
    val installed: List<SpeechModelChoice> = emptyList(),
)

@Serializable
data class SpeechModelBody(val model: String)

@Serializable
data class TtsBody(val text: String, val voice: String? = null)

@Serializable
data class TtsDto(
    @SerialName("audio_url") val audioUrl: String? = null,
    val text: String? = null,
    val voice: String? = null,
    val engine: String? = null,
)
