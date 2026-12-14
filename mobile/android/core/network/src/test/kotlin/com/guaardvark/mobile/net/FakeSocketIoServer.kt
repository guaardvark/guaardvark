package com.guaardvark.mobile.net

import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import java.net.InetAddress
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * A Socket.IO 5 / Engine.IO 4 server over HTTP long-polling, enough for the
 * client's handshake, events, refusals and reconnects. It offers no websocket
 * upgrade, so the client stays on polling.
 *
 * [refuse] decides the namespace connect from the Engine.IO handshake request,
 * as python-socketio passes that request's environ to the connect handler
 * (socketio/server.py:_handle_connect). A refusal is the CONNECT_ERROR packet
 * python-socketio sends when the handler returns False:
 * `44{"message":"Connection rejected by server"}` (socketio/exceptions.py:
 * ConnectionRefusedError default).
 */
class FakeSocketIoServer(
    var refuse: (RecordedRequest) -> Boolean = { false },
    private val extra: (RecordedRequest) -> MockResponse? = { null },
) {
    val server = MockWebServer()

    class Session(val sid: String, val handshake: RecordedRequest) {
        val outbox = LinkedBlockingQueue<String>()
        @Volatile var open = true
    }

    val sessions = ConcurrentHashMap<String, Session>()
    val handshakes = CopyOnWriteArrayList<RecordedRequest>()
    /** Every packet clients sent, in order: ("42", payload) etc. as raw text. */
    val received = CopyOnWriteArrayList<String>()

    /** Every Engine.IO handshake asked for, answered or not. */
    val handshakeAttempts = AtomicInteger()

    /** While true, every Socket.IO request is answered 503, as a backend that is shutting down or restarting. */
    @Volatile var down = false

    fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val url = request.requestUrl!!
                if (!url.encodedPath.startsWith("/socket.io/")) {
                    return extra(request) ?: MockResponse().setResponseCode(404)
                }
                val sid = url.queryParameter("sid")
                if (request.method == "GET" && sid == null) handshakeAttempts.incrementAndGet()
                if (down) return MockResponse().setResponseCode(503).setBody("Service Unavailable")
                if (request.method == "GET" && sid == null) {
                    handshakes += request
                    val s = Session(UUID.randomUUID().toString().take(12), request)
                    sessions[s.sid] = s
                    return text("0" + """{"sid":"${s.sid}","upgrades":[],"pingInterval":25000,"pingTimeout":60000,"maxPayload":1000000}""")
                }
                val session = sessions[sid]
                if (session == null || !session.open) {
                    return MockResponse().setResponseCode(400)
                        .setHeader("Content-Type", "application/json")
                        .setBody("""{"code":1,"message":"Session ID unknown"}""")
                }
                if (request.method == "POST") {
                    request.body.readUtf8().split('\u001e').forEach { packet ->
                        received += packet
                        when {
                            packet.startsWith("40") ->
                                session.outbox += if (refuse(session.handshake)) {
                                    """44{"message":"Connection rejected by server"}"""
                                } else {
                                    """40{"sid":"ns-${session.sid}"}"""
                                }
                            packet.startsWith("1") -> session.open = false
                        }
                    }
                    return text("ok")
                }
                val first = session.outbox.poll(300, TimeUnit.MILLISECONDS) ?: return text("6")
                val all = mutableListOf(first)
                session.outbox.drainTo(all)
                return text(all.joinToString("\u001e"))
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    private fun text(body: String) =
        MockResponse().setHeader("Content-Type", "text/plain; charset=UTF-8").setBody(body)

    /** Sends `42["event", json]` to every open session. */
    fun push(event: String, json: String) {
        sessions.values.filter { it.open }.forEach { it.outbox += """42["$event",$json]""" }
    }

    /** Sends the namespace DISCONNECT packet (`41`) to every open session, as the server's disconnect() does. */
    fun disconnectAll() {
        sessions.values.filter { it.open }.forEach { it.outbox += "41" }
    }

    /** Forgets every session, as a restarted backend does. */
    fun dropAll() {
        sessions.values.forEach { it.open = false }
    }

    fun events(name: String): List<String> = received.filter { it.startsWith("42[\"$name\"") }

    fun shutdown() = server.shutdown()
}
