package com.guaardvark.mobile.voice

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import androidx.media3.common.MediaItem
import androidx.media3.common.Player
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxJson
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.isActive
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import javax.inject.Inject
import javax.inject.Singleton
import kotlin.coroutines.resume

private val Context.voiceStore: DataStore<Preferences> by preferencesDataStore(name = "gx_voice")

/** The phone's voice settings ([VoiceSettings]); no secret is in them. */
@Singleton
class VoiceSettingsStore @Inject constructor(@ApplicationContext private val context: Context) {
    private val key = stringPreferencesKey("settings")

    val settings: Flow<VoiceSettings> = context.voiceStore.data.map { p ->
        (p[key]?.let { runCatching { GxJson.decodeFromString(VoiceSettings.serializer(), it) }.getOrNull() } ?: VoiceSettings()).normalized()
    }

    suspend fun update(transform: (VoiceSettings) -> VoiceSettings) {
        context.voiceStore.edit { p ->
            val cur = p[key]?.let { runCatching { GxJson.decodeFromString(VoiceSettings.serializer(), it) }.getOrNull() } ?: VoiceSettings()
            p[key] = GxJson.encodeToString(VoiceSettings.serializer(), transform(cur).normalized())
        }
    }
}

/** Why the microphone could not be opened, in voiceSessionEngine.js's terms. */
class MicUnavailable(val reason: Reason) : Exception(reason.name) {
    enum class Reason { DENIED, NO_DEVICE, BUSY }
}

/**
 * The microphone as 20 ms frames of 16 kHz mono PCM ([Wav]). AudioRecord works on every
 * supported Android version and needs no encoder; the platform's echo canceller, noise
 * suppressor and gain control are switched on where the phone has them, as the web UI asks
 * getUserMedia for echoCancellation, noiseSuppression and autoGainControl.
 */
object Microphone {
    const val FRAME_SAMPLES = Wav.SAMPLE_RATE / 50

    @SuppressLint("MissingPermission") // Callers open the mic only after RECORD_AUDIO is granted.
    fun frames(): Flow<ShortArray> = callbackFlow {
        val min = AudioRecord.getMinBufferSize(Wav.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        if (min <= 0) throw MicUnavailable(MicUnavailable.Reason.NO_DEVICE)
        val record = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, Wav.SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(min, FRAME_SAMPLES * 2 * 10))
        } catch (e: SecurityException) {
            throw MicUnavailable(MicUnavailable.Reason.DENIED)
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            throw MicUnavailable(MicUnavailable.Reason.BUSY)
        }
        val session = record.audioSessionId
        val effects = listOfNotNull(
            if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(session) else null,
            if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(session) else null,
            if (AutomaticGainControl.isAvailable()) AutomaticGainControl.create(session) else null,
        ).onEach { runCatching { it.enabled = true } }
        record.startRecording()
        if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
            effects.forEach { it.release() }
            record.release()
            throw MicUnavailable(MicUnavailable.Reason.BUSY)
        }
        val reader = Thread {
            while (isActive) {
                val frame = ShortArray(FRAME_SAMPLES)
                var filled = 0
                while (filled < FRAME_SAMPLES) {
                    val n = record.read(frame, filled, FRAME_SAMPLES - filled)
                    if (n < 0) {
                        close(MicUnavailable(MicUnavailable.Reason.BUSY))
                        return@Thread
                    }
                    filled += n
                }
                if (trySend(frame).isClosed) return@Thread
            }
        }.apply { name = "gx-mic"; start() }
        awaitClose {
            runCatching { record.stop() }
            reader.join(500)
            effects.forEach { it.release() }
            record.release()
        }
    }.flowOn(Dispatchers.IO)
}

/**
 * Plays a spoken reply's audio URL through the machine's own client (its key, cookie and
 * home-network checks), as VoiceContext's playAudio plays `${BACKEND_URL}${audio_url}`.
 */
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class ReplyPlayer(private val context: Context) {
    private var player: ExoPlayer? = null

    /** Plays [url] to the end; false when it could not be played. Cancel the caller to stop it. */
    suspend fun play(client: GxClient, url: String): Boolean = withContext(Dispatchers.Main) {
        stop()
        val p = ExoPlayer.Builder(context)
            .setMediaSourceFactory(DefaultMediaSourceFactory(OkHttpDataSource.Factory(client.http)))
            .build()
        player = p
        try {
            suspendCancellableCoroutine { cont ->
                p.addListener(object : Player.Listener {
                    override fun onPlaybackStateChanged(state: Int) {
                        if (state == Player.STATE_ENDED && cont.isActive) cont.resume(true)
                    }

                    override fun onPlayerError(error: androidx.media3.common.PlaybackException) {
                        if (cont.isActive) cont.resume(false)
                    }
                })
                p.setMediaItem(MediaItem.fromUri(client.resolve(url)))
                p.prepare()
                p.play()
                cont.invokeOnCancellation { /* released below */ }
            }
        } finally {
            if (player === p) player = null
            p.release()
        }
    }

    private fun stop() {
        player?.let { it.stop(); it.release() }
        player = null
    }
}
