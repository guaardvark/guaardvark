package com.guaardvark.mobile.ui.web

import com.guaardvark.mobile.net.HomeNetwork
import com.guaardvark.mobile.net.MachineAddress
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.net.InetAddress
import java.util.concurrent.ConcurrentHashMap

/**
 * Where the WebView may go. Pages and requests stay on the saved machine's
 * origins (its web UI and backend ports on each saved address); another http(s)
 * link opens in the system browser, and only when the person tapped it; any
 * other scheme is refused.
 */
class WebOriginPolicy(
    addresses: List<MachineAddress>,
    private val resolve: (String) -> List<InetAddress> = { InetAddress.getAllByName(it).toList() },
) {
    enum class Decision { MACHINE, EXTERNAL, BLOCK }

    private val origins: Set<String> = addresses.flatMap { listOf(origin(it.uiBase.toString()), origin(it.apiBase.toString())) }
        .filterNotNull().toSet()
    private val hostChecks = ConcurrentHashMap<String, Boolean>()

    fun decide(url: String): Decision {
        if (url.startsWith("about:") || url.startsWith("blob:") || url.startsWith("data:")) {
            return if (url.startsWith("blob:") && origin(url.removePrefix("blob:")) !in origins) Decision.BLOCK else Decision.MACHINE
        }
        val o = origin(url) ?: return Decision.BLOCK
        return if (o in origins) Decision.MACHINE else Decision.EXTERNAL
    }

    /**
     * True when the machine's host, as it resolves now, is on the home network.
     * Runs on the WebView's request thread; a name is looked up once and remembered.
     */
    fun hostAllowed(host: String): Boolean = hostChecks.getOrPut(host.lowercase()) {
        val literal = HomeNetwork.literal(host)
        if (literal != null) HomeNetwork.isAllowed(literal)
        else runCatching { resolve(host) }.getOrNull()?.let { it.isNotEmpty() && it.all(HomeNetwork::isAllowed) } ?: false
    }

    companion object {
        /** scheme://host:port with the default port spelled out, or null for a non-http(s) URL. */
        fun origin(url: String): String? {
            val u = url.toHttpUrlOrNull() ?: return null
            return "${u.scheme}://${u.host}:${u.port}"
        }
    }
}
