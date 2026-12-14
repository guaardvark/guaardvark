package com.guaardvark.mobile.net

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.IOException

/**
 * Refusal codes the backend sends. Sources: backend/utils/auth_guard.py
 * (local_only … screenshot_link_invalid), backend/utils/host_check.py
 * (host_not_allowed), backend/utils/cross_site_guard.py (cross_site_request),
 * backend/api/auth_api.py:sign_in (no_key, wrong_key, key_missing, json_required).
 */
enum class RefusalCode(val wire: String) {
    LOCAL_ONLY("local_only"),
    API_KEY_REQUIRED("api_key_required"),
    OUTSIDE_LOCAL_NETWORK("outside_local_network"),
    RUNS_CODE_KEY_REQUIRED("runs_code_key_required"),
    FLEET_KEY_REQUIRED("fleet_key_required"),
    SCREENSHOT_LINK_INVALID("screenshot_link_invalid"),
    HOST_NOT_ALLOWED("host_not_allowed"),
    CROSS_SITE_REQUEST("cross_site_request"),
    NO_KEY("no_key"),
    WRONG_KEY("wrong_key"),
    KEY_MISSING("key_missing"),
    JSON_REQUIRED("json_required"),
    UNKNOWN("");

    /** True when adding or replacing the key on this phone is the way forward. */
    val keyHelps: Boolean
        get() = this in setOf(LOCAL_ONLY, API_KEY_REQUIRED, OUTSIDE_LOCAL_NETWORK,
            RUNS_CODE_KEY_REQUIRED, FLEET_KEY_REQUIRED, WRONG_KEY)

    companion object {
        fun of(wire: String?): RefusalCode = entries.firstOrNull { it.wire == wire && it != UNKNOWN } ?: UNKNOWN
    }
}

/** Every way a call to a machine can fail, with the backend's own words where it sent any. */
sealed class GxError(message: String, cause: Throwable? = null) : IOException(message, cause) {

    /** The backend said no: 401/403 from auth_guard, 409/401 from sign-in, 421 host check. */
    class Refused(
        val status: Int,
        val code: RefusalCode,
        val rawCode: String?,
        val serverMessage: String,
        val credentialRejected: Boolean,
        val machine: String?,
    ) : GxError(serverMessage)

    /** The route does not exist on this machine: it runs an older (or newer) backend. */
    class NotFound(val path: String) : GxError("$path is not on this machine")

    /**
     * Any other error status, with the body's "error" text and "code" when it had
     * them: a 409 the route explains (a plan that changed, a publish edited since),
     * a 404 for an item that does not exist, a 413 for an attachment too large.
     */
    class Server(
        val status: Int,
        val serverMessage: String?,
        val code: String? = null,
        /** The whole error body, for routes that explain more than "error" (a failure record, plugin_running). */
        val body: JsonObject? = null,
    ) :
        GxError(serverMessage ?: "The machine answered $status")

    /** The address is outside the home network. */
    class HomeNetworkOnly(cause: HomeNetworkOnlyException) : GxError(cause.message ?: "", cause)

    /** Nothing answered: off, asleep, another network, wrong port. */
    class Unreachable(cause: Throwable) : GxError(cause.message ?: "unreachable", cause)

    /**
     * Something answered over https but did not prove it is the machine: for a paired machine's
     * home-network address, not the certificate from its QR code. Nothing was sent to it.
     */
    class Untrusted(cause: Throwable) :
        GxError("Something answered at this address but did not prove it is your machine; nothing was sent to it.", cause)

    /** The machine answered with something this app cannot read. */
    class Malformed(cause: Throwable) : GxError(cause.message ?: "unreadable answer", cause)

    companion object {
        fun from(t: Throwable): GxError = when (t) {
            is GxError -> t
            is HomeNetworkOnlyException -> HomeNetworkOnly(t)
            is javax.net.ssl.SSLHandshakeException, is javax.net.ssl.SSLPeerUnverifiedException -> Untrusted(t)
            is IOException -> (t.cause as? HomeNetworkOnlyException)?.let { HomeNetworkOnly(it) } ?: Unreachable(t)
            is kotlinx.serialization.SerializationException, is IllegalArgumentException -> Malformed(t)
            else -> Unreachable(t)
        }
    }
}

/** Turns an error status and body into a [GxError]. */
object RefusalParser {

    fun parse(status: Int, body: String?, path: String): GxError {
        val obj = runCatching { GxJson.parseToJsonElement(body ?: "").jsonObject }.getOrNull()
        // auth_guard puts "code" at the top; response_utils.error_response nests it in "error".
        val code = obj?.str("code") ?: runCatching { obj?.get("error")?.jsonObject?.str("code") }.getOrNull()
        val error = obj?.errorText()
        // backend/app.py:handle_not_found answers a missing route with this body (and a
        // proxy or older server with none); any other 404 is about an item. 405 means
        // the route exists for other methods: also a version mismatch.
        val routeMissing = error == null || (error == "Not Found" && obj?.str("message") == "Resource not found")
        if ((status == 404 && routeMissing) || status == 405) return GxError.NotFound(path)
        val known = RefusalCode.of(code) != RefusalCode.UNKNOWN
        if (status == 421 || (status in setOf(401, 403, 409) && known)) {
            return GxError.Refused(
                status = status,
                code = RefusalCode.of(code),
                rawCode = code,
                serverMessage = error ?: "Refused ($status)",
                credentialRejected = obj?.get("credential_rejected")?.jsonPrimitive?.booleanOrNull ?: false,
                machine = obj?.str("machine"),
            )
        }
        return GxError.Server(status, error, code, obj)
    }

    private fun JsonObject.str(key: String): String? =
        runCatching { this[key]?.jsonPrimitive?.contentOrNull }.getOrNull()

    /** "error" is a string, or {"code","message"} in the backend's standard error body. */
    private fun JsonObject.errorText(): String? {
        val e = this["error"] ?: return str("message")
        return runCatching { e.jsonPrimitive.contentOrNull }.getOrNull()
            ?: runCatching { e.jsonObject.str("message") }.getOrNull()
    }
}
