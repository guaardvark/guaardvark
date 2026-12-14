package com.guaardvark.mobile.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.net.InetAddress
import java.net.ServerSocket

/**
 * The offline queue against a fake machine. Fixtures: backend/api/version_api.py
 * (GET /api/version), backend/api/batch_image_generation_api.py:generate_from_prompts
 * (success_response with data.batch_id).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class GenerationQueueTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val server = MockWebServer()
    private var postPolicy: (MockResponse) -> MockResponse = { it }
    private var posts = 0
    private var address: MachineAddress? = null
    private val route = "/api/batch-image/generate/prompts"
    private val body = JsonObject(mapOf("prompts" to JsonArray(listOf(JsonPrimitive("a red roadster at dusk")))))

    /** Machine m1 is saved at the fake server; any other id is a forgotten machine. */
    private val clients = QueueClients { id -> if (id == "m1") address?.let { GxClient(it, { null }) } else null }
    private val queue = GenerationQueue(context, db.queue(), clients)

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                return when {
                    path == "/api/version" -> MockResponse().setHeader("Content-Type", "application/json")
                        .setBody("""{"version":"3.4.2","name":"Guaardvark","timestamp":"2025-01-01"}""")
                    request.method == "POST" && path == route -> {
                        posts++
                        postPolicy(MockResponse().setHeader("Content-Type", "application/json")
                            .setBody("""{"success":true,"message":"Batch generation started","data":{"batch_id":"batch_20261101_abc","message":"Batch generation started","prompt_count":1}}"""))
                    }
                    else -> MockResponse().setResponseCode(404)
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
        address = MachineAddress(server.hostName, server.port, server.port)
    }

    @After fun stop() {
        server.shutdown()
        db.close()
    }

    private suspend fun only() = db.queue().all().single()

    @Test fun sendsOnceWhenTheMachineAnswers() = runTest {
        queue.enqueue("m1", route, body, "a red roadster at dusk")
        assertFalse(queue.sendWaiting())
        assertEquals(QueueState.SENT, only().queueState)
        assertEquals("batch_20261101_abc", only().detail)
        assertFalse(queue.sendWaiting())
        assertEquals(1, posts)
        assertEquals(body.toString(), server.let { it.takeRequest(); it.takeRequest().body.readUtf8() })
    }

    @Test fun machineAwayKeepsItWaitingAndSendsNothing() = runTest {
        // A port nothing listens on: the connection is refused, so nothing was sent.
        val closed = ServerSocket(0, 0, InetAddress.getByName("127.0.0.1")).use { it.localPort }
        address = MachineAddress("127.0.0.1", closed, closed)
        queue.enqueue("m1", route, body, "a red roadster at dusk")
        assertTrue(queue.sendWaiting())
        assertEquals(QueueState.QUEUED, only().queueState)
        assertEquals(0, posts)
    }

    @Test fun noAnswerAfterSendingIsUnknownAndNeverResentOnItsOwn() = runTest {
        postPolicy = { it.setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST) }
        queue.enqueue("m1", route, body, "a red roadster at dusk")
        assertFalse(queue.sendWaiting())
        assertEquals(QueueState.UNKNOWN, only().queueState)
        assertEquals(1, posts)
        // Later runs leave it alone: the person decides.
        postPolicy = { it }
        assertFalse(queue.sendWaiting())
        assertFalse(queue.sendWaiting())
        assertEquals(1, posts)
        assertEquals(QueueState.UNKNOWN, only().queueState)
        // Send again is the person's explicit choice; it sends exactly once more.
        assertTrue(queue.sendAgain(only().id))
        queue.sendWaiting()
        assertEquals(2, posts)
        assertEquals(QueueState.SENT, only().queueState)
    }

    @Test fun aSendCutOffByTheAppDyingIsUnknown() = runTest {
        val row = queue.enqueue("m1", route, body, "a red roadster at dusk")
        // The process died after claiming the row: it is still SENDING when the next worker starts.
        db.queue().transition(row.id, QueueState.QUEUED.name, QueueState.SENDING.name, 1L, null)
        queue.sendWaiting()
        assertEquals(QueueState.UNKNOWN, only().queueState)
        assertEquals(GenerationQueue.INTERRUPTED, only().detail)
        assertEquals(0, posts)
    }

    @Test fun aClaimedRowIsNotSentByASecondSender() = runTest {
        val row = queue.enqueue("m1", route, body, "a red roadster at dusk")
        val c = GxClient(address!!, { null })
        assertTrue(queue.send(row, c) is SendResult.Sent)
        assertEquals(SendResult.Skipped, queue.send(row, c))
        assertEquals(1, posts)
    }

    @Test fun refusalIsFailedWithTheMachinesWords() = runTest {
        postPolicy = { MockResponse().setResponseCode(503).setHeader("Content-Type", "application/json")
            .setBody("""{"success":false,"error":"ComfyUI is not running"}""") }
        queue.enqueue("m1", route, body, "a red roadster at dusk")
        queue.sendWaiting()
        assertEquals(QueueState.FAILED, only().queueState)
        assertEquals("ComfyUI is not running", only().detail)
        queue.sendWaiting()
        assertEquals(1, posts)
    }

    @Test fun cancelOnlyWhileWaitingAndOnlyGenerationIsQueueable() = runTest {
        val row = queue.enqueue("m1", route, body, "a red roadster at dusk")
        assertTrue(queue.cancel(row.id))
        assertEquals(0, db.queue().all().size)
        for (r in listOf("/api/voice/kill-all-processes", "/api/audio-foundry/generate/voice", "/api/chat/unified", "/api/agent-control/kill")) {
            assertTrue(r, runCatching { queue.enqueue("m1", r, body, "x") }.isFailure)
        }
        assertEquals(0, db.queue().all().size)
    }

    @Test fun forgottenMachineDropsItsRows() = runTest {
        queue.enqueue("gone", route, body, "x")
        queue.sendWaiting()
        assertEquals(0, db.queue().all().size)
        assertEquals(0, posts)
    }
}
