package com.guaardvark.mobile.net

import com.guaardvark.mobile.net.sj.payload
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

/**
 * The opt-in install counter (backend/services/install_counter.py:status), as GET and both POSTs
 * of /api/settings/install_counter answer it under `data`. The POSTs add [result], what that press
 * did. Outcome codes: counted, already_counted, off, refused, network_error, server_error,
 * forgotten, nothing_to_forget; an unknown code is shown as neutral.
 */
@Serializable
data class InstallCounterStatus(
    val enabled: Boolean = false,
    val host: String? = null,
    @SerialName("has_id") val hasId: Boolean = false,
    @SerialName("counted_today") val countedToday: Boolean = false,
    @SerialName("last_day") val lastDay: String? = null,
    @SerialName("last_outcome") val lastOutcome: InstallCounterOutcome? = null,
    /** The whole body a count sends, kept as JSON so a field this version does not know is still shown. */
    val payload: JsonObject? = null,
    val result: InstallCounterOutcome? = null,
) {
    /** What the status pill shows: this press's outcome, else the last one the machine kept. */
    val shown: InstallCounterOutcome? get() = (result ?: lastOutcome)?.takeIf { !it.code.isNullOrBlank() }

    /** The body as the web card shows it (JSON.stringify with a two-space indent), in the order it arrived. */
    val bodyText: String? get() = payload?.let { pretty(it, "") }

    companion object {
        const val DEFAULT_HOST = "count.guaardvark.com"

        /**
         * Reads an answer, enveloped or not. Null when `enabled` is not a boolean: the web card
         * treats that as "not saved", and so does the app.
         */
        fun from(answer: JsonObject?): InstallCounterStatus? {
            val d = answer?.payload ?: return null
            if ((d["enabled"] as? JsonPrimitive)?.takeIf { it !is JsonNull && !it.isString }?.booleanOrNull == null) return null
            return runCatching { GxJson.decodeFromJsonElement(serializer(), d) }.getOrNull()
        }

        private fun pretty(e: JsonElement, indent: String): String {
            val inner = "$indent  "
            return when (e) {
                is JsonObject -> if (e.isEmpty()) "{}" else e.entries.joinToString(",\n", "{\n", "\n$indent}") { (k, v) ->
                    "$inner${JsonPrimitive(k)}: ${pretty(v, inner)}"
                }
                is JsonArray -> if (e.isEmpty()) "[]" else e.joinToString(",\n", "[\n", "\n$indent]") { "$inner${pretty(it, inner)}" }
                else -> e.toString()
            }
        }
    }
}

@Serializable
data class InstallCounterOutcome(
    val code: String? = null,
    /** The backend's English sentence; the app words the code from the web UI's locale. */
    val message: String? = null,
    val at: String? = null,
)
