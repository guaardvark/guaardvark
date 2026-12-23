package com.guaardvark.mobile.data

import android.content.Context
import android.util.Log
import com.guaardvark.mobile.demo.Demo
import com.guaardvark.mobile.demo.DemoAssets
import com.guaardvark.mobile.demo.DemoMachine
import dagger.hilt.android.qualifiers.ApplicationContext
import com.guaardvark.mobile.BuildConfig
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PinnedTls
import com.guaardvark.mobile.net.ProbeResult
import com.guaardvark.mobile.net.RouteChooser
import com.guaardvark.mobile.net.probe
import java.util.concurrent.ConcurrentHashMap
import javax.inject.Inject
import javax.inject.Singleton

/**
 * One [GxClient] (and its socket) per saved machine and address. The key is
 * read from [SecretStore] on every request, so adding or replacing it applies
 * at once; [forget] drops the sign-in cookie with the client.
 */
@Singleton
class Connections @Inject constructor(
    @ApplicationContext context: Context,
    private val secrets: SecretStore,
    private val statusDao: MachineStatusDao,
    private val caches: MediaCaches,
) {
    /** The machine behind the demo entry: bundled sample data under assets/demo, no network. */
    val demo = DemoMachine(demoAssets(context))

    private val clients = ConcurrentHashMap<String, GxClient>()
    private val sockets = ConcurrentHashMap<String, GxSocket>()
    /** The address index that answered last, per machine. */
    private val working = ConcurrentHashMap<String, Int>()

    /** One per paired machine: which of its addresses requests go to. */
    private val choosers = ConcurrentHashMap<String, RouteChooser>()

    fun client(machine: SavedMachine, index: Int = working[machine.id] ?: 0): GxClient {
        // The demo is decided by its id alone, before anything a saved entry says about pairing or addresses.
        if (machine.isDemo) return clients.getOrPut("${machine.id}|demo") { GxClient(Demo.address, { null }, demo = demo) }
        if (machine.paired) return clients.getOrPut("${machine.id}|paired") { newPairedClient(machine) }
        val address = machine.addresses.getOrElse(index) { machine.primary }
        return clients.getOrPut("${machine.id}|$address") { newClient(machine.id, address) }
    }

    /** A client for an address not saved yet (the add-machine check), with an optional key. */
    fun transient(address: MachineAddress, key: String?, pin: String? = null): GxClient =
        GxClient(address, { key }, debugLog = debugLog(), pinned = pin?.let(::PinnedTls))

    fun socket(machine: SavedMachine): GxSocket = sockets.getOrPut(machine.id) { GxSocket(client(machine)) }

    /** Drops cached clients, cookies and the socket, after the key or the addresses changed. */
    fun forget(machineId: String) {
        clients.keys.filter { it.startsWith("$machineId|") }.forEach { clients.remove(it) }
        sockets.remove(machineId)?.disconnect()
        working.remove(machineId)
        if (machineId == Demo.MACHINE_ID) demo.reset()
        choosers.remove(machineId)
    }

    /** The phone joined or left a network: paired machines check their home address again. */
    fun networkChanged() = choosers.values.forEach { it.networkChanged() }

    /** Probes the machine's addresses in order and caches the result of the first that answers. */
    suspend fun probe(machine: SavedMachine): ProbeResult {
        var last: ProbeResult? = null
        // A paired machine's client picks the address itself.
        val indices = if (machine.paired || machine.isDemo) listOf(0) else machine.addresses.indices
        for (i in indices) {
            val r = probe(client(machine, i))
            last = r
            if (r.reachable) {
                working[machine.id] = i
                break
            }
        }
        val result = last ?: ProbeResult(reachable = false)
        statusDao.upsert(result.toEntity(machine.id))
        return result
    }

    private fun newPairedClient(machine: SavedMachine): GxClient {
        val chooser = machine.addresses.takeIf { it.size > 1 }?.let { all ->
            RouteChooser(all.map { it.apiBase }).also { choosers[machine.id] = it }
        }
        return GxClient(machine.primary, { secrets.apiKey(machine.id) }, debugLog = debugLog(),
            cache = caches.httpCache(machine.id), routes = chooser, pinned = machine.pin?.let(::PinnedTls))
    }

    private fun newClient(machineId: String, address: MachineAddress) =
        GxClient(address, { secrets.apiKey(machineId) }, debugLog = debugLog(), cache = caches.httpCache(machineId))

    private fun debugLog(): ((String) -> Unit)? =
        if (BuildConfig.DEBUG) { line -> Log.d("GxHttp", line) } else null
}

fun ProbeResult.toEntity(machineId: String) = MachineStatusEntity(
    machineId = machineId,
    reachable = reachable,
    latencyMs = latencyMs,
    version = version,
    machineName = auth?.machine,
    keyRequired = auth?.keyRequired,
    keyOk = auth?.keyOk,
    canRunProtected = auth?.canRunProtected,
    networkAccess = auth?.networkAccess,
    gpuName = gpu?.vram?.takeIf { it.queried }?.gpuName,
    vramUsedMb = gpu?.vram?.takeIf { it.queried }?.usedMb,
    vramTotalMb = gpu?.vram?.takeIf { it.queried }?.totalMb,
    errorText = (error as? GxError)?.message,
    needsUpdate = needsUpdate,
    checkedAt = System.currentTimeMillis(),
)

/** The demo's files under assets/demo, with its sample content in the app's language. */
internal fun demoAssets(context: Context) = DemoAssets { path ->
    val open = { name: String -> runCatching { context.assets.open("demo/$name") }.getOrNull() }
    if (path == "seed.json") demoSeedNames(context).firstNotNullOfOrNull(open) else open(path)
}

/**
 * The demo's sample content in the app's language where a translation is bundled
 * (seed-de.json, seed-pt-BR.json), then the English one. The app's own language
 * choice (App settings) comes before the phone's.
 */
private fun demoSeedNames(context: Context): List<String> {
    val locale = androidx.appcompat.app.AppCompatDelegate.getApplicationLocales()[0]
        ?: context.resources.configuration.locales[0]
    return listOfNotNull(
        locale.country.takeIf { it.isNotEmpty() }?.let { "seed-${locale.language}-$it.json" },
        "seed-${locale.language}.json",
        "seed.json",
    )
}
