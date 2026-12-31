package com.guaardvark.mobile.net

import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GxSocketTest {
    private lateinit var fake: FakeSocketIoServer
    private var socket: GxSocket? = null
    @Volatile private var signInDelayMs = 0L

    /**
     * backend/socketio_events.py:_cluster_auth_check with CLUSTER_ENABLED on, for a
     * handshake without gx_sig: refused when it carries X-Guaardvark-API-Key (or an
     * api_key in the auth payload, which this client never sends), and refused when
     * it carries no cookie (_looks_like_node_handshake).
     */
    private val clusterOn: (RecordedRequest) -> Boolean = { r ->
        r.getHeader("X-Guaardvark-API-Key") != null || r.getHeader("Cookie").isNullOrEmpty()
    }

    private fun start(refuse: (RecordedRequest) -> Boolean = { false }) {
        fake = FakeSocketIoServer(refuse) { r ->
            if (r.requestUrl!!.encodedPath == "/api/auth/session" && r.method == "POST") {
                MockResponse().setHeader("Content-Type", "application/json")
                    .setHeadersDelay(signInDelayMs, java.util.concurrent.TimeUnit.MILLISECONDS)
                    .addHeader("Set-Cookie", Fixture.SESSION_SET_COOKIE)
                    .setBody(Fixture.SESSION_OK.body)
            } else null
        }
        fake.start()
    }

    @After fun stop() {
        socket?.disconnect()
        fake.shutdown()
    }

    private fun client(key: String?) = GxClient(MachineAddress(fake.server.hostName, fake.server.port), { key })

    private suspend fun GxSocket.await(pred: (SocketState) -> Boolean) =
        withTimeout(15_000) { state.first(pred) }

    @Test fun connectsWithoutKeyAndReceivesEvents() = runBlocking<Unit> {
        start()
        val s = GxSocket(client(null)).also { socket = it }
        s.connect()
        s.await { it is SocketState.Connected }
        val token = async(start = CoroutineStart.UNDISPATCHED) { withTimeout(10_000) { s.on("chat:token").first() } }
        fake.push("chat:token", """{"content":"Hel","session_id":"s1"}""")
        val got = token.await() as JSONObject
        assertEquals("Hel", got.getString("content"))
        val hs = fake.handshakes.first()
        assertNull(hs.getHeader("X-API-Key"))
        assertNull(hs.getHeader("Origin"))
    }

    @Test fun screensConnectingTogetherShareOneSocketAndAllHearIt() = runBlocking<Unit> {
        start()
        val s = GxSocket(client(null)).also { socket = it }
        val early = async(start = CoroutineStart.UNDISPATCHED) { withTimeout(10_000) { s.on("chat:token").first() } }
        listOf(async { s.connect() }, async { s.connect() }, async { s.connect() }).forEach { it.await() }
        s.await { it is SocketState.Connected }
        val late = async(start = CoroutineStart.UNDISPATCHED) { withTimeout(10_000) { s.on("chat:token").first() } }
        fake.push("chat:token", """{"content":"Hel","session_id":"s1"}""")
        assertEquals("Hel", (early.await() as JSONObject).getString("content"))
        assertEquals("Hel", (late.await() as JSONObject).getString("content"))
        assertEquals("one handshake, not one per screen", 1, fake.handshakes.size)
    }

    @Test fun stickyEmitsAreSentAgainAfterReconnect() = runBlocking<Unit> {
        start()
        val s = GxSocket(client(null)).also { socket = it }
        s.joinChat("s1")
        s.emitSticky("gpu", "subscribe_gpu")
        s.connect()
        s.await { it is SocketState.Connected }
        withTimeout(10_000) { while (fake.events("chat:join").isEmpty()) kotlinx.coroutines.delay(50) }
        fake.dropAll()
        s.await { it is SocketState.Reconnecting }
        s.await { it is SocketState.Connected }
        withTimeout(15_000) { while (fake.events("chat:join").size < 2) kotlinx.coroutines.delay(50) }
        assertEquals(2, fake.handshakes.size)
        assertTrue(fake.events("chat:join").all { it.contains("\"session_id\":\"s1\"") })
        withTimeout(5_000) { while (fake.events("subscribe_gpu").size < 2) kotlinx.coroutines.delay(50) }
    }

    @Test fun clusterOnRefusesAClientWithoutCookie() = runBlocking<Unit> {
        start(clusterOn)
        val s = GxSocket(client(null)).also { socket = it }
        s.connect()
        val st = s.await { it is SocketState.Refused } as SocketState.Refused
        assertEquals("Connection rejected by server", st.serverMessage)
        assertFalse(st.keySaved)
        kotlinx.coroutines.delay(2_500)
        assertEquals("a refused handshake is not retried", 1, fake.handshakes.size)
    }

    @Test fun withKeySignsInFirstAndPassesClusterOnCheck() = runBlocking<Unit> {
        start(clusterOn)
        val s = GxSocket(client("k-123")).also { socket = it }
        s.connect()
        s.await { it is SocketState.Connected }
        val hs = fake.handshakes.first()
        assertEquals("guaardvark_session_0123456789=abc_token", hs.getHeader("Cookie"))
        assertEquals("k-123", hs.getHeader("X-API-Key"))
        assertNull(hs.getHeader("X-Guaardvark-API-Key"))
        assertFalse("key never in the query", hs.requestUrl.toString().contains("k-123"))
        val connectPacket = fake.received.first { it.startsWith("40") }
        assertFalse("key never in the auth payload", connectPacket.contains("k-123"))
    }

    @Test fun neverSendsTheHeaderTheClusterCheckRefuses() = runBlocking<Unit> {
        // The same check refuses X-Guaardvark-API-Key even with a cookie; this client never sends it.
        start { r -> r.getHeader("X-Guaardvark-API-Key") != null }
        val s = GxSocket(client("k")).also { socket = it }
        s.connect()
        s.await { it is SocketState.Connected }
    }

    /** Short waits, so a test sees the whole reconnect schedule in about a second. */
    private val quick = ReconnectPolicy(attempts = 3, delayMs = 50, delayMaxMs = 100, randomization = 0.0, timeoutMs = 2_000)

    @Test fun aServerSideDisconnectIsLostAndTheNextConnectOpensANewSocket() = runBlocking<Unit> {
        start()
        val s = GxSocket(client(null)).also { socket = it }
        s.joinChat("s1")
        s.connect()
        s.await { it is SocketState.Connected }
        fake.disconnectAll()
        s.await { it is SocketState.Lost }
        kotlinx.coroutines.delay(1_500)
        assertEquals("Socket.IO does not reconnect after the server ended the session", 1, fake.handshakes.size)
        s.connect()
        s.await { it is SocketState.Connected }
        assertEquals(2, fake.handshakes.size)
        withTimeout(10_000) { while (fake.events("chat:join").size < 2) kotlinx.coroutines.delay(50) }
    }

    @Test fun aConnectCancelledDuringSignInDoesNotBlockTheNextOne() = runBlocking<Unit> {
        start()
        val s = GxSocket(client("k-123")).also { socket = it }
        s.connect()
        s.await { it is SocketState.Connected }
        fake.disconnectAll()
        s.await { it is SocketState.Lost }
        signInDelayMs = 1_000
        val left = launch(kotlinx.coroutines.Dispatchers.Default) { s.connect() }
        s.await { it is SocketState.Connecting }
        left.cancelAndJoin()
        assertTrue("still ${s.state.value}", s.state.value is SocketState.Lost)
        signInDelayMs = 0
        s.connect()
        s.await { it is SocketState.Connected }
        assertEquals(2, fake.handshakes.size)
    }

    @Test fun reconnectingStopsAfterThePolicysAttempts() = runBlocking<Unit> {
        start()
        val s = GxSocket(client(null), quick).also { socket = it }
        s.connect()
        s.await { it is SocketState.Connected }
        val before = fake.handshakeAttempts.get()
        fake.down = true
        fake.dropAll()
        s.await { it is SocketState.Reconnecting }
        s.await { it is SocketState.Lost }
        val tried = fake.handshakeAttempts.get() - before
        assertEquals("one handshake per allowed attempt", quick.attempts, tried)
        kotlinx.coroutines.delay(1_000)
        assertEquals("nothing more once it gave up", tried, fake.handshakeAttempts.get() - before)
    }

    @Test fun aMachineThatIsDownFromTheStartIsLostNotRetriedForever() = runBlocking<Unit> {
        start()
        fake.down = true
        val s = GxSocket(client(null), quick).also { socket = it }
        s.connect()
        s.await { it is SocketState.Lost }
        // The first open plus the policy's reconnects.
        assertEquals(quick.attempts + 1, fake.handshakeAttempts.get())
        fake.down = false
        s.connect()
        s.await { it is SocketState.Connected }
    }

    @Test fun aRefusalIsNotOverwrittenByTheReconnectSchedule() = runBlocking<Unit> {
        start(clusterOn)
        val s = GxSocket(client(null), quick).also { socket = it }
        s.connect()
        s.await { it is SocketState.Refused }
        kotlinx.coroutines.delay(1_000)
        assertTrue(s.state.value is SocketState.Refused)
        assertEquals(1, fake.handshakeAttempts.get())
    }
}
