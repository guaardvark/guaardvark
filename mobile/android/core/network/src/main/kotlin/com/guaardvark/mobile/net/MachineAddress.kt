package com.guaardvark.mobile.net

import kotlinx.serialization.Serializable
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * One way to reach a machine: scheme and host, with the backend (Flask) port and
 * the web UI (vite preview) port. A machine keeps a list of these, tried in order.
 */
@Serializable
data class MachineAddress(
    val host: String,
    val apiPort: Int = DEFAULT_API_PORT,
    val uiPort: Int = DEFAULT_UI_PORT,
    val https: Boolean = false,
) {
    private val scheme get() = if (https) "https" else "http"
    private val urlHost get() = if (host.contains(':') && !host.startsWith("[")) "[$host]" else host

    /** http(s)://host:apiPort/ */
    val apiBase: HttpUrl get() = "$scheme://$urlHost:$apiPort/".toHttpUrlOrNull()
        ?: error("invalid address $host")

    /** http(s)://host:uiPort/ */
    val uiBase: HttpUrl get() = "$scheme://$urlHost:$uiPort/".toHttpUrlOrNull()
        ?: error("invalid address $host")

    /** The web UI page at [path] ("/chat", "/settings"). */
    fun uiUrl(path: String): HttpUrl = uiBase.resolve(path.removePrefix("/")) ?: uiBase

    companion object {
        const val DEFAULT_API_PORT = 5000
        const val DEFAULT_UI_PORT = 5173

        /**
         * Reads what a person typed: "192.168.1.20", "http://192.168.1.20:5000",
         * "https://box.local", "fe80::1". A port in the text becomes the API port.
         * Fails with a message for text that is not an address, or for an IP
         * literal outside the home network; a name is checked when it resolves.
         */
        fun parse(text: String, apiPort: Int?, uiPort: Int?): Result<MachineAddress> {
            var t = text.trim()
            if (t.isEmpty()) return Result.failure(IllegalArgumentException("Enter the machine's address."))
            var https = false
            when {
                t.startsWith("https://", ignoreCase = true) -> { https = true; t = t.substring(8) }
                t.startsWith("http://", ignoreCase = true) -> t = t.substring(7)
                t.contains("://") -> return Result.failure(IllegalArgumentException("Use an http:// or https:// address."))
            }
            t = t.substringBefore('/')
            var port: Int? = null
            val host: String
            if (t.startsWith("[")) {
                val end = t.indexOf(']')
                if (end < 0) return Result.failure(IllegalArgumentException("That address is not valid."))
                host = t.substring(1, end)
                val rest = t.substring(end + 1)
                if (rest.startsWith(":")) port = rest.drop(1).toIntOrNull()
            } else if (t.count { it == ':' } == 1) {
                host = t.substringBefore(':')
                port = t.substringAfter(':').toIntOrNull()
                    ?: return Result.failure(IllegalArgumentException("That port is not a number."))
            } else {
                host = t
            }
            if (host.isEmpty() || host.any { it.isWhitespace() }) {
                return Result.failure(IllegalArgumentException("That address is not valid."))
            }
            val isLiteral = HomeNetwork.literal(host)
            if (isLiteral == null && !Regex("""^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*\.?$""").matches(host)) {
                return Result.failure(IllegalArgumentException("That address is not valid."))
            }
            // A Tailscale address can be saved with the tunnel off; connecting is what needs it up.
            if (isLiteral != null && !HomeNetwork.isAllowed(isLiteral) && !HomeNetwork.isTailnet(isLiteral)) {
                return Result.failure(HomeNetworkOnlyException(host, null))
            }
            val api = apiPort ?: port ?: DEFAULT_API_PORT
            val ui = uiPort ?: DEFAULT_UI_PORT
            if (api !in 1..65535 || ui !in 1..65535) {
                return Result.failure(IllegalArgumentException("A port is between 1 and 65535."))
            }
            val addr = MachineAddress(host.removeSuffix("."), api, ui, https)
            return runCatching { addr.apiBase; addr }
        }
    }
}
