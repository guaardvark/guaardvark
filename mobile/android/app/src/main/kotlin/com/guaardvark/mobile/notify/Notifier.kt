package com.guaardvark.mobile.notify

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.JobDto
import java.time.LocalTime

/**
 * The app's notification channels and how a [NotificationRequest] becomes a
 * notification. Notifications carry no secrets: the machine's name, a job's label
 * and kind, a count. A job's label can hold a prompt or a file name, so a job's
 * notification is private and its public version (what a locked phone shows when
 * the phone hides sensitive content) carries only the job's kind. The agent's reason
 * stays out. A tap opens the item.
 *
 * Finished jobs of one machine form one group under a summary that counts them; the
 * newest [MAX_JOB_CHILDREN] stay listed and the summary alone makes a sound, once for
 * a group of completions and again for each failure.
 */
object Notifier {
    const val CHANNEL_JOBS = "jobs"
    const val CHANNEL_APPROVALS = "approvals"
    const val CHANNEL_AGENT = "agent"
    const val CHANNEL_STATUS = "status"
    const val CHANNEL_FOLLOW = "follow"
    const val CHANNEL_TRANSFERS = "transfers"

    /** The screen a tap opens (MainActivity reads it; no secrets ever go in an Intent). */
    const val EXTRA_ROUTE = "gx_route"

    /** The saved machine's local id from MachineStore (never a key or address). */
    const val EXTRA_MACHINE_ID = "gx_machine_id"

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannels(
            listOf(
                NotificationChannel(CHANNEL_JOBS, context.getString(R.string.channel_jobs), NotificationManager.IMPORTANCE_DEFAULT),
                NotificationChannel(CHANNEL_APPROVALS, context.getString(R.string.channel_approvals), NotificationManager.IMPORTANCE_HIGH),
                NotificationChannel(CHANNEL_AGENT, context.getString(R.string.channel_agent), NotificationManager.IMPORTANCE_HIGH),
                NotificationChannel(CHANNEL_STATUS, context.getString(R.string.channel_status), NotificationManager.IMPORTANCE_LOW),
                NotificationChannel(CHANNEL_FOLLOW, context.getString(R.string.channel_follow), NotificationManager.IMPORTANCE_LOW),
                NotificationChannel(CHANNEL_TRANSFERS, context.getString(R.string.channel_transfers), NotificationManager.IMPORTANCE_LOW),
            ),
        )
    }

    fun canPost(context: Context): Boolean =
        (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED) &&
            NotificationManagerCompat.from(context).areNotificationsEnabled()

    /** Distinct PendingIntent request code per machine and route so two machines do not overwrite each other. */
    fun openRequestCode(route: String, machineId: String?): Int =
        31 * (machineId?.hashCode() ?: 0) + route.hashCode()

    fun openIntent(
        context: Context,
        route: String,
        machineId: String? = null,
        requestCode: Int = openRequestCode(route, machineId),
    ): PendingIntent =
        PendingIntent.getActivity(
            context,
            requestCode,
            Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(EXTRA_ROUTE, route)
                .apply { if (machineId != null) putExtra(EXTRA_MACHINE_ID, machineId) },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    /**
     * Posts [request] for [machine] when its channel is on in [settings], within the job
     * alert level and quiet hours set there. [followed] marks the end of a job the person
     * chose to follow, which is told under every level but "none".
     */
    fun post(context: Context, machine: SavedMachine, request: NotificationRequest, settings: AppSettings, followed: Boolean = false) {
        if (!canPost(context)) return
        val quiet = settings.quietHours && inQuietHours(minuteOfDay(), settings.quietStart, settings.quietEnd)
        // Stopped checking is said once and never again, so quiet hours only silence it.
        if (quiet && settings.quietMode == QuietMode.SUPPRESS && request !is NotificationRequest.StoppedChecking) return
        val (channel, title, text, route) = when (request) {
            is NotificationRequest.JobDone -> return postJob(context, machine, request.job, false, settings, quiet, followed)
            is NotificationRequest.JobFailed -> return postJob(context, machine, request.job, true, settings, quiet, followed)
            is NotificationRequest.ApprovalsWaiting -> if (!settings.notifyApprovals) return else
                Quad(CHANNEL_APPROVALS, context.resources.getQuantityString(R.plurals.notify_approvals, request.count, request.count), machine.name, "approvals")
            is NotificationRequest.VoiceTeamWaiting -> if (!settings.notifyApprovals) return else
                Quad(CHANNEL_APPROVALS, context.getString(R.string.notify_voice_team), machine.name, "approvals")
            is NotificationRequest.AgentProblem -> if (!settings.notifyAgent) return else
                Quad(CHANNEL_AGENT, context.getString(R.string.notify_agent_problem), machine.name, "agent")
            is NotificationRequest.StoppedChecking ->
                Quad(CHANNEL_STATUS, context.getString(R.string.notify_stopped_checking, machine.name), context.getString(R.string.notify_stopped_checking_body), "machines")
        }
        val voice = request as? NotificationRequest.VoiceTeamWaiting
        val id = (machine.id + channel + if (voice != null) "voice" else "").hashCode()
        val n = builder(context, channel)
            .setContentTitle(title)
            .setContentText(text)
            .setAutoCancel(true)
            .setSilent(quiet)
            .setContentIntent(openIntent(context, route, machine.id))
            // Nothing is left to approve once the request has lapsed.
            .apply { if (voice != null) setTimeoutAfter(voice.timeLeftMs) }
            .build()
        @Suppress("MissingPermission")
        NotificationManagerCompat.from(context).notify(id, n)
    }

    /** A builder with the app's small icon and accent color, for every notification the app shows. */
    fun builder(context: Context, channel: String): NotificationCompat.Builder =
        NotificationCompat.Builder(context, channel)
            .setSmallIcon(R.drawable.ic_notification)
            .setColor(ContextCompat.getColor(context, R.color.gx_brand))

    private fun postJob(context: Context, machine: SavedMachine, job: JobDto, failed: Boolean, settings: AppSettings, quiet: Boolean, followed: Boolean) {
        if (!settings.notifyJobs || !shouldNotifyJob(job, failed, settings.jobAlerts, followed)) return
        val kind = kindName(context, job.kind)
        val label = job.title.let { if (it.length > MAX_LABEL) it.take(MAX_LABEL - 1).trimEnd() + "…" else it }.ifBlank { kind }
        val titleRes = if (failed) R.string.notify_job_failed else R.string.notify_job_done
        val cause = if (failed) failureCause(job.errorMessage)?.let { causeText(context, it) } else null
        val group = "jobs:${machine.id}"
        val id = (machine.id + CHANNEL_JOBS + job.id).hashCode()
        val summaryId = (machine.id + CHANNEL_JOBS + "summary").hashCode()
        val nm = context.getSystemService(NotificationManager::class.java)
        // The shade's other notifications of this group, newest first. Read before posting: a
        // notification just posted may not be listed yet.
        val active = nm.activeNotifications
        // The same end told twice (the followed job's service and the poll both saw it) counts once.
        val repeat = active.any { it.id == id }
        val others = active
            .filter { it.id != id && it.notification.group == group && it.notification.flags and Notification.FLAG_GROUP_SUMMARY == 0 }
            .sortedByDescending { it.postTime }
        // The counts run from the first notification of a group the person has not cleared.
        val counts = GroupCounts(context, machine.id)
        if (others.isEmpty() && !repeat) counts.reset()
        val title = context.getString(titleRes, label)
        val public = builder(context, CHANNEL_JOBS)
            .setContentTitle(context.getString(titleRes, kind))
            .setContentText(machine.name)
            .build()
        val child = builder(context, CHANNEL_JOBS)
            .setContentTitle(title)
            .setContentText(listOfNotNull(cause, kind.takeUnless { it == context.getString(R.string.notify_kind_job) }, machine.name).joinToString(" · "))
            .setAutoCancel(true)
            .setGroup(group)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_SUMMARY)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(public)
            .setContentIntent(openIntent(context, "jobs", machine.id))
            .build()
        @Suppress("MissingPermission")
        NotificationManagerCompat.from(context).notify(id, child)
        if (!repeat) counts.add(failed)
        // Only the newest few stay in the shade; the summary keeps the count of the rest.
        others.drop(MAX_JOB_CHILDREN - 1).forEach { nm.cancel(it.id) }
        val lines = listOf<CharSequence>(title) + others.take(MAX_JOB_CHILDREN - 1).mapNotNull { it.notification.extras.getCharSequence(Notification.EXTRA_TITLE) }
        val tally = listOfNotNull(
            counts.done.takeIf { it > 0 }?.let { context.getString(R.string.notify_job_done, it.toString()) },
            counts.failed.takeIf { it > 0 }?.let { context.getString(R.string.notify_job_failed, it.toString()) },
        ).joinToString(" · ")
        val summary = builder(context, CHANNEL_JOBS)
            .setContentTitle(machine.name)
            .setContentText(tally)
            .setStyle(NotificationCompat.InboxStyle().also { st -> lines.forEach { st.addLine(it) } }.setSummaryText(tally))
            .setGroup(group)
            .setGroupSummary(true)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_SUMMARY)
            // A completion added to a group already in the shade makes no new sound; a failure does.
            .setOnlyAlertOnce(!failed)
            .setSilent(quiet)
            .setAutoCancel(true)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setPublicVersion(builder(context, CHANNEL_JOBS).setContentTitle(machine.name).setContentText(tally).build())
            .setContentIntent(openIntent(context, "jobs", machine.id))
            .build()
        @Suppress("MissingPermission")
        NotificationManagerCompat.from(context).notify(summaryId, summary)
    }

    /** A [FailureCause] as one sentence a person reads. */
    fun causeText(context: Context, cause: FailureCause): String = when (cause) {
        FailureCause.ComfyUiNotRunning -> context.getString(R.string.failure_comfyui_not_running)
        FailureCause.RenderRequestRefused -> context.getString(R.string.failure_render_refused)
        FailureCause.OutOfGpuMemory -> context.getString(R.string.failure_gpu_memory)
        is FailureCause.Sentence -> cause.text
    }

    private fun minuteOfDay(): Int = LocalTime.now().let { it.hour * 60 + it.minute }

    /** How many jobs finished and failed since the group was last cleared, per machine. */
    private class GroupCounts(context: Context, private val machineId: String) {
        private val prefs = context.getSharedPreferences("gx_notify_groups", Context.MODE_PRIVATE)
        val done: Int get() = prefs.getInt("$machineId.done", 0)
        val failed: Int get() = prefs.getInt("$machineId.failed", 0)
        fun reset() = prefs.edit { remove("$machineId.done"); remove("$machineId.failed") }
        fun add(failedJob: Boolean) {
            val key = if (failedJob) "$machineId.failed" else "$machineId.done"
            prefs.edit { putInt(key, prefs.getInt(key, 0) + 1) }
        }
    }

    /** How many of one machine's finished jobs stay listed in the shade under its summary. */
    const val MAX_JOB_CHILDREN = 5
    private const val MAX_LABEL = 80

    /** What kind of job this was, in a word that says nothing about its content. */
    fun kindName(context: Context, kind: String): String = context.getString(
        when (kind) {
            "video_gen", "video_render" -> R.string.notify_kind_video
            "music_video" -> R.string.notify_kind_music_video
            "training" -> R.string.notify_kind_training
            "outreach" -> R.string.notify_kind_outreach
            else -> R.string.notify_kind_job
        },
    )

    private data class Quad(val channel: String, val title: String, val text: String, val route: String)
}
