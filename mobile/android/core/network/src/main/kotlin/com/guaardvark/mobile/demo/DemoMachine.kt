package com.guaardvark.mobile.demo

import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.json.JSONObject
import java.io.InputStream
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.temporal.ChronoUnit

/** The demo's place among saved machines: a fixed id, and a loopback address that is never dialled. */
object Demo {
    const val MACHINE_ID = "demo"
    val address = MachineAddress("127.0.0.1")
}

/** Opens a bundled file below the demo folder ("seed.json", "media/antlers-raven.jpg"); null when there is none. */
fun interface DemoAssets {
    fun open(path: String): InputStream?
}

/** How fast the demo pretends to work. Tests set these to zero. */
data class DemoPace(
    val thinkMs: Long = 700,
    val wordMs: Long = 45,
    val imageRenderMs: Long = 9_000,
    val videoRenderMs: Long = 16_000,
    val progressEveryMs: Long = 1_000,
)

/** One socket event the demo sends (chat:token, job:event), as [com.guaardvark.mobile.net.GxSocket] hands it on. */
data class DemoEvent(val name: String, val payload: JSONObject)

/**
 * A machine that exists only on the phone. It answers the routes the native
 * screens call from bundled sample data, so every screen works as it does
 * against a real machine and none of them knows the difference.
 *
 * [interceptor] goes first in a [com.guaardvark.mobile.net.GxClient]'s OkHttp
 * client and answers every request itself; it never calls the chain, so no
 * lookup and no connection is made. [events] stands in for the socket.
 *
 * Changes (a sent message, a sample render, an approval) live in memory and
 * [reset] drops them.
 */
class DemoMachine(
    private val assets: DemoAssets,
    private val clock: () -> Long = System::currentTimeMillis,
    private val pace: DemoPace = DemoPace(),
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default),
) {
    private val _events = MutableSharedFlow<DemoEvent>(extraBufferCapacity = 1024)
    val events: SharedFlow<DemoEvent> = _events.asSharedFlow()

    private val lock = Any()
    private var loaded: State? = null
    private val replies = HashMap<String, Job>()

    /** Requests answered since the last [reset], for tests. */
    @Volatile
    var answered: Int = 0
        private set

    val interceptor = Interceptor { chain -> answer(chain.request()) }

    /** Forgets everything done in the demo and stops any reply or render still running. */
    fun reset() {
        scope.coroutineContext[Job]?.cancelChildren()
        synchronized(lock) {
            loaded = null
            replies.clear()
        }
        answered = 0
    }

    /** What the screen emits on the socket. Nothing in the demo waits on these. */
    @Suppress("UNUSED_PARAMETER")
    fun received(event: String, payload: JSONObject?) = Unit

    // ---------------------------------------------------------------- state

    private class Session(val id: String, val createdAt: Long, var lastAt: Long, val messages: MutableList<JsonObject> = mutableListOf())

    private class Render(
        val id: String, val jobId: String, val kind: String, val label: String,
        val startedAt: Long, val durationMs: Long,
        var cancelledAt: Long? = null, var delivered: Boolean = false,
    )

    private class State(val seed: JsonObject, val startedAt: Long) {
        val files = ArrayList<JsonObject>()
        val sessions = LinkedHashMap<String, Session>()
        val jobs = ArrayList<JsonObject>()
        val renders = ArrayList<Render>()
        val publishes = ArrayList<JsonObject>()
        var nextId = 1000
        var nextResult = 0
        val messages: JsonObject get() = seed.obj("messages")
        val machine: JsonObject get() = seed.obj("machine")
    }

    private fun state(): State = synchronized(lock) {
        loaded ?: load().also { loaded = it }
    }

    private fun load(): State {
        val text = assets.open("seed.json")?.use { it.readBytes().decodeToString() } ?: throw IllegalStateException("demo seed missing")
        val seed = GxJson.parseToJsonElement(text).jsonObject
        val now = clock()
        val s = State(seed, now)
        for (m in seed.arr("media")) s.files += mediaRow(m, m.int("id") ?: continue, now - minutes(m))
        for (d in seed.arr("documents")) {
            val name = d.str("file") ?: continue
            val id = d.int("id") ?: continue
            val at = stamp(now - minutes(d))
            s.files += buildJsonObject {
                put("id", id)
                put("filename", name)
                put("path", "${d.str("folder") ?: ""}/$name")
                put("folder", d.str("folder") ?: "/")
                put("type", name.substringAfterLast('.', ""))
                put("size", size("files/$name"))
                put("index_status", d.str("index_status") ?: "INDEXED")
                put("uploaded_at", at)
                put("updated_at", at)
                put("media", "other")
                put("asset", "files/$name")
            }
        }
        for (c in seed.arr("chats")) {
            val id = c.str("id") ?: continue
            val last = now - minutes(c)
            val session = Session(id, last - 4 * 60_000, last)
            c.arr("messages").forEachIndexed { i, m ->
                session.messages += message(id, i, m.str("role") ?: "assistant", m.str("content") ?: "", last - (c.arr("messages").size - i) * 20_000L, m.int("image"))
            }
            s.sessions[id] = session
        }
        for (j in seed.arr("jobs")) {
            val finished = now - minutes(j)
            val seconds = j.num("duration_s") ?: 0.0
            val id = j.str("id") ?: continue
            s.jobs += buildJsonObject {
                put("id", id)
                put("kind", j.str("kind") ?: "task")
                put("status", j.str("status") ?: "completed")
                put("label", j.str("label") ?: "")
                put("progress", if (j.str("status") == "completed") 1.0 else 0.0)
                put("started_at", stamp(finished - (seconds * 1000).toLong()))
                put("finished_at", stamp(finished))
                put("duration_s", seconds)
                put("cancellable", false)
                j.str("error_message")?.let { put("error_message", it) }
            }
        }
        for (p in seed.arr("publishes")) {
            val id = p.int("id") ?: continue
            s.publishes += buildJsonObject {
                put("id", id)
                put("connection_id", p.int("connection_id") ?: 1)
                put("platform", p.str("platform") ?: "")
                put("media_refs", JsonArray((p["media"] as? JsonArray).orEmpty()))
                put("title", p.str("title"))
                put("body", p.str("body"))
                put("visibility", p.str("visibility"))
                put("status", "awaiting_approval")
                put("requested_by", p.str("requested_by"))
                put("created_at", stamp(now - minutes(p)))
                put("ai_disclosure", p["ai_disclosure"] == JsonPrimitive(true))
                put("revision", 1)
            }
        }
        return s
    }

    private fun minutes(o: JsonObject): Long = (o.int("ago_min") ?: 0) * 60_000L

    private fun size(asset: String): Long = assets.open(asset)?.use { it.readBytes().size.toLong() } ?: 0L

    /** A media file's row, as files_api.py:browse_folder lists it with fields=media. */
    private fun mediaRow(m: JsonObject, id: Int, at: Long, prompt: String? = null, model: String? = null, folder: String? = null): JsonObject {
        val file = m.str("file") ?: ""
        val dir = folder ?: m.str("folder") ?: if (file.endsWith(".mp4")) "/Videos" else "/Images"
        val kind = m.str("media") ?: if (file.endsWith(".mp4")) "video" else "image"
        val name = if (prompt == null) file else "demo-$id.${file.substringAfterLast('.')}"
        return buildJsonObject {
            put("id", id)
            put("filename", name)
            put("path", "$dir/$name")
            put("folder", dir)
            put("type", file.substringAfterLast('.', ""))
            put("size", size("media/$file"))
            put("index_status", "INDEXED")
            put("uploaded_at", stamp(at))
            put("updated_at", stamp(at))
            put("media", kind)
            put("prompt", prompt ?: m.str("prompt"))
            put("model", model ?: m.str("model"))
            m.int("width")?.let { put("width", it) }
            m.int("height")?.let { put("height", it) }
            m.num("duration_s")?.let { put("duration_s", it) }
            put("asset", "media/$file")
            put("thumb", "media/${file.substringBeforeLast('.')}.thumb.jpg")
        }
    }

    /** One saved message, as enhanced_chat_api.py:get_chat_history returns it. */
    private fun message(session: String, index: Int, role: String, content: String, at: Long, image: Int? = null) = buildJsonObject {
        put("id", "$session-$index")
        put("message_id", index.toLong() + 1)
        put("role", role)
        put("content", content)
        put("timestamp", stamp(at))
        image?.let { id ->
            put("generatedImages", buildJsonArray { add(buildJsonObject { put("url", "/api/files/document/$id/download") }) })
        }
    }

    /** Times as a current machine sends them: ISO 8601 with the offset (here UTC, "Z"). */
    private fun stamp(ms: Long): String =
        LocalDateTime.ofInstant(Instant.ofEpochMilli(ms), ZoneOffset.UTC).truncatedTo(ChronoUnit.SECONDS).toString()
            .let { if (it.length == 16) "$it:00Z" else "${it}Z" }

    // ------------------------------------------------------------- answering

    private fun answer(request: Request): Response {
        answered++
        val reply = try {
            route(request)
        } catch (e: Exception) {
            Reply(500, errorBody("The demo could not answer: ${e.message}"))
        }
        val b = Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(reply.code).message(if (reply.code < 400) "OK" else "Demo")
        if (reply.bytes != null) {
            return ranged(request, b, reply.bytes, reply.type)
        }
        return b.header("Content-Type", "application/json").body((reply.json ?: JsonObject(emptyMap())).toString().toResponseBody(JSON)).build()
    }

    /** Media3 seeks with Range; the whole file is in memory, so any range is a slice of it. */
    private fun ranged(request: Request, b: Response.Builder, bytes: ByteArray, type: String): Response {
        b.header("Accept-Ranges", "bytes").header("Content-Type", type)
        val range = request.header("Range")?.let { Regex("""bytes=(\d*)-(\d*)""").find(it) }
        if (range == null) return b.header("Content-Length", bytes.size.toString()).body(bytes.toResponseBody(type.toMediaType())).build()
        val (from, to) = range.destructured
        val start = from.toIntOrNull() ?: (bytes.size - (to.toIntOrNull() ?: 0)).coerceAtLeast(0)
        val end = if (from.isEmpty()) bytes.size - 1 else (to.toIntOrNull() ?: (bytes.size - 1)).coerceAtMost(bytes.size - 1)
        if (start > end || start >= bytes.size) {
            return b.code(416).header("Content-Range", "bytes */${bytes.size}").body(ByteArray(0).toResponseBody(type.toMediaType())).build()
        }
        return b.code(206).header("Content-Range", "bytes $start-$end/${bytes.size}").header("Content-Length", (end - start + 1).toString())
            .body(bytes.copyOfRange(start, end + 1).toResponseBody(type.toMediaType())).build()
    }

    private class Reply(val code: Int, val json: JsonElement? = null, val bytes: ByteArray? = null, val type: String = "application/octet-stream")

    private fun ok(json: JsonElement) = Reply(200, json)
    private fun data(json: JsonElement, message: String? = null) = Reply(200, buildJsonObject {
        put("success", true)
        message?.let { put("message", it) }
        put("data", json)
    })
    private fun errorBody(text: String) = buildJsonObject { put("error", text); put("code", "demo") }
    private fun refuse(text: String? = null) = Reply(400, errorBody(text ?: state().messages.str("not_in_demo") ?: "Not in the demo."))
    private val done = buildJsonObject { put("success", true) }

    private fun route(request: Request): Reply {
        val s = state()
        val path = request.url.encodedPath.trim('/').removePrefix("api/")
        val q = { name: String -> request.url.queryParameter(name) }
        val parts = path.split('/')
        val method = request.method
        val body: JsonObject by lazy { readBody(request) }
        if (!request.url.encodedPath.startsWith("/api/") && !request.url.encodedPath.startsWith("/socket.io")) return refuse(s.messages.str("web"))
        if (path.startsWith("socket.io") || request.url.encodedPath.startsWith("/socket.io")) return Reply(503, errorBody("The demo has no socket."))

        if (method == "GET") return when {
            path == "version" -> ok(buildJsonObject { put("version", s.machine.str("version")); put("name", "Guaardvark") })
            path == "auth/status" -> ok(buildJsonObject {
                put("key_required", false); put("this_machine", false); put("key_ok", false); put("can_run_protected", true)
                put("tool_endpoints_protected", true); put("machine", s.machine.str("name")); put("network_access", true); put("on_local_network", true)
                put("protected", JsonArray(emptyList()))
            })
            path == "gpu/memory/status" -> ok(gpu(s))
            path == "meta/metrics" -> ok(metrics(s))
            path == "health" || path.startsWith("health/") -> ok(buildJsonObject { put("status", "ok") })
            path == "voice/system-status" -> ok(buildJsonObject {
                put("status", "success")
                put("system_status", buildJsonObject {
                    put("cpu_percent", 12.0); put("memory_percent", 41.0); put("memory_available_gb", 37.6)
                    put("disk_percent", 58.0); put("disk_free_gb", 782.0); put("active_processes", 0); put("system_overloaded", false)
                })
            })
            path == "jobs" || path == "jobs/" -> jobs(s, q("kind"), q("status"), history = false)
            path == "jobs/history" -> jobs(s, q("kind"), null, history = true)
            parts[0] == "jobs" && parts.size >= 2 -> {
                val id = path.removePrefix("jobs/")
                allJobs(s).firstOrNull { it.str("id") == id }?.let(::ok) ?: Reply(404, errorBody("No such job in the demo."))
            }
            path == "docs" || path == "docs/" -> ok(buildJsonObject { put("documents", JsonArray(emptyList())); put("total", 0); put("pages", 0) })
            path == "files/browse" -> data(browse(s, request))
            path == "files/thumbnail" -> file(s, q("document_id")?.toIntOrNull(), thumb = true)
            parts.size == 4 && path.startsWith("files/document/") && parts[3] == "download" -> file(s, parts[2].toIntOrNull(), thumb = false)
            parts.size == 3 && path.startsWith("files/document/") ->
                row(s, parts[2].toIntOrNull())?.let { data(public(it)) } ?: Reply(404, errorBody("No such file in the demo."))
            path == "projects" || path == "clients" -> ok(JsonArray(emptyList()))
            path == "enhanced-chat/sessions" -> ok(sessions(s))
            parts.size == 3 && parts[0] == "enhanced-chat" && parts[2] == "history" -> ok(history(s, parts[1]))
            path == "chat/config" -> data(buildJsonObject { put("attachment_max_bytes", 20L * 1024 * 1024) })
            path == "model/list" -> data(buildJsonObject {
                put("models", JsonArray(s.machine.arrText("chat_models").map { buildJsonObject { put("name", it) } }))
                put("ollama_offline", false)
            })
            path == "model" || path == "model/" -> data(buildJsonObject { put("model", s.machine.str("chat_model")) })
            path == "chat/pending-approvals" -> ok(buildJsonObject { put("pending", JsonArray(emptyList())) })
            parts.size == 3 && parts[0] == "chat-sessions" && parts[2] == "mode" -> ok(planMode(s))
            path == "connections" -> ok(buildJsonObject { put("connections", JsonArray(s.seed.arr("connections"))) })
            path == "connections/publishes" -> ok(buildJsonObject {
                put("publishes", JsonArray(synchronized(lock) { s.publishes.filter { q("status") == null || it.str("status") == q("status") } }))
            })
            path == "social-outreach/queue" -> ok(JsonArray(emptyList()))
            path == "settings/inbound_guard/scans" -> data(buildJsonObject { put("scans", JsonArray(emptyList())) })
            path == "settings/chat_tools_always_approved" -> data(buildJsonObject { put("tools", JsonArray(emptyList())) })
            path == "agent-control/status" -> ok(buildJsonObject { put("success", true); put("status", buildJsonObject { put("active", false) }) })
            path == "agent-control/learn/status" -> ok(buildJsonObject { put("learning", false) })
            path == "agent-control/learn/demonstrations" -> ok(buildJsonObject { put("demonstrations", JsonArray(emptyList())) })
            path == "batch-image/models" -> data(imageModels())
            path == "batch-image/presets" -> data(buildJsonObject {
                put("presets", JsonObject(emptyMap()))
                put("styles", JsonArray(listOf("realistic", "artistic", "illustration").map(::JsonPrimitive)))
                put("default_style", "realistic")
            })
            parts.size == 3 && path.startsWith("batch-image/status/") -> imageStatus(s, parts[2])
            path == "batch-video/models" -> data(videoModels())
            path == "batch-video/queue" -> data(videoQueue(s))
            parts.size == 3 && path.startsWith("batch-video/status/") -> videoStatus(s, parts[2])
            path == "audio-foundry/models" -> ok(buildJsonObject {
                put("success", true)
                put("plugin", buildJsonObject { put("running", true); put("enabled", true); put("status", "running") })
                put("models", buildJsonArray {
                    add(buildJsonObject { put("id", "ace-step"); put("name", "ACE-Step"); put("group", "music"); put("installed", true) })
                })
            })
            path == "audio-foundry/voices" -> ok(JsonObject(emptyMap()))
            path == "upscaling/models" -> data(buildJsonObject { put("downloaded", JsonArray(emptyList())); put("available", JsonArray(emptyList())) })
            path == "plugins" -> data(plugins())
            path == "production" -> ok(buildJsonObject { put("productions", JsonArray(emptyList())) })
            path == "music-video" -> ok(buildJsonObject { put("music_videos", JsonArray(emptyList())) })
            path == "swarm/status" -> data(buildJsonObject { put("swarms", JsonArray(emptyList())); put("count", 0) })
            path == "training/jobs" -> data(JsonArray(emptyList()))
            path == "voice/status" -> ok(buildJsonObject {
                put("status", "unavailable"); put("speech_recognition", false); put("text_to_speech", false)
                put("error", s.messages.str("voice"))
            })
            path == "voice/voices" -> ok(buildJsonObject { put("voices", JsonArray(emptyList())) })
            path == "voice/speech-model" -> data(JsonObject(emptyMap()))
            // No notes yet, as the machine says it before the first save.
            path == "state/sticky-notes" -> Reply(200, JsonNull)
            else -> Reply(404, errorBody(s.messages.str("not_in_demo") ?: ""))
        }

        return when {
            path == "chat/unified" && method == "POST" -> send(s, body)
            parts.size == 4 && path.startsWith("chat/unified/") && parts[3] == "abort" -> abort(parts[2])
            path == "agent-control/kill" || path == "gpu/memory/intent" || path == "model/set" -> ok(done)
            method == "DELETE" && parts.size == 3 && path.startsWith("enhanced-chat/sessions/") -> {
                synchronized(lock) { s.sessions.remove(parts[2]) }
                ok(done)
            }
            method == "PATCH" && parts[0] == "chat-sessions" -> ok(planMode(s))
            path == "batch-image/validate-settings" -> data(buildJsonObject { put("is_valid", true) })
            // A photo for a sample video: only its id is needed, so nothing of it is read or kept.
            path == "files/upload" -> data(buildJsonObject { put("id", synchronized(lock) { s.nextId++ }); put("filename", "photo.jpg") })
            path == "batch-image/generate/prompts" -> startRender(s, "image", (body["prompts"] as? JsonArray)?.firstOrNull().text() ?: "")
            path == "batch-video/generate/text" -> startRender(s, "video", (body["prompts"] as? JsonArray)?.firstOrNull().text() ?: "")
            path == "batch-video/generate/image" -> startRender(s, "video", body.str("prompt")?.ifBlank { null } ?: "A clip from your picture")
            parts.size == 3 && path.startsWith("batch-image/cancel/") -> cancel(s, parts[2])
            parts.size == 4 && path.startsWith("batch-video/batch/") && parts[3] == "cancel" -> cancel(s, parts[2])
            parts[0] == "jobs" && parts.last() == "cancel" -> {
                val jobId = path.removePrefix("jobs/").removeSuffix("/cancel")
                val r = synchronized(lock) { s.renders.firstOrNull { it.jobId == jobId } }
                if (r != null) cancel(s, r.id)
                ok(buildJsonObject { put("id", jobId); put("cancelled", r != null); if (r == null) put("reason", "This job has already finished.") })
            }
            parts.size == 4 && path.startsWith("connections/publishes/") -> decide(s, parts[2].toIntOrNull(), parts[3])
            path == "settings/chat_tools_always_approved" -> data(buildJsonObject { put("tools", JsonArray(emptyList())) })
            method == "DELETE" && parts.size == 3 && path.startsWith("files/document/") -> {
                synchronized(lock) { s.files.removeAll { it.int("id") == parts[2].toIntOrNull() } }
                data(JsonObject(emptyMap()))
            }
            path.startsWith("audio-foundry/") -> refuse(s.messages.str("sound"))
            path.startsWith("voice/") -> refuse(s.messages.str("voice"))
            else -> refuse()
        }
    }

    private fun readBody(request: Request): JsonObject {
        val b = request.body ?: return JsonObject(emptyMap())
        if (b.contentType()?.subtype != "json") return JsonObject(emptyMap())
        val text = Buffer().also { b.writeTo(it) }.readUtf8()
        return runCatching { GxJson.parseToJsonElement(text).jsonObject }.getOrDefault(JsonObject(emptyMap()))
    }

    // ---------------------------------------------------------------- system

    /** Numbers that move a little, so the meters look alive; busier while a sample render runs. */
    private fun load(s: State): Double {
        val busy = synchronized(lock) { s.renders.any { status(it) == "running" } }
        val wobble = ((clock() / 1000) % 7) - 3
        return (if (busy) 92.0 else 6.0) + wobble
    }

    private fun gpu(s: State): JsonObject {
        val total = s.machine.num("vram_total_mb") ?: 24564.0
        val used = (s.machine.num("vram_used_mb") ?: 9870.0) + if (load(s) > 50) 8200 else 0
        return buildJsonObject {
            put("vram", buildJsonObject {
                put("total_mb", total); put("used_mb", used); put("free_mb", total - used)
                put("gpu_name", s.machine.str("gpu_name")); put("utilization_percent", load(s)); put("queried", true)
            })
            put("models", buildJsonArray { add(buildJsonObject { put("name", s.machine.str("chat_model")) }) })
        }
    }

    private fun metrics(s: State): JsonObject {
        val vram = gpu(s).obj("vram")
        val total = (vram.num("total_mb") ?: 0.0) / 1024
        val used = (vram.num("used_mb") ?: 0.0) / 1024
        val l = load(s)
        return buildJsonObject {
            put("cpu_percent", 9.0 + l / 8); put("cpu_temp", 44.0 + l / 10); put("cpu_mem", 41.0)
            put("cpu_mem_used_gb", 26.2); put("cpu_mem_total_gb", 64.0)
            put("gpu_percent", l); put("gpu_temp", 41.0 + l / 3); put("gpu_mem", used / total * 100)
            put("gpu_mem_used_gb", used); put("gpu_mem_total_gb", total); put("gpu_tools_available", true)
        }
    }

    private fun plugins() = buildJsonObject {
        val rows = listOf(
            Triple("ollama", "Ollama", "Runs the chat models"),
            Triple("comfyui", "ComfyUI", "Renders images and video"),
            Triple("audio_foundry", "Audio Foundry", "Music, sound effects and speech"),
        )
        put("plugins", JsonArray(rows.map { (id, name, about) ->
            buildJsonObject {
                put("id", id); put("name", name); put("description", about); put("type", "service")
                put("enabled", true); put("status", "running"); put("running", true)
            }
        }))
        put("count", rows.size)
    }

    private fun planMode(s: State) = buildJsonObject {
        put("success", true); put("mode", "chat"); put("plan_mode", false); put("plan_mode_available", false)
        put("plan_mode_reason", s.messages.str("not_in_demo"))
    }

    // ---------------------------------------------------------------- library

    private fun row(s: State, id: Int?): JsonObject? = synchronized(lock) { s.files.firstOrNull { it.int("id") == id } }

    /** The row without the demo's own bookkeeping keys. */
    private fun public(row: JsonObject) = JsonObject(row - "asset" - "thumb" - "folder")

    private fun file(s: State, id: Int?, thumb: Boolean): Reply {
        val r = row(s, id) ?: return Reply(404, errorBody("No such file in the demo."))
        val asset = (if (thumb) r.str("thumb") else r.str("asset")) ?: return Reply(404, errorBody("This file has no preview."))
        val bytes = assets.open(asset)?.use { it.readBytes() } ?: return Reply(404, errorBody("This file has no preview."))
        return Reply(200, bytes = bytes, type = mime(asset))
    }

    private fun mime(name: String) = when (name.substringAfterLast('.').lowercase()) {
        "jpg", "jpeg" -> "image/jpeg"
        "png" -> "image/png"
        "mp4" -> "video/mp4"
        "md" -> "text/markdown"
        "csv" -> "text/csv"
        "txt" -> "text/plain"
        else -> "application/octet-stream"
    }

    /** files_api.py:browse_folder: one folder's folders and files, or every file below it with recursive. */
    private fun browse(s: State, request: Request): JsonObject {
        val q = { name: String -> request.url.queryParameter(name) }
        val path = (q("path") ?: "/").let { if (it.length > 1) it.trimEnd('/') else it }
        val recursive = q("recursive") == "1" || q("recursive") == "true"
        val kinds = q("kinds")?.split(',')?.filter { it.isNotBlank() }
        val text = q("q")?.trim()?.lowercase().orEmpty()
        val all = synchronized(lock) { s.files.toList() }
        val under = { f: JsonObject -> path == "/" || f.str("folder") == path || f.str("folder").orEmpty().startsWith("$path/") }
        var files = all.filter { f -> if (recursive) under(f) else f.str("folder") == path }
        if (q("media_only") == "1" || q("media_only") == "true") files = files.filter { it.str("media") != "other" }
        if (kinds != null) files = files.filter { it.str("media") in kinds }
        if (text.isNotEmpty()) files = files.filter { f -> listOf("filename", "prompt").any { f.str(it).orEmpty().lowercase().contains(text) } }
        files = files.sortedByDescending { it.str("uploaded_at") }
        if (q("sort_dir") == "asc") files = files.reversed()
        val total = files.size
        val offset = q("offset")?.toIntOrNull() ?: 0
        val limit = q("limit")?.toIntOrNull() ?: total
        val page = files.drop(offset).take(limit)
        val folders = if (recursive || path != "/") emptyList() else all.mapNotNull { it.str("folder") }.filter { it != "/" }.map { "/" + it.trimStart('/').substringBefore('/') }.distinct().sorted()
        return buildJsonObject {
            put("path", path)
            put("folders", JsonArray(folders.mapIndexed { i, f ->
                val inside = all.filter { it.str("folder") == f || it.str("folder").orEmpty().startsWith("$f/") }
                buildJsonObject {
                    put("id", 9000 + i); put("name", f.trimStart('/')); put("path", f)
                    put("document_count", inside.size); put("indexed_document_count", inside.size)
                    put("updated_at", inside.maxOfOrNull { it.str("updated_at").orEmpty() })
                }
            }))
            put("documents", JsonArray(page.map(::public)))
            put("breadcrumbs", buildJsonArray {
                if (path != "/") add(buildJsonObject { put("name", path.trimStart('/')); put("path", path) })
            })
            put("total_folders", folders.size)
            put("total_documents", total)
            put("offset", offset)
            put("limit", limit)
            put("has_more", offset + page.size < total)
        }
    }

    // ------------------------------------------------------------------- chat

    private fun sessions(s: State): JsonObject = synchronized(lock) {
        val rows = s.sessions.values.sortedByDescending { it.lastAt }.map { c ->
            buildJsonObject {
                put("session_id", c.id); put("mode", "chat")
                put("created_at", stamp(c.createdAt)); put("last_activity", stamp(c.lastAt))
                put("message_count", c.messages.size)
                put("preview", c.messages.firstOrNull { it.str("role") == "user" }?.str("content").orEmpty().take(120))
                put("response_preview", c.messages.lastOrNull { it.str("role") == "assistant" }?.str("content").orEmpty().take(120))
            }
        }
        buildJsonObject { put("sessions", JsonArray(rows)); put("total", rows.size) }
    }

    private fun history(s: State, id: String): JsonObject = synchronized(lock) {
        val m = s.sessions[id]?.messages.orEmpty()
        buildJsonObject { put("messages", JsonArray(m.toList())); put("has_more", false); put("total_count", m.size) }
    }

    /** unified_chat_api.py:unified_chat: the answer is the acknowledgement; the reply follows as socket events. */
    private fun send(s: State, body: JsonObject): Reply {
        val sid = body.str("session_id") ?: return refuse("session_id is required")
        val text = body.str("message").orEmpty()
        val rid = "demo-${clock()}-${text.length}"
        val now = clock()
        val reply = s.seed.obj("replies").let { r ->
            val wantsPicture = Regex("""\b(image|picture|photo|draw|video|clip|render)\b""", RegexOption.IGNORE_CASE).containsMatchIn(text)
            (if (wantsPicture) r.str("image") else null) ?: r.str("default") ?: ""
        }
        synchronized(lock) {
            val c = s.sessions.getOrPut(sid) { Session(sid, now, now) }
            c.messages += message(sid, c.messages.size, "user", text, now)
            c.lastAt = now
            replies.remove(sid)?.cancel()
            replies[sid] = scope.launch { stream(s, sid, rid, reply) }
        }
        return ok(buildJsonObject { put("success", true); put("request_id", rid); put("session_id", sid) })
    }

    private suspend fun stream(s: State, sid: String, rid: String, reply: String) {
        emit("chat:thinking", JSONObject().put("session_id", sid).put("status", "Thinking"))
        delay(pace.thinkMs)
        // Words with the spacing that followed them, so the pieces join back into the reply.
        for (piece in Regex("""\S+\s*""").findAll(reply)) {
            emit("chat:token", JSONObject().put("session_id", sid).put("content", piece.value))
            delay(pace.wordMs)
        }
        val now = clock()
        val index = synchronized(lock) {
            val c = s.sessions[sid] ?: return
            c.messages += message(sid, c.messages.size, "assistant", reply, now)
            c.lastAt = now
            c.messages.size
        }
        emit("chat:complete", JSONObject().put("session_id", sid).put("request_id", rid).put("response", reply).put("success", true))
        emit("chat:message_saved", JSONObject().put("session_id", sid).put("request_id", rid).put("message_id", index).put("role", "assistant"))
    }

    private fun abort(sid: String): Reply {
        synchronized(lock) { replies.remove(sid) }?.cancel()
        emit("chat:aborted", JSONObject().put("session_id", sid))
        return ok(done)
    }

    private fun emit(name: String, payload: JSONObject) {
        _events.tryEmit(DemoEvent(name, payload))
    }

    // ---------------------------------------------------------------- renders

    private fun imageModels() = buildJsonObject {
        put("models", buildJsonArray {
            add(buildJsonObject { put("id", "z-image-turbo"); put("label", "Z-Image Turbo"); put("recommended", true); put("is_downloaded", true) })
            add(buildJsonObject { put("id", "qwen-image"); put("label", "Qwen-Image"); put("is_downloaded", true) })
        })
        put("unavailable_models", JsonArray(emptyList()))
        put("default_model", "auto")
        put("auto_model", "z-image-turbo")
    }

    private fun videoModels() = buildJsonObject {
        put("models", buildJsonArray {
            add(buildJsonObject {
                put("id", "wan22-5b"); put("name", "Wan 2.2 5B"); put("type", "video")
                put("is_downloaded", true); put("is_ready", true); put("active", true)
                put("capabilities", buildJsonObject {
                    put("modes", JsonArray(listOf("t2v", "i2v").map(::JsonPrimitive)))
                    put("supports_t2v", true); put("supports_i2v", true)
                })
            })
        })
        put("active_t2v", "wan22-5b")
        put("active_i2v", "wan22-5b")
    }

    private fun startRender(s: State, kind: String, prompt: String): Reply {
        val now = clock()
        val r = synchronized(lock) {
            val n = s.nextId++
            val id = if (kind == "image") "ImageBatch_demo_$n" else "VideoBatch_demo_$n"
            Render(id, if (kind == "image") "unified:$id" else "video_gen:$id", kind, prompt.ifBlank { "Sample $kind" }, now,
                if (kind == "image") pace.imageRenderMs else pace.videoRenderMs).also { s.renders += it }
        }
        scope.launch {
            emit("job:event", JSONObject(job(s, r).toString()))
            while (status(r) == "running") {
                delay(pace.progressEveryMs.coerceAtLeast(1))
                emit("job:event", JSONObject(job(s, r).toString()))
            }
        }
        val answer = buildJsonObject {
            put("batch_id", r.id)
            put("status", "queued")
            if (kind == "image") put("prompt_count", 1)
        }
        return Reply(201, buildJsonObject { put("success", true); put("data", answer) })
    }

    private fun status(r: Render): String = when {
        r.cancelledAt != null -> "cancelled"
        clock() - r.startedAt >= r.durationMs -> "completed"
        else -> "running"
    }

    private fun percent(r: Render): Int = when (status(r)) {
        "completed" -> 100
        else -> (((r.cancelledAt ?: clock()) - r.startedAt) * 100 / r.durationMs.coerceAtLeast(1)).toInt().coerceIn(0, 99)
    }

    /** A finished sample render lands in the library once, newest first, like a real one. */
    private fun deliver(s: State, r: Render): Int? = synchronized(lock) {
        if (r.delivered || status(r) != "completed") return null
        r.delivered = true
        val pool = s.seed.obj("results").arr(r.kind)
        if (pool.isEmpty()) return null
        val sample = pool[s.nextResult++ % pool.size]
        val id = s.nextId++
        s.files += mediaRow(sample, id, r.startedAt + r.durationMs, prompt = r.label, model = s.messages.str("result_model"),
            folder = "${if (r.kind == "image") "/Images" else "/Videos"}/${r.id}")
        id
    }

    private fun job(s: State, r: Render): JsonObject {
        deliver(s, r)
        val st = status(r)
        val end = r.cancelledAt ?: (r.startedAt + r.durationMs)
        return buildJsonObject {
            put("id", r.jobId); put("kind", r.jobId.substringBefore(':')); put("status", st); put("label", r.label)
            put("native_id", r.id); put("progress", percent(r) / 100.0); put("started_at", stamp(r.startedAt))
            if (st != "running") { put("finished_at", stamp(end)); put("duration_s", (end - r.startedAt) / 1000.0) }
            put("cancellable", st == "running")
        }
    }

    private fun allJobs(s: State): List<JsonObject> {
        val renders = synchronized(lock) { s.renders.toList() }.map { job(s, it) }
        return (renders + synchronized(lock) { s.jobs.toList() }).sortedByDescending { it.str("finished_at") ?: it.str("started_at") }
    }

    private fun jobs(s: State, kind: String?, status: String?, history: Boolean): Reply {
        val kinds = kind?.split(',')?.filter { it.isNotBlank() }
        val statuses = status?.split(',')?.filter { it.isNotBlank() }
        val rows = allJobs(s).filter { j ->
            (kinds == null || j.str("kind") in kinds) && (statuses == null || j.str("status") in statuses) &&
                (!history || j.str("status") != "running")
        }
        return ok(buildJsonObject { put(if (history) "history" else "jobs", JsonArray(rows)); put("total", rows.size) })
    }

    private fun find(s: State, id: String): Render? = synchronized(lock) { s.renders.firstOrNull { it.id == id } }

    private fun imageStatus(s: State, id: String): Reply {
        val r = find(s, id) ?: return Reply(404, errorBody("No such batch in the demo."))
        deliver(s, r)
        val st = status(r)
        return data(buildJsonObject {
            put("batch_id", id); put("status", st); put("total_images", 1)
            put("completed_images", if (st == "completed") 1 else 0); put("failed_images", 0)
            put("progress_percentage", percent(r)); put("display_name", r.label)
        })
    }

    private fun videoStatus(s: State, id: String): Reply {
        val r = find(s, id) ?: return Reply(404, errorBody("No such batch in the demo."))
        deliver(s, r)
        val st = status(r)
        return data(buildJsonObject {
            put("batch_id", id); put("status", st)
            put("stage", if (st == "running") (if (percent(r) < 15) "Loading the model" else "Rendering frames") else null)
            put("progress_pct", percent(r).toDouble()); put("total_videos", 1)
            put("completed_videos", if (st == "completed") 1 else 0); put("failed_videos", 0)
        })
    }

    private fun videoQueue(s: State): JsonObject {
        val running = synchronized(lock) { s.renders.filter { it.kind == "video" && status(it) == "running" } }
        return buildJsonObject {
            put("queue", JsonArray(running.mapIndexed { i, r ->
                buildJsonObject {
                    put("position", i); put("batch_id", r.id); put("status", "running"); put("progress_pct", percent(r).toDouble())
                    put("total_videos", 1); put("completed_videos", 0); put("is_running", i == 0)
                }
            }))
        }
    }

    private fun cancel(s: State, id: String): Reply {
        val r = find(s, id)
        if (r != null) {
            synchronized(lock) { if (status(r) == "running") r.cancelledAt = clock() }
            emit("job:event", JSONObject(job(s, r).toString()))
        }
        return data(JsonObject(emptyMap()))
    }

    // -------------------------------------------------------------- approvals

    private fun decide(s: State, id: Int?, action: String): Reply = synchronized(lock) {
        val i = s.publishes.indexOfFirst { it.int("id") == id }
        if (i < 0) return Reply(404, errorBody("No such request in the demo."))
        val to = when (action) {
            // Approved in the demo means "would be posted": nothing is ever sent.
            "approve" -> "approved"
            "reject" -> "rejected"
            "cancel" -> "cancelled"
            else -> return refuse()
        }
        s.publishes[i] = JsonObject(s.publishes[i] + ("status" to JsonPrimitive(to)))
        ok(buildJsonObject { put("success", true); put("publish", s.publishes[i]) })
    }

    private companion object {
        val JSON = "application/json".toMediaType()

        fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.takeUnless { it is JsonNull }?.contentOrNull
        fun JsonObject.int(k: String): Int? = (this[k] as? JsonPrimitive)?.intOrNull
        fun JsonObject.num(k: String): Double? = (this[k] as? JsonPrimitive)?.doubleOrNull
        fun JsonObject.obj(k: String): JsonObject = this[k] as? JsonObject ?: JsonObject(emptyMap())
        fun JsonObject.arr(k: String): List<JsonObject> = (this[k] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()
        fun JsonObject.arrText(k: String): List<String> = (this[k] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
        fun JsonElement?.text(): String? = (this as? JsonPrimitive)?.contentOrNull
    }
}
