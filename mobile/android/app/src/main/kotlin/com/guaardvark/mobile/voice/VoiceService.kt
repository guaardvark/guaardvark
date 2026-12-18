package com.guaardvark.mobile.voice

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.guaardvark.mobile.R
import com.guaardvark.mobile.notify.Notifier
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent

@EntryPoint
@InstallIn(SingletonComponent::class)
interface VoiceEntryPoint {
    fun voiceController(): VoiceController
}

/**
 * Keeps a hands-free session listening with the screen off, when the person turned on "Keep
 * listening with the screen off". Type microphone: Android 11+ gives a backgrounded app no
 * microphone without it, and Android 14+ requires the type to match the work. It is started
 * only from a tap in the app (a microphone service cannot start from the background), shows an
 * ongoing notification with Stop, and holds no wake lock of its own: the recording thread keeps
 * the CPU busy while the mic is open. The notification names no machine and carries no text.
 */
class VoiceService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            EntryPointAccessors.fromApplication(applicationContext, VoiceEntryPoint::class.java).voiceController().stop()
            stopSelfNow()
            return START_NOT_STICKY
        }
        ensureChannel(this)
        val stop = PendingIntent.getService(
            this, 1, Intent(this, VoiceService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = Notifier.builder(this, CHANNEL)
            .setContentTitle(getString(R.string.voice_listening_title))
            .setContentText(getString(R.string.voice_listening_text))
            .setOngoing(true)
            .setContentIntent(Notifier.openIntent(this, "voice", requestCode = ONGOING_ID))
            .addAction(0, getString(R.string.voice_stop), stop)
            .build()
        try {
            ServiceCompat.startForeground(
                this, ONGOING_ID, n,
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0,
            )
        } catch (e: Exception) {
            // Refused (started while not in the foreground, or the permission is gone): the
            // session still runs while the app is on screen.
            stopSelf()
        }
        return START_NOT_STICKY
    }

    private fun stopSelfNow() {
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    companion object {
        const val CHANNEL = "voice"
        private const val ACTION_STOP = "stop"
        private const val ONGOING_ID = 0x766f

        fun ensureChannel(context: Context) {
            context.getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL, context.getString(R.string.channel_voice), NotificationManager.IMPORTANCE_LOW),
            )
        }

        fun start(context: Context) {
            runCatching { ContextCompat.startForegroundService(context, Intent(context, VoiceService::class.java)) }
        }

        fun stop(context: Context) {
            runCatching { context.stopService(Intent(context, VoiceService::class.java)) }
        }
    }
}
