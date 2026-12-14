package com.guaardvark.mobile.net

import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Response
import java.io.IOException
import java.net.ConnectException
import java.net.InetSocketAddress
import java.net.NoRouteToHostException
import java.net.Socket
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import java.util.concurrent.Executor
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Which of a paired machine's addresses to use. They are kept in order of preference:
 * the home network first, the Tailscale address last. The first is used whenever it
 * answers. When it does not, the next one that does is used, and the earlier ones are
 * tried again in the background from time to time (and at once after the phone changes
 * network), so walking back in the door moves the app back to the direct address
 * without a request having to wait for it.
 */
class RouteChooser(
    val bases: List<HttpUrl>,
    private val answers: (HttpUrl) -> Boolean = ::tcpAnswers,
    private val background: Executor = sharedBackground,
    private val nanoTime: () -> Long = System::nanoTime,
    private val recheckAfterNanos: Long = TimeUnit.SECONDS.toNanos(30),
) {
    init { require(bases.isNotEmpty()) }

    @Volatile private var current = 0
    @Volatile private var checkedAt = nanoTime()
    private val checking = AtomicBoolean(false)

    /** The address to send the next request to. */
    fun current(): Int {
        val now = current
        if (now > 0 && nanoTime() - checkedAt >= recheckAfterNanos) recheckEarlier()
        return now
    }

    /** [index] took the request. */
    fun worked(index: Int) {
        current = index
    }

    /** Nothing answered at [index]; the address to try instead, or null when [tried] covers them all. */
    fun next(index: Int, tried: Set<Int>): Int? =
        bases.indices.firstOrNull { it != index && it !in tried }

    /** The phone joined another network: what answered before says nothing now. */
    fun networkChanged() {
        if (current > 0) recheckEarlier()
    }

    private fun recheckEarlier() {
        if (!checking.compareAndSet(false, true)) return
        background.execute {
            try {
                val better = (0 until current).firstOrNull { answers(bases[it]) }
                if (better != null) current = better
                checkedAt = nanoTime()
            } finally {
                checking.set(false)
            }
        }
    }

    companion object {
        private val sharedBackground: Executor = Executors.newSingleThreadExecutor { r ->
            Thread(r, "gx-route-check").apply { isDaemon = true }
        }

        /** True when a TCP connection to [base] opens within two seconds. Sends nothing. */
        fun tcpAnswers(base: HttpUrl): Boolean {
            val address = HomeNetwork.literal(base.host) ?: return false
            if (!HomeNetwork.isAllowed(address)) return false
            return runCatching { Socket().use { it.connect(InetSocketAddress(address, base.port), 2_000) } }.isSuccess
        }
    }
}

/**
 * Sends each request to the address [chooser] names, written for the first one. A request
 * that could not connect (nothing was sent) is repeated at the next address.
 */
class RouteInterceptor(private val chooser: RouteChooser) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val written = chooser.bases[0]
        if (request.url.host != written.host || request.url.port != written.port) return chain.proceed(request)
        val tried = mutableSetOf<Int>()
        var index = chooser.current()
        while (true) {
            tried += index
            val base = chooser.bases[index]
            val url = request.url.newBuilder().scheme(base.scheme).host(base.host).port(base.port).build()
            val moreToTry = chooser.next(index, tried) != null
            // With another address in hand, an address that is not there should not hold the request for long.
            val attempt = if (moreToTry) chain.withConnectTimeout(FAST_CONNECT_MS, TimeUnit.MILLISECONDS) else chain
            try {
                val response = attempt.proceed(request.newBuilder().url(url).build())
                chooser.worked(index)
                return response
            } catch (e: IOException) {
                val next = chooser.next(index, tried)
                if (next == null || !neverConnected(e) || request.body?.isOneShot() == true) throw e
                index = next
            }
        }
    }

    companion object {
        const val FAST_CONNECT_MS = 2_500

        /**
         * True for failures before any byte of the request left: no route, refused, no such name, connect
         * timeout, or an https address that did not prove itself (away from home another device can sit
         * at the machine's home address).
         */
        fun neverConnected(e: IOException): Boolean = when (e) {
            is javax.net.ssl.SSLHandshakeException, is javax.net.ssl.SSLPeerUnverifiedException -> true
            is ConnectException, is NoRouteToHostException, is UnknownHostException, is HomeNetworkOnlyException -> true
            is SocketTimeoutException -> e.message?.contains("connect", ignoreCase = true) == true
            else -> e.cause is HomeNetworkOnlyException
        }
    }
}
