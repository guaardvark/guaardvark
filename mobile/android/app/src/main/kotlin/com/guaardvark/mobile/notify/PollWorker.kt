package com.guaardvark.mobile.notify

import com.guaardvark.mobile.data.isDemo
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import java.util.concurrent.TimeUnit

private val Context.watchStore: DataStore<Preferences> by preferencesDataStore(name = "gx_notify")

/** What the background poll remembers per machine ([MachineWatch]), in DataStore. */
class WatchStore(private val context: Context) {
    private fun key(machineId: String) = stringPreferencesKey("watch_$machineId")

    suspend fun get(machineId: String): MachineWatch =
        context.watchStore.data.map { p -> p[key(machineId)] }.first()
            ?.let { runCatching { GxJson.decodeFromString(MachineWatch.serializer(), it) }.getOrNull() } ?: MachineWatch()

    suspend fun put(machineId: String, w: MachineWatch) {
        context.watchStore.edit { it[key(machineId)] = GxJson.encodeToString(MachineWatch.serializer(), w) }
    }

    /** A successful contact from the app resumes a machine whose polling stopped. */
    suspend fun resume(machineId: String) {
        val w = get(machineId)
        if (w.paused || w.unreachableSince != null) put(machineId, w.copy(paused = false, unreachableSince = null))
    }

    suspend fun forget(machineId: String) {
        context.watchStore.edit { it.remove(key(machineId)) }
    }
}

/** True when the phone is on Wi-Fi or Ethernet: the only networks a home machine can be on. */
fun onHomeNetwork(context: Context): Boolean {
    val cm = context.getSystemService(ConnectivityManager::class.java) ?: return false
    val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
    return caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)
}

@EntryPoint
@InstallIn(SingletonComponent::class)
interface NotifyEntryPoint {
    fun machineStore(): MachineStore
    fun connections(): Connections
}

/**
 * The background poll: jobs, waiting approvals and the agent's last result for
 * every saved machine, then [plan] decides what to notify. It holds no wake lock
 * of its own; WorkManager runs it only with a network connection.
 */
class PollWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val ep = EntryPointAccessors.fromApplication(applicationContext, NotifyEntryPoint::class.java)
        val store = ep.machineStore()
        val settings = store.settings.first()
        val watch = WatchStore(applicationContext)
        val home = onHomeNetwork(applicationContext)
        for (machine in store.machines.first()) {
            // The demo has nothing to watch, and keeps no record that it was there.
            if (machine.isDemo) continue
            val prev = watch.get(machine.id)
            if (prev.paused) continue
            val obs = if (home) observe(ep.connections().client(machine)) else Observation(System.currentTimeMillis(), false, false)
            val (next, requests) = plan(prev, obs)
            watch.put(machine.id, next)
            requests.forEach { Notifier.post(applicationContext, machine, it, settings) }
        }
        return Result.success()
    }

    companion object {
        private const val NAME = "gx_poll"

        /** (Re)schedules the poll at [minutes] (at least 15, Android's minimum). */
        fun schedule(context: Context, minutes: Int) {
            val request = PeriodicWorkRequestBuilder<PollWorker>(minutes.coerceAtLeast(15).toLong(), TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).setRequiresBatteryNotLow(true).build())
                .build()
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(NAME, ExistingPeriodicWorkPolicy.UPDATE, request)
        }
    }
}

/** One machine's state for the planner. A list that cannot be read stays null (a refusal is not news). */
suspend fun observe(client: GxClient, now: Long = System.currentTimeMillis()): Observation {
    val jobs = try {
        client.on(client.ops, "/api/jobs/") { jobs(limit = 100) }.jobs
    } catch (e: GxError) {
        if (e is GxError.Unreachable || e is GxError.HomeNetworkOnly || e is GxError.Untrusted) return Observation(now, true, false)
        null
    }
    suspend fun count(block: suspend () -> Int): Int? = try { block() } catch (_: GxError) { null }
    val counts = listOfNotNull(
        count { client.on(client.approvals, "/api/connections/publishes") { publishes("awaiting_approval") }.publishes.size },
        count { client.on(client.approvals, "/api/social-outreach/queue") { outreachQueue() }.size },
        count { client.on(client.approvals, "/api/settings/inbound_guard/scans") { scans() }.data?.scans.orEmpty().count { it.actionable } },
    )
    val agent = try { client.on(client.ops, "/api/agent-control/status") { agentStatus() }.status?.lastResult } catch (_: GxError) { null }
    return Observation(now, true, true, jobs, counts.takeIf { it.isNotEmpty() }?.sum(), agent)
}
