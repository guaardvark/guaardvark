package com.guaardvark.mobile.net

import kotlinx.coroutines.CancellationException

/**
 * The backend version each native screen was written against, and the routes it
 * needs. A screen whose route answers 404 tells the user the machine needs an
 * update and offers the web UI instead.
 */
enum class NativeScreen(val writtenAgainst: String, val routes: List<String>) {
    MACHINES("3.4.2", listOf("/api/version", "/api/auth/status", "/api/gpu/memory/status")),
    ;

    /** True when [machineVersion] is older than the version this screen was written against. */
    fun machineIsOlder(machineVersion: String?): Boolean =
        machineVersion != null && compareVersions(machineVersion, writtenAgainst) < 0
}

/** Compares dotted versions numerically ("3.10.0" > "3.9.1"); text after a number is ignored. */
fun compareVersions(a: String, b: String): Int {
    fun parts(v: String) = v.trim().removePrefix("v").split('.', '-', '+')
        .map { p -> p.takeWhile(Char::isDigit).toIntOrNull() ?: 0 }
    val pa = parts(a)
    val pb = parts(b)
    for (i in 0 until maxOf(pa.size, pb.size)) {
        val c = (pa.getOrElse(i) { 0 }).compareTo(pb.getOrElse(i) { 0 })
        if (c != 0) return c
    }
    return 0
}

/** What a machine says about itself and about this phone. */
data class ProbeResult(
    val reachable: Boolean,
    val latencyMs: Long? = null,
    val version: String? = null,
    val keySaved: Boolean = false,
    val auth: AuthStatusDto? = null,
    val gpu: GpuSnapshotDto? = null,
    /** The GPU read failed or the route is missing; the rest of the probe stands. */
    val gpuError: GxError? = null,
    val error: GxError? = null,
) {
    /** True when this machine's backend lacks a route [NativeScreen.MACHINES] relies on. */
    val needsUpdate: Boolean get() = error is GxError.NotFound
}

/** Reads /api/version (timed), /api/auth/status and the GPU registry, in that order. */
suspend fun probe(client: GxClient, clock: () -> Long = System::nanoTime): ProbeResult {
    val started = clock()
    val version = try {
        client.call("/api/version") { version() }
    } catch (e: CancellationException) {
        throw e
    } catch (e: GxError) {
        return ProbeResult(reachable = e !is GxError.Unreachable && e !is GxError.HomeNetworkOnly && e !is GxError.Untrusted,
            keySaved = client.hasKey, error = e)
    }
    val latency = (clock() - started) / 1_000_000
    val auth = try {
        client.call("/api/auth/status") { authStatus() }
    } catch (e: CancellationException) {
        throw e
    } catch (e: GxError) {
        return ProbeResult(true, latency, version.version, client.hasKey, error = e)
    }
    var gpuError: GxError? = null
    val gpu = try {
        client.call("/api/gpu/memory/status") { gpuMemoryStatus() }
    } catch (e: CancellationException) {
        throw e
    } catch (e: GxError) {
        gpuError = e
        null
    }
    return ProbeResult(true, latency, version.version, client.hasKey, auth, gpu, gpuError)
}
