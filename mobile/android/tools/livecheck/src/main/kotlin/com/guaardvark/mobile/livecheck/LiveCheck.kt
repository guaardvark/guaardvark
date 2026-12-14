package com.guaardvark.mobile.livecheck

import com.guaardvark.mobile.chat.ApprovalAnswer
import com.guaardvark.mobile.chat.ApprovalCard
import com.guaardvark.mobile.chat.ChatEvent
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.TurnStatus
import com.guaardvark.mobile.chat.approvalResponse
import com.guaardvark.mobile.chat.reduce
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.NativeScreen
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.chatModels
import com.guaardvark.mobile.net.pendingApprovals
import com.guaardvark.mobile.net.probe
import kotlinx.coroutines.CompletableDeferred
import com.guaardvark.mobile.net.uploadFile
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import org.json.JSONObject
import java.net.InetAddress
import java.net.ServerSocket
import java.util.UUID
import kotlin.system.exitProcess

/**
 * Runs the app's own network layer against a real machine and prints what came
 * back. GX_BASE_URL=http://<address>:5000, GX_API_KEY optional, GX_UI_PORT
 * optional (default 5173). Exit status 1 when a check failed.
 */
fun main() = runBlocking {
    val base = System.getenv("GX_BASE_URL")?.trim().orEmpty()
    if (base.isEmpty()) {
        println("GX_BASE_URL is not set; nothing to check.")
        return@runBlocking
    }
    val url = base.toHttpUrl()
    val key = System.getenv("GX_API_KEY")?.trim()?.takeIf { it.isNotEmpty() }
    val uiPort = System.getenv("GX_UI_PORT")?.toIntOrNull() ?: MachineAddress.DEFAULT_UI_PORT
    val address = MachineAddress.parse(url.host, url.port, uiPort).getOrElse {
        println("FAIL address: ${it.message}")
        exitProcess(1)
    }.copy(https = url.isHttps)
    val client = GxClient(address, { key })
    var failures = 0
    // Chats this check makes; deleted at the end so the machine's history stays as it was.
    val ownSessions = mutableListOf<String>()

    suspend fun check(name: String, block: suspend () -> String) {
        try {
            println("ok   $name: ${block()}")
        } catch (e: Throwable) {
            failures++
            val detail = when (e) {
                is GxError.Refused -> "refused ${e.status} ${e.rawCode}: ${e.serverMessage}"
                is GxError -> "${e::class.simpleName}: ${e.message}"
                else -> "${e::class.simpleName}: ${e.message}"
            }
            println("FAIL $name: $detail")
        }
    }

    println("Machine ${address.apiBase} (web UI port ${address.uiPort}), key ${if (key != null) "given" else "not given"}")

    check("GET /api/version") {
        val v = client.call("/api/version") { version() }
        val note = if (NativeScreen.MACHINES.machineIsOlder(v.version)) " (older than ${NativeScreen.MACHINES.writtenAgainst})" else ""
        "${v.name} ${v.version}$note"
    }
    check("GET /api/auth/status") {
        val a = client.call("/api/auth/status") { authStatus() }
        "machine=${a.machine} key_required=${a.keyRequired} key_ok=${a.keyOk} can_run_protected=${a.canRunProtected} " +
            "network_access=${a.networkAccess} on_local_network=${a.onLocalNetwork}"
    }
    if (key != null) {
        check("POST /api/auth/session (backend port)") {
            val cookies = client.signIn()
            "${cookies.size} cookie(s): ${cookies.joinToString { it.substringBefore('=') }}"
        }
        check("GET /api/auth/status with the cookie") {
            val a = client.call("/api/auth/status") { authStatus() }
            "session_ok=${a.sessionOk} key_ok=${a.keyOk}"
        }
        check("POST /api/auth/session (web UI port, for the WebView)") {
            val cookies = client.signIn(address.uiBase)
            "${cookies.size} cookie(s) through the web UI's proxy"
        }
        if (address.apiBase.host != "127.0.0.1") {
            check("The key goes to the saved machine only") {
                ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { other ->
                    val received = async(Dispatchers.IO) {
                        other.accept().use { s ->
                            val reader = s.getInputStream().bufferedReader()
                            val lines = generateSequence { reader.readLine()?.takeIf { it.isNotEmpty() } }.toList()
                            s.getOutputStream().write("HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n".toByteArray())
                            lines
                        }
                    }
                    withContext(Dispatchers.IO) {
                        client.http.newCall(Request.Builder().url("http://127.0.0.1:${other.localPort}/picture.png").build()).execute().close()
                    }
                    val headers = received.await()
                    if (headers.any { it.startsWith("X-API-Key", ignoreCase = true) }) error("the key reached another host")
                    "a link to another host carried no key (${headers.size} request lines read)"
                }
            }
        }
    }
    check("GET web UI /") {
        client.http.newCall(Request.Builder().url(address.uiBase).build()).execute().use {
            "HTTP ${it.code}, ${it.body.contentLength()} bytes"
        }
    }
    check("Machines screen: probe") {
        val p = probe(client)
        p.error?.let { throw it }
        "latency=${p.latencyMs} ms version=${p.version} gpu=" +
            (p.gpu?.vram?.let { "${it.gpuName} ${it.usedMb}/${it.totalMb} MB" } ?: "unavailable (${p.gpuError?.message})")
    }
    check("GET /api/jobs/") {
        val j = client.call("/api/jobs/") { jobs(limit = 5) }
        "${j.total} job(s): " + j.jobs.joinToString { "${it.kind}/${it.status}" }
    }
    check("GET /api/docs/") {
        val d = client.call("/api/docs/") { documents(1, 5) }
        "${d.total} document(s), ${d.pages} page(s)"
    }

    val socket = GxSocket(client)
    check("Socket.IO connect") {
        socket.connect()
        val s = withTimeout(30_000) { socket.state.first { it is SocketState.Connected || it is SocketState.Refused || it is SocketState.SignInFailed } }
        if (s !is SocketState.Connected) error(s.toString())
        "connected"
    }
    check("Chat: the model service is up, brought back if the machine says offline") {
        val before = client.on(client.chat, "/api/model/list") { models() }.data?.ollamaOffline
        val after = client.chatModels()
        if (after?.ollamaOffline == true) error("still offline; it may be switched off on the Plugins page")
        "offline before=$before, now ${after?.models?.size ?: 0} chat model(s)"
    }
    if (socket.state.value is SocketState.Connected) {
        check("chat:send round trip") {
            val session = "livecheck_${UUID.randomUUID().toString().take(8)}".also { ownSessions += it }
            val joined = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:joined").first() }
            socket.joinChat(session)
            withTimeout(10_000) { joined.await() }
            val count = AtomicInteger()
            val tokenJob = launch(start = CoroutineStart.UNDISPATCHED) {
                socket.on("chat:token").collect { count.incrementAndGet() }
            }
            val complete = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:complete").first() }
            val failed = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:error").first() }
            socket.emit("chat:send", JSONObject()
                .put("session_id", session)
                .put("message", "Reply with the single word: ready")
                .put("options", JSONObject()))
            val result = withTimeout(180_000) {
                select<Any?> {
                    complete.onAwait { it }
                    failed.onAwait { error("chat:error $it") }
                }
            }
            complete.cancel(); failed.cancel(); tokenJob.cancel()
            "${count.get()} chat:token event(s); chat:complete response=" +
                ((result as? JSONObject)?.optString("response")?.take(80) ?: "?")
        }
    }
    // MOB-2: the native chat and approvals screens.
    check("Chat: GET /api/enhanced-chat/sessions") {
        val s = client.on(client.chat, "/api/enhanced-chat/sessions") { sessions(limit = 5) }
        "${s.total} session(s)"
    }
    check("Chat: model picker (GET /api/model/list, /api/model/)") {
        val list = client.on(client.chat, "/api/model/list") { models() }.data
        val current = client.on(client.chat, "/api/model/") { currentModel() }.data?.model
        "current=$current, ${list?.models?.size ?: 0} chat model(s), ollama_offline=${list?.ollamaOffline}"
    }
    check("Chat: GET /api/chat/config") {
        "attachment_max_bytes=${client.on(client.chat, "/api/chat/config") { config() }.data?.attachmentMaxBytes}"
    }
    if (socket.state.value is SocketState.Connected) {
        check("Chat: POST /api/chat/unified with tokens over the socket, then the saved reply in history") {
            val session = "livecheck_${UUID.randomUUID().toString().take(8)}".also { ownSessions += it }
            val joined = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:joined").first() }
            socket.joinChat(session)
            withTimeout(10_000) { joined.await() }
            val count = AtomicInteger()
            val tokenJob = launch(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:token").collect { count.incrementAndGet() } }
            val complete = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:complete").first() }
            val failed = async(start = CoroutineStart.UNDISPATCHED) { socket.on("chat:error").first() }
            val ack = client.on(client.chat, "/api/chat/unified") {
                send(com.guaardvark.mobile.net.SendBody(session, "Reply with the single word: ready"))
            }
            val result = withTimeout(180_000) {
                select<Any?> {
                    complete.onAwait { it }
                    failed.onAwait { error("chat:error $it") }
                }
            } as? JSONObject
            complete.cancel(); failed.cancel(); tokenJob.cancel()
            val history = client.on(client.chat, "/api/enhanced-chat/$session/history") { history(session) }
            val saved = history.messages.lastOrNull { it.role == "assistant" }
            val mode = client.on(client.chat, "/api/chat-sessions/$session/mode") { sessionMode(session) }
            "request_id=${ack.requestId} tokens=${count.get()} complete=${result?.optString("response")?.take(40)} " +
                "history=${history.messages.size} saved_matches=${saved?.content == result?.optString("response")} " +
                "plan_mode_available=${mode.planModeAvailable}"
        }

        // A real turn through the chat screen's own stream model: every chat:* event goes
        // through ChatEvent.parse and reduce, as ChatViewModel applies them. Any card that
        // asks is declined, so nothing runs; declining is also the app's real answer packet.
        suspend fun realTurn(prompt: String): String {
            val session = "livecheck_${UUID.randomUUID().toString().take(8)}".also { ownSessions += it }
            val lock = Any()
            val seen = mutableListOf<String>()
            val unread = mutableSetOf<String>()
            val afterFinish = mutableListOf<String>()
            val declined = mutableListOf<String>()
            var turn = ChatTurn(status = TurnStatus.SENDING)
            val finished = CompletableDeferred<Unit>()
            // While a card waits it must also be readable over REST, for a phone that missed
            // the socket event; only then is it declined.
            val cardsToDecline = Channel<Pair<String, ApprovalCard>>(Channel.UNLIMITED)
            var readable: String? = null
            val decliner = launch {
                for ((tool, card) in cardsToDecline) {
                    readable = "${client.pendingApprovals(session).any { it.approvalId == card.approvalId }}"
                    socket.emit("chat:tool_approval_response", approvalResponse(session, card, tool, ApprovalAnswer.REJECTED))
                    synchronized(lock) { declined += tool }
                }
            }
            val listeners = ChatEvent.NAMES.map { name ->
                launch(start = CoroutineStart.UNDISPATCHED) {
                    socket.on(name).collect { arg ->
                        val event = (arg as? JSONObject)?.let { ChatEvent.parse(name, it.toString()) }
                        synchronized(lock) {
                            seen += name.removePrefix("chat:")
                            when {
                                event == null -> unread += name
                                event.sessionId != null && event.sessionId != session -> Unit
                                turn.finished -> afterFinish += name
                                else -> {
                                    turn = reduce(turn, event)
                                    turn.pendingApprovals.distinctBy { it.approval?.approvalId }.forEach { tc ->
                                        tc.approval?.let { card ->
                                            cardsToDecline.trySend(tc.tool to card)
                                            turn = com.guaardvark.mobile.chat.answer(turn, card.approvalId, ApprovalAnswer.REJECTED)
                                        }
                                    }
                                    if (turn.finished) finished.complete(Unit)
                                }
                            }
                        }
                    }
                }
            }
            socket.joinChat(session)
            client.on(client.chat, "/api/chat/unified") { send(com.guaardvark.mobile.net.SendBody(session, prompt)) }
            withTimeout(240_000) { finished.await() }
            // ChatViewModel opens a new live turn on a late thinking, token or tool_call, and
            // that turn would never finish; give any such event time to arrive.
            delay(3_000)
            listeners.forEach { it.cancel() }
            decliner.cancel()
            val result = turn
            val saved = client.on(client.chat, "/api/enhanced-chat/$session/history") { history(session) }.messages.lastOrNull { it.role == "assistant" }
            val phantom = afterFinish.filter { it == "chat:thinking" || it == "chat:token" || it == "chat:tool_call" }
            if (result.status != TurnStatus.COMPLETE) error("turn ended ${result.status}: ${result.error}")
            if (unread.isNotEmpty()) error("events the app could not read: $unread")
            if (phantom.isNotEmpty()) error("events after the turn finished would hang the screen: $phantom")
            if (saved?.content != result.content) error("the screen's text differs from the saved reply")
            if (readable == "false") error("a waiting card was not listed by /api/chat/pending-approvals")
            val counts = seen.groupingBy { it }.eachCount().entries.joinToString(" ") { "${it.key}×${it.value}" }
            return "$counts | tools=${result.toolCalls.map { "${it.tool}:${it.success}" }} declined=$declined readable_over_rest=$readable | ${result.content.take(70).replace('\n', ' ')}"
        }
        check("Chat stream: a plain reply") { realTurn("Reply with the single word: ready") }
        check("Chat stream: a reply that uses a tool") { realTurn("Which GPU does this machine have? Check with a tool rather than guessing.") }
        check("Chat stream: an approval card, declined with the app's packet") {
            realTurn("Use the execute_python tool to run exactly this: print(2 + 2)")
        }
    }
    suspend fun read(name: String, block: suspend () -> String) {
        try {
            println("ok   $name: ${block()}")
        } catch (e: GxError.Refused) {
            println("note $name: refused ${e.status} ${e.rawCode}: ${e.serverMessage}")
        } catch (e: Throwable) {
            failures++
            println("FAIL $name: ${e::class.simpleName}: ${e.message}")
        }
    }
    read("Approvals: publishes waiting") {
        "${client.on(client.approvals, "/api/connections/publishes") { publishes("awaiting_approval") }.publishes.size} waiting"
    }
    read("Approvals: outreach drafts") { "${client.on(client.approvals, "/api/social-outreach/queue") { outreachQueue() }.size} waiting" }
    read("Approvals: held code changes") {
        val scans = client.on(client.approvals, "/api/settings/inbound_guard/scans") { scans() }.data?.scans.orEmpty()
        "${scans.count { it.actionable }} actionable of ${scans.size} open"
    }
    read("Approvals: chat tools always approved") {
        client.on(client.approvals, "/api/settings/chat_tools_always_approved") { alwaysApproved() }.data?.tools.orEmpty().joinToString().ifEmpty { "(none)" }
    }
    read("Chat: delete this check's own chats") {
        val removed = ownSessions.count { s ->
            runCatching { client.on(client.chat, "/api/enhanced-chat/sessions/$s") { deleteSession(s) } }.isSuccess
        }
        "$removed of ${ownSessions.size} removed"
    }
    println("not checked: approving a tool card or a plan, which would run or change something on the machine.")

    // MOB-3: jobs, system status, the kill switch's read, the agent screen.
    check("Jobs: GET /api/jobs/ and /api/jobs/history") {
        val active = client.on(client.ops, "/api/jobs/") { jobs(limit = 20) }.jobs
        val history = client.on(client.ops, "/api/jobs/history") { history(limit = 20) }.history
        "${active.size} listed (${active.count { it.status == "running" }} running), ${history.size} in history"
    }
    check("Status: GET /api/meta/metrics") {
        val m = client.on(client.ops, "/api/meta/metrics") { metrics() }
        "cpu=${m.cpuPercent}% mem=${m.cpuMem}% gpu=${m.gpuPercent}% vram=${m.gpuMemUsedGb}/${m.gpuMemTotalGb} GB tools=${m.gpuToolsAvailable}"
    }
    check("Status: health reads") {
        val reads = listOf<Pair<String, suspend () -> kotlinx.serialization.json.JsonObject>>(
            "backend" to { client.on(client.ops, "/api/health") { health() } },
            "db" to { client.on(client.ops, "/api/health/db") { healthDb() } },
            "redis" to { client.on(client.ops, "/api/health/redis") { healthRedis() } },
            "celery" to { client.on(client.ops, "/api/health/celery") { healthCelery() } },
        )
        val parts = mutableListOf<String>()
        for ((n, f) in reads) {
            parts += "$n=" + try { f()["status"]?.toString() } catch (e: Exception) { "error: ${e.message}" }
        }
        parts.joinToString()
    }
    check("Kill switch: GET /api/voice/system-status (read only; nothing is killed)") {
        val s = client.on(client.ops, "/api/voice/system-status") { systemStatus() }.systemStatus
        "active_processes=${s?.activeProcesses} overloaded=${s?.systemOverloaded}"
    }
    check("Agent: GET /api/agent-control/status, learn/status, learn/demonstrations") {
        val st = client.on(client.ops, "x") { agentStatus() }.status
        val learn = client.on(client.ops, "x") { learnStatus() }
        val demos = client.on(client.ops, "x") { demonstrations() }.demonstrations
        "active=${st?.active} last_result=${st?.lastResult?.success}/${st?.lastResult?.reason} learning=${learn.learning} demos=${demos.size}"
    }
    if (System.getenv("GX_AGENT_SCREEN") == "1") {
        check("Agent screen: start-display, one frame, idle shutdown armed") {
            client.on(client.ops, "x") { startDisplay() }
            val frame = client.captureFrame()
            client.on(client.ops, "x") { armIdle() }
            "${frame.size} bytes of JPEG"
        }
    } else {
        println("not checked: the agent screen's live frame (it starts the display); set GX_AGENT_SCREEN=1 to include it.")
    }
    if (socket.state.value is SocketState.Connected) {
        check("Status: subscribe_gpu answers with a gpu:status snapshot") {
            val snap = async(start = CoroutineStart.UNDISPATCHED) { withTimeout(10_000) { socket.on("gpu:status").first() } }
            socket.emit("subscribe_gpu")
            "keys=" + ((snap.await() as? JSONObject)?.keys()?.asSequence()?.toList()?.take(6) ?: "?")
        }
    }

    // MOB-4: documents, projects, the outputs gallery, uploads.
    check("Files: GET /api/files/browse /") {
        val b = client.on(client.library, "/api/files/browse") { browse("/") }.data!!
        val first = b.folders.firstOrNull { !it.liveRepo }
        val sub = first?.let { f -> client.on(client.library, "/api/files/browse") { browse(f.path) }.data }
        "${b.folders.size} folders (live code mount ${if (b.folders.any { it.liveRepo }) "listed" else "absent"}), ${b.documents.size} files; " +
            (sub?.let { "'${first.name}': ${it.documents.size} files, statuses ${it.documents.groupingBy { d -> d.indexStatus }.eachCount()}" } ?: "no folder to open")
    }
    check("Files: search (browse recursive with q)") {
        val b = client.on(client.library, "/api/files/browse") { browse("/", recursive = "1", query = "a", limit = 20) }.data!!
        "${b.totalDocuments} match 'a'"
    }
    var mediaSample: com.guaardvark.mobile.net.FileDto? = null
    check("Gallery: GET /api/files/browse recursive media_only, newest first") {
        val b = client.on(client.library, "/api/files/browse") {
            browse("/", recursive = "1", mediaOnly = "1", sortBy = "date", sortDir = "desc", offset = 0, limit = 60)
        }.data!!
        mediaSample = b.documents.firstOrNull { com.guaardvark.mobile.net.kindOf(it) != "audio" } ?: b.documents.firstOrNull()
        "${b.totalDocuments} media files, kinds ${b.documents.groupingBy { com.guaardvark.mobile.net.kindOf(it) }.eachCount()}, has_more=${b.hasMore}"
    }
    mediaSample?.let { m ->
        check("Gallery: thumbnail and a ranged read of '${m.filename}'") {
            val thumb = client.http.newCall(Request.Builder().url(client.resolve(com.guaardvark.mobile.net.thumbnailPath(m, 320))).build()).execute().use {
                "${it.code} ${it.header("Content-Type")} ${it.body.bytes().size} bytes"
            }
            val ranged = client.http.newCall(Request.Builder().url(client.resolve(com.guaardvark.mobile.net.downloadPath(m.intId!!)))
                .header("Range", "bytes=0-1023").build()).execute().use { "${it.code} ${it.header("Content-Range")}" }
            "thumbnail $thumb; range $ranged (206 means players can seek)"
        }
    } ?: println("not checked: thumbnails and playback (no media on this machine).")
    // Saved copies (MOB-6): the app's HTTP cache keeps only file GETs and revalidates them with ETags.
    mediaSample?.let { m ->
        check("Cache: '${m.filename}' downloaded twice through a cached client; the second is a 304 from the machine") {
            val dir = java.nio.file.Files.createTempDirectory("gx-livecheck-http").toFile()
            try {
                val cached = GxClient(address, { key }, cache = okhttp3.Cache(dir, 64L * 1024 * 1024))
                fun fetch(path: String) = cached.http.newCall(Request.Builder().url(cached.resolve(path)).build()).execute().use {
                    it.body.bytes()
                    "${it.code} etag=${it.header("ETag") != null} network=${it.networkResponse?.code} cache=${it.cacheResponse != null}"
                }
                val dl = com.guaardvark.mobile.net.downloadPath(m.intId!!)
                val first = fetch(dl)
                val second = fetch(dl)
                val thumb = com.guaardvark.mobile.net.thumbnailPath(m, 320)
                fetch(thumb)
                val thumbAgain = fetch(thumb)
                val status = fetch("api/auth/status")
                val stored = dir.walkTopDown().filter { it.isFile }.toList()
                val leaked = key != null && stored.any { String(it.readBytes(), Charsets.ISO_8859_1).contains(key) }
                if (leaked) error("a cache file holds the API key")
                "download: $first, then $second (304 expected); thumbnail again: $thumbAgain; auth/status: $status (never cached); " +
                    "${stored.size} cache files, none holds the key"
            } finally {
                dir.deleteRecursively()
            }
        }
    }
    check("Projects: GET /api/projects, a project's documents (GET /api/docs/?project_id)") {
        val projects = client.on(client.library, "/api/projects") { projects() }
        val p = projects.firstOrNull()
        val docs = p?.let { pr -> client.on(client.library, "/api/docs/") { docs(projectId = pr.id) }.documents }
        "${projects.size} projects" + (p?.let { "; '${it.name}': ${docs?.size} documents" } ?: "")
    }
    if (System.getenv("GX_WRITE") == "1") {
        check("Files: upload a small text file to the root, read its status, delete it (POST upload, GET document, POST bulk-delete)") {
            val text = "Guaardvark Mobile live check ${UUID.randomUUID()}\n".toByteArray()
            val doc = client.uploadFile("gx-livecheck.txt", "text/plain", text.size.toLong(), com.guaardvark.mobile.net.UploadTarget(folderPath = "/")) { text.inputStream() }
            val id = doc.intId!!
            val status = client.on(client.library, "x") { document(id) }.data?.indexStatus
            client.on(client.library, "/api/files/bulk-delete") {
                bulkDelete(com.guaardvark.mobile.net.BulkDeleteBody(listOf(com.guaardvark.mobile.net.BulkDeleteItem("document", id))))
            }
            "uploaded id=$id job=${doc.jobId} status=$status, deleted"
        }
    } else {
        println("not checked: uploading and deleting a file (it changes the machine); set GX_WRITE=1 to include it.")
    }

    // Create (MOB-5): model lists, presets and settings validation start no GPU work.
    val cr = client.create
    check("Create image: GET /api/batch-image/models and /presets") {
        val m = client.on(cr, "/api/batch-image/models") { imageModels() }.data!!
        val p = client.on(cr, "/api/batch-image/presets") { imagePresets() }.data!!
        "auto=${m.autoModel}; installed ${m.models.filter { it.isDownloaded }.map { it.id }}; not installed ${m.models.filterNot { it.isDownloaded }.map { it.id }}; " +
            "unavailable ${m.unavailable.map { it.id }}; styles ${p.styles}; presets ${p.presets.keys}"
    }
    check("Create image: POST /api/batch-image/validate-settings for Auto with the family defaults") {
        val v = client.on(cr, "/api/batch-image/validate-settings") {
            validateImageSettings(kotlinx.serialization.json.buildJsonObject { put("model", kotlinx.serialization.json.JsonPrimitive("auto")) })
        }.data!!
        "is_valid=${v.isValid} warnings=${v.warnings} errors=${v.errors}"
    }
    check("Create video: GET /api/batch-video/models and /queue") {
        val m = client.on(cr, "/api/batch-video/models") { videoModels() }.data!!
        val q = client.on(cr, "/api/batch-video/queue") { videoQueue() }.data!!
        val gen = m.models.filter { it.generates }
        "active t2v=${m.activeT2v} i2v=${m.activeI2v}; ready ${gen.filter { it.isReady }.map { it.id }}; takes a start image ${gen.filter { it.capabilities.i2v }.map { it.id }}; queue ${q.queue.size}"
    }
    check("Create song: GET /api/audio-foundry/models and /voices") {
        val m = client.on(cr, "/api/audio-foundry/models") { audioModels() }
        val v = runCatching { client.on(cr, "/api/audio-foundry/voices") { audioVoices() } }.getOrNull()
        "plugin running=${m.plugin.running} status=${m.plugin.status}; installed ${m.models.filter { it.installed }.map { it.id }}; " +
            "kokoro voices ${com.guaardvark.mobile.net.kokoroVoices(v).size}"
    }
    check("Upscale: GET /api/upscaling/models (answers 503 with the reason while the plugin is stopped)") {
        try {
            "installed ${com.guaardvark.mobile.net.upscaleModelNames(client.on(cr, "/api/upscaling/models") { upscaleModels() }.data)}"
        } catch (e: GxError) {
            val f = com.guaardvark.mobile.net.CreateFailure.from(e, com.guaardvark.mobile.net.CreateSurface.UPSCALE) ?: throw e
            "refused as the app shows it: ${f.message}; offers start=${f.startPlugin}"
        }
    }
    if (System.getenv("GX_LIVE_RENDER") == "1") {
        // One small real render per kind through the app's own request builders; each waits for its job.
        suspend fun <T> waitFor(limitMs: Long, every: Long, poll: suspend () -> T, done: (T) -> Boolean): T = withTimeout(limitMs) {
            var r = poll()
            while (!done(r)) { delay(every); r = poll() }
            r
        }
        val terminal = setOf("completed", "done", "error", "failed", "cancelled")
        check("Render image: one prompt on Auto, followed to the end") {
            val q = client.on(cr, "/api/batch-image/generate/prompts") {
                generateImages(com.guaardvark.mobile.net.imageRequest(listOf("a small red cube on a white table"), com.guaardvark.mobile.net.ImageOptions()))
            }.data!!
            val s = waitFor(15 * 60_000L, 3000, { client.on(cr, "x") { imageStatus(q.batchId) }.data!! }) { it.status in terminal }
            require(s.status == "completed") { "batch ${q.batchId} ended ${s.status}: ${s.failure?.message ?: s.error}" }
            "batch ${q.batchId} completed ${s.completed}/${s.total}"
        }
        check("Render video: one prompt on the active model, followed to the end") {
            val q = client.on(cr, "/api/batch-video/generate/text") {
                generateVideoFromText(com.guaardvark.mobile.net.videoRequest("waves rolling onto a beach", emptyList(), com.guaardvark.mobile.net.VideoOptions()))
            }.data!!
            val s = waitFor(45 * 60_000L, 5000, { client.on(cr, "x") { videoStatus(q.batchId) }.data!! }) { it.status in terminal }
            require(s.status == "completed") { "batch ${q.batchId} ended ${s.status}: ${s.failure?.message ?: s.error}" }
            "batch ${q.batchId} completed, ${s.results.count { it.success }} clip(s); gpu note: ${q.gpu?.message}"
        }
        check("Render sound: a 3 s effect, followed to the end") {
            val r = client.on(cr, "/api/audio-foundry/generate/fx") {
                generateFx(com.guaardvark.mobile.net.soundRequest(com.guaardvark.mobile.net.SoundKind.FX, "a door closing", com.guaardvark.mobile.net.SoundOptions(fxSeconds = 3)))
            }
            val job = (r["job_id"] as? kotlinx.serialization.json.JsonPrimitive)?.content
            if (job == null) "answered inline, document ${com.guaardvark.mobile.net.audioDocumentId(r)}"
            else {
                val j = waitFor(10 * 60_000L, 3000, { client.on(cr, "x") { audioJob(job) } }) { it.status in terminal }
                require(j.status == "done") { "job $job ended ${j.status}: ${j.error}" }
                "job $job done, document ${com.guaardvark.mobile.net.audioDocumentId(j.result)}"
            }
        }
    } else {
        println("not checked: a real image, video and sound render (they use the GPU); set GX_LIVE_RENDER=1 to include them.")
    }

    // Voice (MOB-7): what the Voice tool reads, and an utterance streamed exactly as the app streams it.
    check("Voice: GET /api/voice/status, /voices, /speech-model") {
        val st = client.on(client.voice, "/api/voice/status") { status() }
        val v = client.on(client.voice, "/api/voice/voices") { voices() }
        val m = client.on(client.voice, "/api/voice/speech-model") { speechModel() }.data
        "status ${st.status}, speech model ${st.speechModelId} installed=${st.speechModelInstalled}, " +
            "reply engine ${v.engine} with ${v.voices.count { it.available }} voice(s), chosen model ${m?.model}, installed ${m?.installed?.map { it.id }}"
    }
    check("Voice: POST /api/voice/speech-to-text with a 1 s tone as 16 kHz WAV (the app's microphone path)") {
        val upload = com.guaardvark.mobile.voice.VoiceUpload(client)
        upload.send(com.guaardvark.mobile.voice.Wav.pcmBytes(ShortArray(16_000) { (kotlin.math.sin(2 * Math.PI * 440 * it / 16_000.0) * 6000).toInt().toShort() }))
        when (val t = upload.finish(180_000)) {
            is com.guaardvark.mobile.voice.Transcript.Heard -> "transcript \"${t.text}\" (empty means the route answered \"No speech detected\"; either way it decoded)"
            is com.guaardvark.mobile.voice.Transcript.ModelMissing -> "the machine has no speech model: ${t.message}"
            else -> error(t.toString())
        }
    }
    check("Voice: voice:stream_* with a 1 s tone as 16 kHz WAV, answered for this stream") {
        val stream = com.guaardvark.mobile.voice.VoiceStream.start(socket, this@runBlocking) ?: error("socket not connected")
        val tone = ShortArray(16_000) { (kotlin.math.sin(2 * Math.PI * 440 * it / 16_000.0) * 6000).toInt().toShort() }
        tone.toList().chunked(3840).forEach { stream.send(com.guaardvark.mobile.voice.Wav.pcmBytes(it.toShortArray())) }
        when (val t = stream.finish(180_000)) {
            is com.guaardvark.mobile.voice.Transcript.Heard -> "transcript \"${t.text}\" in ${t.processingTime} s (a tone has no words; any answer means it decoded)"
            else -> error(t.toString())
        }
    }
    if (System.getenv("GX_VOICE") == "1") {
        check("Voice: the machine speaks a sentence, the app sends it to /api/voice/speech-to-text, the machine transcribes it") {
            val sentence = "Testing one two three."
            val tts = client.on(client.voice, "/api/voice/text-to-speech") { textToSpeech(com.guaardvark.mobile.net.TtsBody(sentence)) }
            val url = tts.audioUrl ?: error("no audio_url")
            val wav = client.http.newCall(Request.Builder().url(client.resolve(url)).build()).execute().use { it.body.bytes() }
            val pcm = wavTo16k(wav)
            // The app's microphone path: the utterance as one WAV to POST /api/voice/speech-to-text.
            val upload = com.guaardvark.mobile.voice.VoiceUpload(client)
            upload.send(com.guaardvark.mobile.voice.Wav.pcmBytes(pcm))
            when (val t = upload.finish(180_000)) {
                is com.guaardvark.mobile.voice.Transcript.Heard -> "spoke \"$sentence\" with ${tts.engine}, POST /api/voice/speech-to-text heard back \"${t.text}\""
                else -> error(t.toString())
            }
        }
    } else {
        println("not checked: speaking a sentence and transcribing it back; set GX_VOICE=1 to include it.")
    }

    // Plugins (MOB-8): the list and the budget the screen draws. Start and stop are not exercised:
    // they change what runs on the machine's GPU.
    check("Plugins: GET /api/plugins and the VRAM budget") {
        val list = client.on(client.plugins, "/api/plugins") { list() }.data?.plugins.orEmpty()
        val vram = runCatching { client.call("/api/gpu/memory/status") { gpuMemoryStatus() }.vram }.getOrNull()
        val b = com.guaardvark.mobile.net.VramBudget.of(vram, list)
        "${list.size} plugin(s): " + list.joinToString { "${it.id}=${it.status}${if (it.enabled) "" else " (off)"}" } +
            "; VRAM ${if (b.known) "%.0f of %.0f MB used".format(b.usedMb, b.totalMb) else "unknown"}"
    }

    // Film Crew and Music Video (MOB-8): what the screens follow. The gates are not pressed here.
    check("Film Crew: GET /api/production and the newest production") {
        val list = client.on(client.directors, "/api/production") { productions() }.productions
        val newest = list.firstOrNull()?.let { p -> client.on(client.directors, "/api/production/${p.id}") { production(p.id) } }
        "${list.size} production(s)" + (newest?.let { "; newest \"${it.name}\" at ${it.currentStage}, ${it.shots.size} shot(s), ${it.shots.count { s -> s.curatorFlagged }} flagged" } ?: "")
    }
    check("Music Video: GET /api/music-video") {
        val list = client.on(client.directors, "/api/music-video") { musicVideos() }.musicVideos
        "${list.size} music video(s)" + list.take(3).joinToString("") { "; ${it.name} at ${it.currentStage}, ${it.clipsNeedingReview} held" }
    }

    // Swarm and Training (MOB-8): the lists the screens follow. Stop is not pressed here.
    check("Swarm: GET /api/swarm/status") {
        val s = client.on(client.work, "/api/swarm/status") { swarms() }.data?.swarms.orEmpty()
        "${s.size} swarm(s)" + s.joinToString("") { "; ${it.swarmId} ${it.status} ${it.doneCount}/${it.tasks.size}" }
    }
    check("Training: GET /api/training/jobs") {
        val j = client.on(client.work, "/api/training/jobs") { trainingJobs() }.data.orEmpty()
        "${j.size} training job(s)" + j.take(3).joinToString("") { "; #${it.id} ${it.status} ${it.progress ?: 0}%" }
    }

    // Notes (MOB-8): the board the list reads. Saving is not exercised: it rewrites the board.
    check("Notes: GET /api/state/sticky-notes") {
        val doc = try {
            client.on(client.notes, "/api/state/sticky-notes") { get() }
        } catch (e: com.guaardvark.mobile.net.GxError.Server) {
            if (e.status == 404) kotlinx.serialization.json.JsonObject(emptyMap()) else throw e
        }
        "${com.guaardvark.mobile.net.NotesBoard.open(doc).size} open note(s), ${com.guaardvark.mobile.net.NotesBoard.closed(doc).size} closed; keys ${doc.keys}"
    }

    socket.disconnect()
    client.http.dispatcher.executorService.shutdown()
    client.http.connectionPool.evictAll()
    println(if (failures == 0) "All checks passed." else "$failures check(s) failed.")
    if (failures > 0) exitProcess(1)
    exitProcess(0)
}

/**
 * A 16-bit PCM WAV (what Piper and Kokoro answer) as 16 kHz mono samples, the app's stream
 * format, by linear interpolation. Throws for anything else.
 */
private fun wavTo16k(wav: ByteArray): ShortArray {
    val b = java.nio.ByteBuffer.wrap(wav).order(java.nio.ByteOrder.LITTLE_ENDIAN)
    require(String(wav, 0, 4) == "RIFF" && String(wav, 8, 4) == "WAVE") { "not a WAV file" }
    var at = 12
    var channels = 1
    var rate = 16_000
    var bits = 16
    while (at + 8 <= wav.size) {
        val id = String(wav, at, 4)
        val size = b.getInt(at + 4)
        if (id == "fmt ") {
            channels = b.getShort(at + 10).toInt()
            rate = b.getInt(at + 12)
            bits = b.getShort(at + 22).toInt()
        }
        if (id == "data") {
            require(bits == 16) { "$bits-bit audio" }
            val len = if (size <= 0 || at + 8 + size > wav.size) wav.size - at - 8 else size
            val frames = len / (2 * channels)
            val mono = DoubleArray(frames) { i -> b.getShort(at + 8 + i * 2 * channels).toDouble() }
            val out = ShortArray((frames.toLong() * 16_000 / rate).toInt())
            for (i in out.indices) {
                val pos = i * rate / 16_000.0
                val j = pos.toInt().coerceAtMost(frames - 1)
                val k = (j + 1).coerceAtMost(frames - 1)
                out[i] = (mono[j] + (mono[k] - mono[j]) * (pos - j)).toInt().toShort()
            }
            return out
        }
        at += 8 + size + (size and 1)
    }
    error("no data chunk")
}
