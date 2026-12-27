package com.guaardvark.mobile.notify

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.guaardvark.mobile.R
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.SocketState
import dagger.hilt.android.EntryPointAccessors
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * The opt-in "follow this job" service: keeps the live connection open while one
 * long job runs, shows its progress in an ongoing notification, and posts the
 * result. Type dataSync (Android 14+: transferring data with a remote device, which
 * this socket session is); Android 15 limits dataSync to six hours a day, after
 * which [onTimeout] stops it and the background poll takes over. It holds no wake lock.
 */
class LongJobService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var follow: Job? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stop()
            return START_NOT_STICKY
        }
        val machineId = intent?.getStringExtra(EXTRA_MACHINE) ?: return START_NOT_STICKY.also { stopSelf() }
        val jobId = intent.getStringExtra(EXTRA_JOB) ?: return START_NOT_STICKY.also { stopSelf() }
        val label = intent.getStringExtra(EXTRA_NAME) ?: Notifier.kindName(this, intent.getStringExtra(EXTRA_KIND).orEmpty())
        ServiceCompat.startForeground(
            this, ONGOING_ID, ongoing(label, null, machineId),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC else 0,
        )
        follow?.cancel()
        lastProgress = null
        follow = scope.launch { followJob(machineId, jobId, label) }
        return START_NOT_STICKY
    }

    private suspend fun followJob(machineId: String, jobId: String, label: String) {
        val ep = EntryPointAccessors.fromApplication(applicationContext, NotifyEntryPoint::class.java)
        val store = ep.machineStore()
        val machine = store.machines.first().firstOrNull { it.id == machineId } ?: return stop()
        val client = ep.connections().client(machine)
        val socket = ep.connections().socket(machine)
        socket.connect()
        socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
        // The socket brings each change; a slow REST read covers a machine that refuses the socket.
        val poll = scope.launch {
            while (true) {
                runCatching { client.on(client.ops, "/api/jobs/$jobId") { job(jobId) } }.getOrNull()?.let { if (update(machine, it, label)) return@launch }
                delay(30_000)
            }
        }
        socket.on("job:event").map { (it as? JSONObject)?.toString()?.let(::parseJobEvent) }
            .first { j -> j != null && j.id == jobId && update(machine, j, label) }
        poll.cancel()
    }

    /** The last progress the machine sent for the followed job; an update without one keeps it. */
    private var lastProgress: Double? = null

    /** Refreshes the ongoing notification; on a terminal status posts the result and returns true. */
    private suspend fun update(machine: SavedMachine, job: JobDto, label: String): Boolean {
        if (job.status in JobKinds.TERMINAL) {
            val settings = EntryPointAccessors.fromApplication(applicationContext, NotifyEntryPoint::class.java).machineStore().settings.first()
            when (job.status) {
                "completed" -> Notifier.post(this, machine, NotificationRequest.JobDone(job), settings, followed = true)
                "failed" -> Notifier.post(this, machine, NotificationRequest.JobFailed(job), settings, followed = true)
            }
            stop()
            return true
        }
        if (Notifier.canPost(this)) {
            job.progress?.let { lastProgress = it }
            @Suppress("MissingPermission")
            androidx.core.app.NotificationManagerCompat.from(this).notify(ONGOING_ID, ongoing(label, lastProgress, machine.id))
        }
        return false
    }

    private fun ongoing(label: String, progress: Double?, machineId: String) = Notifier.builder(this, Notifier.CHANNEL_FOLLOW)
        .setContentTitle(getString(R.string.notify_following, label))
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setProgress(100, progress?.toInt() ?: 0, progress == null)
        .setContentIntent(Notifier.openIntent(this, "jobs", machineId))
        .addAction(0, getString(R.string.notify_stop_following),
            android.app.PendingIntent.getService(this, 1, Intent(this, LongJobService::class.java).setAction(ACTION_STOP),
                android.app.PendingIntent.FLAG_IMMUTABLE))
        .build()

    override fun onTimeout(startId: Int, fgsType: Int) {
        stop()
    }

    private fun stop() {
        follow?.cancel()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val ONGOING_ID = 4711
        private const val EXTRA_MACHINE = "machine_id"
        private const val EXTRA_JOB = "job_id"
        private const val EXTRA_KIND = "kind"
        private const val EXTRA_NAME = "name"
        private const val ACTION_STOP = "com.guaardvark.mobile.STOP_FOLLOWING"

        /** Starts following [job] on [machine]; the extras are ids, a kind and the name the finished notification shows too, never a secret. */
        fun follow(context: Context, machine: SavedMachine, job: JobDto) {
            val i = Intent(context, LongJobService::class.java)
                .putExtra(EXTRA_MACHINE, machine.id).putExtra(EXTRA_JOB, job.id).putExtra(EXTRA_KIND, job.kind)
                .putExtra(EXTRA_NAME, job.title.takeIf { it != job.id }?.take(120))
            ContextCompat.startForegroundService(context, i)
        }
    }
}

/**
 * While the app is in the foreground, the live connection to the current machine
 * brings job results and the agent's questions as notifications; in the
 * background the poll does. Started from [com.guaardvark.mobile.GuaardvarkApp].
 */
class ForegroundWatcher(private val context: Context) : DefaultLifecycleObserver {
    private var scope: CoroutineScope? = null
    private val finishes = FinishWatch()

    override fun onStart(owner: LifecycleOwner) {
        val s = CoroutineScope(SupervisorJob() + Dispatchers.Main).also { scope = it }
        // What was known before the app left the screen is stale; the machine's list read below replaces it.
        finishes.reset()
        s.launch {
            val ep = EntryPointAccessors.fromApplication(context, NotifyEntryPoint::class.java)
            val store = ep.machineStore()
            val machine = kotlinx.coroutines.flow.combine(store.machines, store.selectedId) { l, sel -> l.firstOrNull { it.id == sel } ?: l.firstOrNull() }.first() ?: return@launch
            val client = ep.connections().client(machine)
            val socket = ep.connections().socket(machine)
            socket.connect()
            socket.emitSticky("jobs:all", "subscribe", JSONObject().put("job_id", "jobs:all"))
            // Events sent while the socket was down are lost, so each (re)connect reads the list again.
            launch {
                socket.state.map { it is SocketState.Connected }.distinctUntilChanged().filter { it }.collect {
                    finishes.beginSeed()
                    try {
                        finishes.seed(client.on(client.ops, "/api/jobs/") { jobs(limit = 100) }.jobs)
                    } catch (_: GxError) {
                        // Unread: only changes heard from here on count.
                    }
                }
            }
            launch {
                socket.on("job:event").collect { arg ->
                    val j = (arg as? JSONObject)?.toString()?.let(::parseJobEvent) ?: return@collect
                    if (finishes.onEvent(j)) {
                        val settings = store.settings.first()
                        when (j.status) {
                            "completed" -> Notifier.post(context, machine, NotificationRequest.JobDone(j), settings)
                            "failed" -> Notifier.post(context, machine, NotificationRequest.JobFailed(j), settings)
                        }
                    }
                }
            }
            launch {
                merge(socket.on("agent:learning_question"), socket.on("agent:step_preview")).collect {
                    Notifier.post(context, machine, NotificationRequest.AgentProblem(null), store.settings.first())
                }
            }
            // The app reached the machine: a paused background poll resumes.
            runCatching { ep.connections().client(machine).call("/api/version") { version() } }
                .onSuccess { WatchStore(context).resume(machine.id) }
                .onFailure { if (it !is GxError) throw it }
        }
    }

    override fun onStop(owner: LifecycleOwner) {
        scope?.cancel()
        scope = null
    }
}
