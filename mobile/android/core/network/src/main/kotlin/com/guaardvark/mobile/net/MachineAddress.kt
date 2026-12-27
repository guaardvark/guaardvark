package com.guaardvark.mobile.net

import kotlinx.serialization.Serializable
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/** What is wrong with a typed address; the message is English, [problem] is for the app's own words. */
class InvalidAddress(val problem: Problem, message: String) : IllegalArgumentException(message) {
    enum class Problem { NOT_AN_ADDRESS, NUMBERS, PORT }
}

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

        /** The API port a Mac install uses, where the system itself answers on 5000. */
        const val MAC_API_PORT = 5055

        private fun invalid(problem: InvalidAddress.Problem, message: String) = Result.failure<MachineAddress>(InvalidAddress(problem, message))

        /**
         * The API port written in [text], or null. The web UI's port does not count: it comes
         * with an address copied from the computer's browser, and the API is on its own port.
         */
        fun typedApiPort(text: String, uiPort: Int = DEFAULT_UI_PORT): Int? {
            val t = text.trim().substringAfter("://").substringBefore('/')
            val port = when {
                t.startsWith("[") -> t.substringAfter("]:", "")
                t.count { it == ':' } == 1 -> t.substringAfter(':')
                else -> ""
            }
            return port.toIntOrNull()?.takeUnless { it == uiPort || it == DEFAULT_UI_PORT }
        }

        /**
         * Reads what a person typed: "192.168.1.20", "http://192.168.1.20:5000",
         * "https://box.local", "fe80::1". A port in the text becomes the API port,
         * ahead of [apiPort], unless it is the web UI's ([typedApiPort]).
         * Fails with a message for text that is not an address, or for an IP
         * literal outside the home network; a name is checked when it resolves.
         */
        fun parse(text: String, apiPort: Int?, uiPort: Int?): Result<MachineAddress> {
            var t = text.trim()
            if (t.isEmpty()) return invalid(InvalidAddress.Problem.NOT_AN_ADDRESS, "Enter the machine's address.")
            var https = false
            when {
                t.startsWith("https://", ignoreCase = true) -> { https = true; t = t.substring(8) }
                t.startsWith("http://", ignoreCase = true) -> t = t.substring(7)
                t.contains("://") -> return invalid(InvalidAddress.Problem.NOT_AN_ADDRESS, "Use an http:// or https:// address.")
            }
            t = t.substringBefore('/')
            val host: String
            if (t.startsWith("[")) {
                val end = t.indexOf(']')
                if (end < 0) return invalid(InvalidAddress.Problem.NOT_AN_ADDRESS, "That address is not valid.")
                host = t.substring(1, end)
            } else if (t.count { it == ':' } == 1) {
                host = t.substringBefore(':')
                t.substringAfter(':').toIntOrNull() ?: return invalid(InvalidAddress.Problem.PORT, "That port is not a number.")
            } else {
                host = t
            }
            if (host.isEmpty() || host.any { it.isWhitespace() }) {
                return invalid(InvalidAddress.Problem.NOT_AN_ADDRESS, "That address is not valid.")
            }
            val isLiteral = HomeNetwork.literal(host)
            if (isLiteral == null && host.all { it in '0'..'9' || it == '.' }) {
                return invalid(InvalidAddress.Problem.NUMBERS, "That address is not valid. It needs four numbers from 0 to 255.")
            }
            if (isLiteral == null && !Regex("""^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*\.?$""").matches(host)) {
                return invalid(InvalidAddress.Problem.NOT_AN_ADDRESS, "That address is not valid.")
            }
            // A Tailscale address can be saved with the tunnel off; connecting is what needs it up.
            if (isLiteral != null && !HomeNetwork.isAllowed(isLiteral) && !HomeNetwork.isTailnet(isLiteral)) {
                return Result.failure(HomeNetworkOnlyException(host, null))
            }
            val ui = uiPort ?: DEFAULT_UI_PORT
            val api = typedApiPort(t, ui) ?: apiPort ?: DEFAULT_API_PORT
            if (api !in 1..65535 || ui !in 1..65535) {
                return invalid(InvalidAddress.Problem.PORT, "A port is between 1 and 65535.")
            }
            val addr = MachineAddress(host.removeSuffix("."), api, ui, https)
            return runCatching { addr.apiBase; addr }
        }
    }
}
