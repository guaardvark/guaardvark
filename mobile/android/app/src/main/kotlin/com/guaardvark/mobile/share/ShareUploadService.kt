package com.guaardvark.mobile.share

import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.widget.Toast
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.describe
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.uploadFile
import com.guaardvark.mobile.notify.Notifier
import com.guaardvark.mobile.notify.NotifyEntryPoint
import dagger.hilt.android.EntryPointAccessors
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Uploads what was shared into the machine's documents (POST /api/files/upload,
 * the root folder or a project) while showing progress in a notification, so a
 * large file keeps going after the share screen closes. Type dataSync: a
 * transfer of the person's files to their machine. Files are streamed from their
 * content URIs, which this service reads through the grant it was started with.
 * Notifications name the machine and the file, never its content.
 */
class ShareUploadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var running = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val machineId = intent?.getStringExtra(EXTRA_MACHINE) ?: return START_NOT_STICKY.also { stopSelfIfIdle() }
        val projectId = intent.getIntExtra(EXTRA_PROJECT, -1).takeIf { it > 0 }
        val textFile = intent.getStringExtra(EXTRA_TEXT_FILE)?.let(::File)
        val uris = intent.grantedUris()
        ServiceCompat.startForeground(
            this, ONGOING_ID, ongoing(getString(R.string.share_uploading_start), null),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0,
        )
        running++
        scope.launch {
            try {
                upload(machineId, projectId, uris, textFile)
            } finally {
                running--
                stopSelfIfIdle()
            }
        }
        return START_NOT_STICKY
    }

    private suspend fun upload(machineId: String, projectId: Int?, uris: List<Uri>, textFile: File?) {
        val ep = EntryPointAccessors.fromApplication(applicationContext, NotifyEntryPoint::class.java)
        val machine = ep.machineStore().machines.first().firstOrNull { it.id == machineId } ?: return withContext(Dispatchers.Main) { toast(getString(R.string.share_computer_gone)) }
        val client = ep.connections().client(machine)
        val files: List<Pair<LocalFile, () -> java.io.InputStream>> =
            uris.map { u -> describe(this, u).let { f -> f to { contentResolver.openInputStream(f.uri) ?: throw java.io.FileNotFoundException(f.name) } } } +
                listOfNotNull(textFile?.takeIf { it.isFile }?.let { f -> LocalFile(Uri.fromFile(f), f.name, f.length(), "text/plain") to { f.inputStream() } })
        val target = if (projectId != null) UploadTarget(projectId = projectId) else UploadTarget(folderPath = "/")
        var ok = 0
        var failure: GxError? = null
        var lastPost = 0L
        files.forEachIndexed { i, (f, open) ->
            try {
                client.uploadFile(f.name, f.mime, f.size, target, { done, total ->
                    val now = System.currentTimeMillis()
                    if (now - lastPost > 500 || done == total) {
                        lastPost = now
                        val pct = total?.takeIf { it > 0 }?.let { (done * 100 / it).toInt() }
                        notifyOngoing(getString(R.string.share_uploading, i + 1, files.size), pct)
                    }
                }, open = open)
                ok++
                if (textFile != null && i == uris.size) textFile.delete()
            } catch (e: GxError) {
                failure = e
            } catch (e: Exception) {
                failure = GxError.from(e)
            }
        }
        val route = if (projectId != null) "project/$projectId" else "documents"
        val title = if (failure == null) resources.getQuantityString(R.plurals.share_uploaded, ok, ok, machine.name)
        else resources.getQuantityString(R.plurals.share_upload_failed, files.size, ok, files.size, machine.name)
        val text = failure?.let { reason(it) }
        // Shared text has no copy anywhere else, so a failed one can be sent again from the notification.
        val again = textFile?.takeIf { it.isFile }?.let { f -> runCatching { f.readText() }.getOrNull() }?.takeIf { it.length <= RESEND_MAX_CHARS }
        if (Notifier.canPost(this)) {
            val n = Notifier.builder(this, Notifier.CHANNEL_TRANSFERS)
                .setContentTitle(title).setContentText(text).setAutoCancel(true)
                .setContentIntent(
                    if (again == null) Notifier.openIntent(this, route, machineId)
                    else PendingIntent.getActivity(this, again.hashCode(), sendAgainIntent(this, again), PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE),
                ).build()
            @Suppress("MissingPermission")
            NotificationManagerCompat.from(this).notify(DONE_ID + machineId.hashCode(), n)
        }
        if (failure != null || !Notifier.canPost(this)) withContext(Dispatchers.Main) { toast(listOfNotNull(title, text).joinToString("\n")) }
    }

    private fun toast(text: String) = Toast.makeText(applicationContext, text, Toast.LENGTH_LONG).show()

    /** The backend's own words for a refusal or an error; nothing about the file's content. */
    private fun reason(e: GxError): String = when (e) {
        is GxError.Refused -> e.serverMessage
        is GxError.Server -> e.serverMessage ?: getString(R.string.error_server, e.status)
        is GxError.HomeNetworkOnly -> getString(R.string.error_home_network_only)
        is GxError.Unreachable -> getString(R.string.error_unreachable)
        is GxError.Untrusted -> getString(R.string.error_untrusted)
        is GxError.NotFound -> getString(R.string.error_not_found, e.path)
        is GxError.Malformed -> getString(R.string.error_malformed)
    }

    private fun notifyOngoing(text: String, pct: Int?) {
        if (!Notifier.canPost(this)) return
        @Suppress("MissingPermission")
        NotificationManagerCompat.from(this).notify(ONGOING_ID, ongoing(text, pct))
    }

    private fun ongoing(text: String, pct: Int?) = Notifier.builder(this, Notifier.CHANNEL_TRANSFERS)
        .setContentTitle(text)
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setProgress(100, pct ?: 0, pct == null)
        .build()

    private fun stopSelfIfIdle() {
        if (running > 0) return
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        scope.cancel()
        running = 0
        stopSelfIfIdle()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val ONGOING_ID = 4712
        private const val DONE_ID = 5000
        private const val EXTRA_MACHINE = "machine_id"
        private const val EXTRA_PROJECT = "project_id"
        private const val EXTRA_TEXT_FILE = "text_file"
        /** Well under the size Android allows an Intent. */
        private const val RESEND_MAX_CHARS = 100_000

        /** The share screen again, holding [text]. */
        internal fun sendAgainIntent(context: Context, text: String): Intent =
            Intent(context, ShareActivity::class.java).setAction(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT, text).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

        /**
         * Starts uploading [uris] (and the shared text, written to [textFile] in the
         * app's cache) to [machineId]; read access to the URIs passes to the service.
         */
        fun start(context: Context, machineId: String, projectId: Int?, uris: List<Uri>, textFile: File?) {
            val i = Intent(context, ShareUploadService::class.java)
                .putExtra(EXTRA_MACHINE, machineId)
                .putExtra(EXTRA_PROJECT, projectId ?: -1)
                .apply { textFile?.let { putExtra(EXTRA_TEXT_FILE, it.absolutePath) } }
                .grantingRead(uris, context)
            ContextCompat.startForegroundService(context, i)
        }
    }
}
