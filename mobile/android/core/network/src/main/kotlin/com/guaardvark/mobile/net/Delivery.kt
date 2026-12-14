package com.guaardvark.mobile.net

import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.PortUnreachableException
import java.net.SocketTimeoutException
import java.net.UnknownHostException

/** What is known about a request that failed without an answer. */
enum class Delivery {
    /** It failed before a byte left the phone: no connection was made. Safe to send later. */
    NOT_SENT,
    /** The connection was made; the machine may have received and started it. Never re-sent on its own. */
    UNKNOWN,
}

/**
 * Classifies a failed send. The backend has no way to tell a repeated generation
 * from a new one, so anything that is not certainly unsent counts as [Delivery.UNKNOWN].
 * Certainly unsent: the name did not resolve, the address is outside the home
 * network (refused before connecting), the connection was refused or had no
 * route, or the connect itself timed out.
 */
fun deliveryOf(error: Throwable): Delivery {
    var t: Throwable? = error
    while (t != null) {
        when (t) {
            is HomeNetworkOnlyException, is UnknownHostException, is ConnectException,
            is NoRouteToHostException, is PortUnreachableException -> return Delivery.NOT_SENT
            // OkHttp's connect timeout reads "Connect timed out" / "connect timed out"; a read timeout does not.
            is SocketTimeoutException -> if (t.message?.contains("connect", ignoreCase = true) == true) return Delivery.NOT_SENT
        }
        if (t.cause === t) break
        t = t.cause
    }
    return Delivery.UNKNOWN
}
