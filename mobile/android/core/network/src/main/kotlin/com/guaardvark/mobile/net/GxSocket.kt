package com.guaardvark.mobile.net

import io.socket.client.IO
import io.socket.client.Manager
import io.socket.client.Socket
import io.socket.engineio.client.transports.Polling
import io.socket.engineio.client.transports.WebSocket
import io.socket.emitter.Emitter
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.buffer
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import java.net.URI

/** Where the live connection to a machine stands. */
sealed interface SocketState {
    data object Idle : SocketState
    data object Connecting : SocketState
    data object Connected : SocketState
    data class Reconnecting(val attempt: Int) : SocketState

    /**
     * Gave up: every reconnect in [ReconnectPolicy] failed, or the machine closed the session
     * itself (Socket.IO does not reconnect after a server-side disconnect). The next [GxSocket.connect]
     * signs in again and opens a new socket; screens call it when they open and the app when it
     * comes back to the foreground.
     */
    data object Lost : SocketState

    /**
     * The machine refused the handshake (backend/socketio_events.py:_cluster_auth_check,
     * with CLUSTER_ENABLED on). [keySaved] false: live updates need the key.
     */
    data class Refused(val serverMessage: String, val keySaved: Boolean) : SocketState

    /** Sign-in before the socket failed; the error carries the backend's text. */
    data class SignInFailed(val error: GxError) : SocketState
}

/**
 * How long the socket keeps trying after the connection drops: Socket.IO's exponential backoff from
 * [delayMs] up to [delayMaxMs] with ±[randomization] jitter, for at most [attempts] tries. The
 * defaults give up after roughly 13 minutes, so a machine that is off or a phone that left the
 * network does not keep the radio busy for as long as the app stays open.
 */
data class ReconnectPolicy(
    val attempts: Int = 30,
    val delayMs: Long = 1_000,
    val delayMaxMs: Long = 30_000,
    val randomization: Double = 0.5,
    val timeoutMs: Long = 20_000,
) {
    init {
        require(attempts > 0 && delayMs > 0 && delayMaxMs >= delayMs && timeoutMs > 0) { "invalid reconnect policy" }
        require(randomization in 0.0..1.0) { "randomization is between 0 and 1" }
    }
}

/**
 * The Socket.IO connection to one machine, on [client]'s OkHttp client so it
 * carries the sign-in cookie and X-API-Key. The key is never put in the auth
 * payload or the query string.
 *
 * Emits made with [emitSticky] (chat:join, subscribe, subscribe_gpu, …) are sent
 * again after every reconnect, since the server forgets rooms with the session.
 */
class GxSocket(private val client: GxClient, private val policy: ReconnectPolicy = ReconnectPolicy()) {
    private val _state = MutableStateFlow<SocketState>(SocketState.Idle)
    val state: StateFlow<SocketState> = _state.asStateFlow()

    private val sticky = LinkedHashMap<String, Pair<String, JSONObject?>>()
    private val listeners = mutableListOf<Pair<String, Emitter.Listener>>()
    private val connecting = Mutex()
    @Volatile private var socket: Socket? = null

    /**
     * Signs in when a key is saved, then opens the socket. Screens call this at the
     * same moment, so one does the work and the rest wait for it; a socket that is
     * connected or reconnecting by itself is left alone, and one that was [SocketState.Lost]
     * is opened afresh.
     */
    suspend fun connect() = connecting.withLock {
        if (client.demo != null) {
            // The demo machine sends its events itself; there is nothing to connect to.
            _state.value = SocketState.Connected
            return@withLock
        }
        val alive = _state.value.let { it is SocketState.Connected || it is SocketState.Connecting || it is SocketState.Reconnecting }
        if (socket != null && alive) return@withLock
        _state.value = SocketState.Connecting
        if (client.hasKey) {
            try {
                client.signIn()
            } catch (e: kotlinx.coroutines.CancellationException) {
                // The screen that asked is gone; left at Connecting, no later connect() would open a socket.
                _state.value = SocketState.Lost
                throw e
            } catch (e: GxError.Refused) {
                // An install without a key answers no_key; the header alone is then all there is.
                if (e.code != RefusalCode.NO_KEY) {
                    _state.value = SocketState.SignInFailed(e)
                    return@withLock
                }
            } catch (e: GxError) {
                _state.value = SocketState.SignInFailed(e)
                return@withLock
            }
        }
        open()
    }

    private fun open() {
        socket?.let { it.off(); it.close() }
        // Polling requests and the websocket upgrade both go through client.http, whose
        // interceptor adds X-API-Key and whose jar adds the sign-in cookie.
        val opts = IO.Options.builder()
            .setForceNew(true)
            .setReconnection(true)
            .setReconnectionAttempts(policy.attempts)
            .setReconnectionDelay(policy.delayMs)
            .setReconnectionDelayMax(policy.delayMaxMs)
            .setRandomizationFactor(policy.randomization)
            .setTimeout(policy.timeoutMs)
            .setTransports(arrayOf(Polling.NAME, WebSocket.NAME))
            .build()
        opts.callFactory = client.http
        opts.webSocketFactory = client.http
        val s = IO.socket(URI.create(client.address.apiBase.toString().removeSuffix("/")), opts)
        s.on(Socket.EVENT_CONNECT) {
            _state.value = SocketState.Connected
            synchronized(sticky) { sticky.values.toList() }.forEach { (event, payload) ->
                if (payload == null) s.emit(event) else s.emit(event, payload)
            }
        }
        s.on(Socket.EVENT_DISCONNECT) { args ->
            if (_state.value is SocketState.Refused) return@on
            // The machine ended the session itself: Socket.IO leaves that one closed, so saying
            // "reconnecting" would be untrue and would keep connect() from opening a new socket.
            _state.value = if (args.firstOrNull() == SERVER_DISCONNECT) SocketState.Lost else SocketState.Reconnecting(0)
        }
        s.on(Socket.EVENT_CONNECT_ERROR) { args ->
            val arg = args.firstOrNull()
            if (arg is JSONObject) {
                // A CONNECT_ERROR packet: the server's connect handler said no. Retrying
                // the same handshake gets the same answer.
                _state.value = SocketState.Refused(arg.optString("message", "refused"), client.hasKey)
                s.io().reconnection(false)
                s.close()
            }
        }
        s.io().on(Manager.EVENT_RECONNECT_ATTEMPT) { args ->
            val attempt = (args.firstOrNull() as? Int) ?: 0
            if (_state.value !is SocketState.Refused) _state.value = SocketState.Reconnecting(attempt)
        }
        s.io().on(Manager.EVENT_RECONNECT_FAILED) {
            if (_state.value !is SocketState.Refused) _state.value = SocketState.Lost
        }
        synchronized(listeners) {
            listeners.forEach { (event, listener) -> s.on(event, listener) }
            socket = s
        }
        s.connect()
    }

    /** Emits once, now. Dropped silently when not connected (the server would not see it). */
    fun emit(event: String, payload: JSONObject? = null) {
        client.demo?.let { return it.received(event, payload) }
        val s = socket ?: return
        if (payload == null) s.emit(event) else s.emit(event, payload)
    }

    /** Emits now and again after each reconnect, until [unstick] with the same [key]. */
    fun emitSticky(key: String, event: String, payload: JSONObject? = null) {
        synchronized(sticky) { sticky[key] = event to payload }
        if (socket?.connected() == true) emit(event, payload)
    }

    fun unstick(key: String) {
        synchronized(sticky) { sticky.remove(key) }
    }

    /** chat:join for [sessionId], kept across reconnects (backend/socketio_events.py:handle_chat_join). */
    fun joinChat(sessionId: String) =
        emitSticky("chat:$sessionId", "chat:join", JSONObject().put("session_id", sessionId))

    /**
     * The first argument of each [event] while collected, nothing lost to a burst. It
     * outlives a replaced socket: a collector that started before the connection, or
     * while it was refused, hears the next one.
     */
    fun on(event: String): Flow<Any?> = client.demo?.let { demo ->
        demo.events.filter { it.name == event }.map { it.payload as Any? }.buffer(Channel.UNLIMITED)
    } ?: callbackFlow {
        val listener = Emitter.Listener { args -> trySend(args.firstOrNull()) }
        synchronized(listeners) {
            listeners += event to listener
            socket?.on(event, listener)
        }
        awaitClose {
            synchronized(listeners) {
                listeners.remove(event to listener)
                socket?.off(event, listener)
            }
        }
    }.buffer(Channel.UNLIMITED)

    fun disconnect() {
        socket?.let { it.off(); it.close() }
        socket = null
        _state.value = SocketState.Idle
    }

    private companion object {
        /** The reason Socket.IO gives when the server sent DISCONNECT (socket.io-client Socket.ondisconnect). */
        const val SERVER_DISCONNECT = "io server disconnect"
    }
}
