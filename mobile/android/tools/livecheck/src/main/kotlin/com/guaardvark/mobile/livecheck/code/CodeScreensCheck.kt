package com.guaardvark.mobile.livecheck.code

import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrl
import kotlin.system.exitProcess

/**
 * Reads what the Code screens (Self-Improvement, Autoresearch, System Map, Code Editor) read,
 * through the app's own DTOs, and prints what came back. GET requests only: it changes nothing
 * on the machine. GX_BASE_URL=http://<address>:5000, GX_API_KEY optional. Exit status 1 when a
 * read failed or did not decode.
 */
fun main() = runBlocking {
    val base = System.getenv("GX_BASE_URL")?.trim().orEmpty()
    if (base.isEmpty()) {
        println("GX_BASE_URL is not set; nothing to check.")
        return@runBlocking
    }
    val url = base.toHttpUrl()
    val key = System.getenv("GX_API_KEY")?.trim()?.takeIf { it.isNotEmpty() }
    val address = MachineAddress.parse(url.host, url.port, MachineAddress.DEFAULT_UI_PORT).getOrElse {
        println("FAIL address: ${it.message}")
        exitProcess(1)
    }.copy(https = url.isHttps)
    val c = GxClient(address, { key })
    var failures = 0

    suspend fun check(name: String, block: suspend () -> String) {
        try {
            println("ok   $name: ${block()}")
        } catch (e: Throwable) {
            failures++
            val detail = if (e is GxError.Refused) "refused ${e.status} ${e.rawCode}: ${e.serverMessage}" else "${e::class.simpleName}: ${e.message}"
            println("FAIL $name: $detail")
        }
    }

    // Self-Improvement
    check("self-improvement status") { c.on(c.selfImprovement, "status") { status() }.data.let { "enabled=${it?.enabled} locked=${it?.codebaseLocked} last=${it?.lastRun?.id}/${it?.lastRun?.status} baseline=${it?.lastRun?.baseline}" } }
    check("self-improvement runs") { c.on(c.selfImprovement, "runs") { runs(5, 0) }.data.let { d -> "total=${d?.total} first=${d?.runs?.firstOrNull()?.let { "${it.id} ${it.trigger} ${it.status} changes=${it.changes.size}" }}" } }
    check("pending-fixes count") { c.on(c.selfImprovement, "count") { countFixes(1) }.data.toString() }
    check("pending-fixes") { c.on(c.selfImprovement, "fixes") { fixes(100) }.data.orEmpty().let { l -> "${l.size} fixes, statuses=${l.groupingBy { it.status }.eachCount()}, first freshness=${l.firstOrNull()?.freshnessState} verdict=${l.firstOrNull()?.inboundVerdict}" } }
    check("self-edits") { c.on(c.selfImprovement, "self-edits") { selfEdits(50) }.edits.let { l -> "${l.size} edits, first=${l.firstOrNull()?.let { "${it.id} ${it.status} files=${it.files.map { f -> f.path }} checks=${it.checks.size}" }}" } }

    // Autoresearch
    check("autoresearch status") { c.on(c.autoresearch, "status") { status() }.let { "running=${it.running} active=${it.activeRun?.id} keeps=${it.codeKeeps.size} pairs=${it.evalPairs} judge=${it.judge}" } }
    var runId: String? = null
    check("autoresearch runs") { c.on(c.autoresearch, "runs") { runs() }.runs.also { runId = it.firstOrNull()?.id }.let { l -> "${l.size} runs, first=${l.firstOrNull()?.let { "${it.runTag} ${it.status} ${it.baselineScore}->${it.latestScore}" }}" } }
    runId?.let { id ->
        check("autoresearch run detail") { c.on(c.autoresearch, "run") { run(id) }.let { "report ${it.reportMd?.length ?: 0} chars" } }
        check("autoresearch ledger") { c.on(c.autoresearch, "ledger") { ledger(id) }.use { it.string().lines().first() } }
    }
    check("autoresearch settings") { c.on(c.autoresearch, "settings") { settings() }.keys.joinToString() }
    check("autoresearch promotions") { c.on(c.autoresearch, "promotions") { promotions() }.promotions.size.toString() + " promotions" }
    check("autoresearch metrics") { c.on(c.autoresearch, "metrics") { metrics(50) }.experiments.let { l -> "${l.size} experiments, sources=${l.groupingBy { it.proposalSource }.eachCount()}" } }

    // System Map
    check("system map snapshot") {
        c.on(c.systemMap, "snapshot") { snapshot() }.let { m ->
            "files=${m.fileCount} status=${m.status} modules=${m.nodeMeta.size} graph=${m.dependencyGraph.size} edges=${m.dependencyGraph.values.sumOf { it.size }} findings=${m.findings.size} tools=${m.toolGraph?.registeredTools?.size} cache=${m.cache}"
        }
    }
    check("system map findings") { c.on(c.systemMap, "findings") { findings("high,medium,low") }.findings.let { l -> "${l.size} findings, kinds=${l.groupingBy { it.kind }.eachCount().entries.take(6)}" } }
    check("system map code index") { c.on(c.systemMap, "code-index") { codeIndex() }.toString() }
    check("system map module query") { c.on(c.systemMap, "query") { query("module", "backend/app.py") }.answer.orEmpty().lines().first() }

    // Code Editor
    var docId: Int? = null
    check("code editor session") {
        c.on(c.codeEditor, "session") { session() }.let { s ->
            val tabs = com.guaardvark.mobile.net.sessionTabs(s)
            docId = tabs.firstNotNullOfOrNull { t -> (t["source"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.takeIf { it == "document" }?.let { (t["documentId"] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toIntOrNull() } }
            "${tabs.size} tabs, sources=${tabs.map { (it["source"] as? kotlinx.serialization.json.JsonPrimitive)?.content }}, keys=${s.keys}"
        }
    }
    check("library root") { c.on(c.library, "browse") { browse(path = "/") }.data.let { d -> "${d?.folders?.size} folders, live repo mount=${d?.folders?.firstOrNull { it.liveRepo }?.path}" } }
    check("checkout browse") { c.on(c.codeEditor, "repo browse") { repoBrowse("backend") }.data.let { d -> "${d?.folders?.size} folders, ${d?.documents?.size} files, first=${d?.documents?.firstOrNull()?.path}" } }
    check("checkout file") { c.on(c.codeEditor, "repo file") { repoFile("backend/__init__.py") }.data?.content?.lines()?.size.toString() + " lines" }
    docId?.let { id -> check("document text") { c.on(c.codeEditor, "doc text") { documentText(id) }.use { it.string().length.toString() + " chars" } } }
    check("library search") { c.on(c.library, "search") { browse(path = "/", recursive = "1", query = "app.py", limit = 20) }.data?.documents.orEmpty().let { l -> "${l.size} hits, first=${l.firstOrNull()?.filename}" } }

    println(if (failures == 0) "All Code screen reads decoded." else "$failures read(s) failed.")
    if (failures > 0) exitProcess(1)
}
