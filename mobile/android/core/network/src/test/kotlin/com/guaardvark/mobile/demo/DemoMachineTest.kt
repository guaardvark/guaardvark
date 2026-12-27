package com.guaardvark.mobile.demo

import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxSocket
import com.guaardvark.mobile.net.RevisionBody
import com.guaardvark.mobile.net.SendBody
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.net.downloadPath
import com.guaardvark.mobile.net.imageRequest
import com.guaardvark.mobile.net.ImageOptions
import com.guaardvark.mobile.net.probe
import com.guaardvark.mobile.net.thumbnailPath
import com.guaardvark.mobile.net.videoRequest
import com.guaardvark.mobile.net.VideoOptions
import com.guaardvark.mobile.net.UploadTarget
import com.guaardvark.mobile.net.uploadFile
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.takeWhile
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.Request
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class DemoMachineTest {
    /** The app's bundled demo folder, read straight from the source tree. */
    private val bundled = File("../../app/src/main/assets/demo")
    private val assets = DemoAssets { path -> File(bundled, path).takeIf { it.isFile }?.inputStream() }

    private var now = 1_800_000_000_000L
    private val machine = DemoMachine(assets, clock = { now }, pace = DemoPace(0, 0, 5_000, 8_000, 1))
    private val client = GxClient(Demo.address, { null }, demo = machine)

    @Test
    fun aDemoClientHasNoWayToTheNetwork() {
        assertSame(NoNetwork.dns, client.http.dns)
        assertSame(NoNetwork.sockets, client.http.socketFactory)
        assertSame(machine.interceptor, client.http.interceptors.first())
        assertSame(machine.interceptor, client.httpOnce.interceptors.first())
        assertThrows(DemoHasNoNetworkException::class.java) { NoNetwork.sockets.createSocket() }
        assertThrows(DemoHasNoNetworkException::class.java) { NoNetwork.dns.lookup("guaardvark.com") }
    }

    @Test
    fun aRequestToAnyHostIsAnsweredOnThePhone() {
        // A public address and a name: either would need a lookup or a socket, and both would throw.
        for (url in listOf("http://203.0.113.9/api/version", "https://guaardvark.com/anything", "http://127.0.0.1:5173/chat")) {
            client.http.newCall(Request.Builder().url(url).build()).execute().use { r ->
                assertTrue(url, r.code in listOf(200, 400, 404))
            }
        }
        assertEquals(3, machine.answered)
    }

    @Test
    fun theProbeFindsAMachine() = runBlocking {
        val r = probe(client)
        assertTrue(r.reachable)
        assertEquals("Demo machine", r.auth?.machine)
        assertEquals(false, r.auth?.keyRequired)
        assertNotNull(r.gpu?.vram?.gpuName)
        assertEquals(null, r.error)
    }

    @Test
    fun everyMainScreenHasContent(): Unit = runBlocking {
        val media = client.on(client.library, "browse") { browse(recursive = "1", mediaOnly = "1", sortBy = "date", sortDir = "desc", limit = 30) }.data!!
        assertTrue(media.documents.size >= 8)
        assertTrue(media.documents.any { it.media == "video" })
        assertTrue(media.documents.all { !it.prompt.isNullOrBlank() && it.uploadedAt != null })
        // Newest first, as the feed and the grid ask.
        assertEquals(media.documents.map { it.uploadedAt }.sortedByDescending { it }, media.documents.map { it.uploadedAt })

        val root = client.on(client.library, "browse") { browse("/") }.data!!
        assertEquals(listOf("Documents", "Images", "Videos"), root.folders.map { it.name })
        val docs = client.on(client.library, "browse") { browse("/Documents") }.data!!
        assertEquals(3, docs.documents.size)

        val sessions = client.on(client.chat, "sessions") { sessions() }.sessions
        assertEquals(3, sessions.size)
        for (c in sessions) {
            val h = client.on(client.chat, "history") { history(c.sessionId) }
            assertTrue(h.messages.size >= 2)
        }
        assertTrue(client.on(client.ops, "jobs") { jobs() }.jobs.isNotEmpty())
        assertTrue(client.on(client.ops, "history") { history("video_gen") }.history.all { it.kind == "video_gen" })
        assertEquals(1, client.on(client.approvals, "publishes") { publishes("awaiting_approval") }.publishes.size)
        assertEquals(1, client.on(client.approvals, "connections") { connections() }.connections.size)
        assertTrue(client.on(client.approvals, "queue") { outreachQueue() }.isEmpty())
        val m = client.on(client.ops, "metrics") { metrics() }
        assertTrue(m.gpuPercent!! in 0.0..100.0 && m.gpuMemTotalGb!! > m.gpuMemUsedGb!!)
        assertTrue(client.on(client.create, "models") { imageModels() }.data!!.models.isNotEmpty())
        assertTrue(client.on(client.create, "models") { videoModels() }.data!!.models.single().isReady)
        assertEquals(3, client.on(client.plugins, "plugins") { list() }.data!!.plugins.size)
        assertFalse(client.on(client.voice, "status") { status() }.speechRecognition)
        assertTrue(client.on(client.voice, "status") { status() }.error!!.contains("own machine"))
        assertTrue(client.on(client.chat, "models") { models() }.data!!.models.isNotEmpty())
    }

    @Test
    fun everyListedFileHasItsBytes(): Unit = runBlocking {
        val all = client.on(client.library, "browse") { browse(recursive = "1") }.data!!.documents
        for (f in all) {
            val id = f.intId!!
            client.http.newCall(Request.Builder().url(client.resolve(downloadPath(id))).build()).execute().use { r ->
                assertEquals(f.filename, 200, r.code)
                assertEquals(f.filename, f.size, r.body.bytes().size.toLong())
            }
            if (f.media != "other") client.http.newCall(Request.Builder().url(client.resolve(thumbnailPath(f))).build()).execute().use { r ->
                assertEquals(f.filename, 200, r.code)
                assertEquals("image/jpeg", r.header("Content-Type")?.substringBefore(';'))
            }
        }
    }

    @Test
    fun aVideoCanBeReadInRanges() {
        val url = client.resolve(downloadPath(102))
        client.http.newCall(Request.Builder().url(url).header("Range", "bytes=100-199").build()).execute().use { r ->
            assertEquals(206, r.code)
            assertEquals(100, r.body.bytes().size)
            assertTrue(r.header("Content-Range")!!.startsWith("bytes 100-199/"))
        }
        client.http.newCall(Request.Builder().url(url).header("Range", "bytes=1000-").build()).execute().use { r ->
            assertEquals(206, r.code)
        }
    }

    @Test
    fun aMessageGetsAStreamedReplyThatSaysItIsTheDemo(): Unit = runBlocking {
        val socket = GxSocket(client)
        socket.connect()
        assertEquals(SocketState.Connected, socket.state.value)
        val tokens = async { withTimeout(5_000) { socket.on("chat:token").takeWhile { (it as JSONObject).optString("content") != "made." }.toList() } }
        val complete = async { withTimeout(5_000) { socket.on("chat:complete").first() as JSONObject } }
        kotlinx.coroutines.yield()
        val ack = client.on(client.chat, "send") { send(SendBody("new-chat", "Hello there")) }
        assertTrue(ack.success)
        val done = complete.await()
        assertEquals(ack.requestId, done.getString("request_id"))
        val reply = done.getString("response")
        assertTrue(reply.contains("This is the demo"))
        assertTrue(tokens.await().size > 20)
        val history = client.on(client.chat, "history") { history("new-chat") }.messages
        assertEquals(listOf("user", "assistant"), history.map { it.role })
        assertEquals(reply, history.last().content)
        assertEquals("new-chat", client.on(client.chat, "sessions") { sessions() }.sessions.first().sessionId)
    }

    @Test
    fun aPhotoStartsASampleVideoWithoutBeingRead(): Unit = runBlocking {
        val photo = client.uploadFile("me.jpg", "image/jpeg", 3, UploadTarget("/Images"), autoIndex = false) { error("the photo was read") }
        val q = client.on(client.create, "generate") { generateVideoFromImages(videoRequest("", listOf(photo.intId.toString()), VideoOptions())) }.data!!
        now += 8_000
        assertEquals("completed", client.on(client.create, "status") { videoStatus(q.batchId) }.data!!.status)
        assertEquals(1, client.on(client.library, "browse") { browse(path = "/Videos/${q.batchId}", mediaOnly = "1") }.data!!.documents.size)
    }

    @Test
    fun aSampleImageRendersAndLandsInTheLibrary(): Unit = runBlocking {
        val before = client.on(client.library, "browse") { browse(recursive = "1", mediaOnly = "1") }.data!!.documents.size
        val q = client.on(client.create, "generate") { generateImages(imageRequest(listOf("a castle on a hill"), ImageOptions())) }.data!!
        assertEquals("running", client.on(client.create, "status") { imageStatus(q.batchId) }.data!!.status)
        assertTrue(client.on(client.ops, "jobs") { jobs() }.jobs.any { it.status == "running" && it.label == "a castle on a hill" })
        now += 2_500
        assertEquals(50, client.on(client.create, "status") { imageStatus(q.batchId) }.data!!.percent)
        now += 2_500
        val end = client.on(client.create, "status") { imageStatus(q.batchId) }.data!!
        assertEquals("completed", end.status)
        assertEquals(1, end.completed)
        val after = client.on(client.library, "browse") { browse(recursive = "1", mediaOnly = "1") }.data!!.documents
        assertEquals(before + 1, after.size)
        assertEquals("a castle on a hill", after.first().prompt)
        assertTrue(after.first().model!!.contains("demo"))
        // The create screen shows a batch from its own folder, and Files lists only the folder above it.
        val made = client.on(client.library, "browse") { browse(path = "/Images/${q.batchId}", mediaOnly = "1") }.data!!
        assertEquals(listOf(after.first().intId), made.documents.map { it.intId })
        assertTrue(client.on(client.library, "browse") { browse(path = "/") }.data!!.folders.none { q.batchId in it.name })
        client.http.newCall(Request.Builder().url(client.resolve(downloadPath(after.first().intId!!))).build()).execute().use { assertEquals(200, it.code) }
    }

    @Test
    fun aSampleVideoRendersAndCanBeCancelled(): Unit = runBlocking {
        val q = client.on(client.create, "generate") { generateVideoFromText(videoRequest("waves on a beach", emptyList(), VideoOptions())) }.data!!
        assertEquals(1, client.on(client.create, "queue") { videoQueue() }.data!!.queue.size)
        now += 8_000
        assertEquals("completed", client.on(client.create, "status") { videoStatus(q.batchId) }.data!!.status)
        assertEquals("video", client.on(client.library, "browse") { browse(recursive = "1", mediaOnly = "1") }.data!!.documents.first().media)

        val second = client.on(client.create, "generate") { generateVideoFromText(videoRequest("a second clip", emptyList(), VideoOptions())) }.data!!
        client.on(client.create, "cancel") { cancelVideo(second.batchId) }
        now += 60_000
        assertEquals("cancelled", client.on(client.create, "status") { videoStatus(second.batchId) }.data!!.status)
    }

    @Test
    fun thePendingApprovalCanBeApprovedOrRejected(): Unit = runBlocking {
        val p = client.on(client.approvals, "publishes") { publishes("awaiting_approval") }.publishes.single()
        client.on(client.approvals, "approve") { approvePublish(p.id, RevisionBody(p.revision)) }
        assertTrue(client.on(client.approvals, "publishes") { publishes("awaiting_approval") }.publishes.isEmpty())
        machine.reset()
        val again = client.on(client.approvals, "publishes") { publishes("awaiting_approval") }.publishes.single()
        client.on(client.approvals, "reject") { rejectPublish(again.id, com.guaardvark.mobile.net.ReasonBody("not now")) }
        assertEquals("rejected", client.on(client.approvals, "publishes") { publishes("rejected") }.publishes.single().status)
    }

    @Test
    fun resetForgetsWhatWasDone(): Unit = runBlocking {
        client.on(client.chat, "send") { send(SendBody("scratch", "draw me a picture")) }
        client.on(client.create, "generate") { generateImages(imageRequest(listOf("x"), ImageOptions())) }
        machine.reset()
        assertEquals(3, client.on(client.chat, "sessions") { sessions() }.sessions.size)
        assertTrue(client.on(client.ops, "jobs") { jobs() }.jobs.none { it.status == "running" })
    }

    @Test
    fun whatTheDemoCannotDoSaysSo(): Unit = runBlocking {
        val e = runCatching { client.on(client.create, "music") { generateMusic(kotlinx.serialization.json.JsonObject(emptyMap())) } }.exceptionOrNull()
        assertTrue(e is GxError.Server && e.serverMessage!!.contains("own machine"))
        val other = runCatching { client.on(client.plugins, "stop") { stop("comfyui") } }.exceptionOrNull()
        assertTrue(other is GxError.Server && other.serverMessage!!.contains("demo"))
    }
}
