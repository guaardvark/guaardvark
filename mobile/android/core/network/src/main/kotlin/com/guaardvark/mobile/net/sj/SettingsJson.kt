package com.guaardvark.mobile.net.sj

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.longOrNull

/*
 * Field readers for the Settings page's JSON answers ([com.guaardvark.mobile.net.SettingsApi]),
 * in a package of their own so they do not meet the private readers other API files keep.
 */

/**
 * The page's payloadOf: success_response puts the payload under data; a few older routes put
 * it under message; bare jsonify routes are the payload themselves.
 */
val JsonObject.payload: JsonObject
    get() = (this["data"] as? JsonObject) ?: (this["message"] as? JsonObject) ?: this

fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject
fun JsonObject.arr(key: String): List<JsonElement> = (this[key] as? JsonArray).orEmpty()
fun JsonObject.objs(key: String): List<JsonObject> = arr(key).filterIsInstance<JsonObject>()
fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it !is kotlinx.serialization.json.JsonNull }?.contentOrNull
fun JsonObject.bool(key: String): Boolean? = (this[key] as? JsonPrimitive)?.booleanOrNull
fun JsonObject.num(key: String): Double? = (this[key] as? JsonPrimitive)?.let { it.doubleOrNull ?: it.contentOrNull?.toDoubleOrNull() }
fun JsonObject.long(key: String): Long? = (this[key] as? JsonPrimitive)?.let { it.longOrNull ?: it.doubleOrNull?.toLong() }
fun JsonObject.int(key: String): Int? = long(key)?.toInt()
fun JsonObject.strings(key: String): List<String> = arr(key).mapNotNull { (it as? JsonPrimitive)?.contentOrNull }

/** settingsSections.units: GB with two decimals, MB with one, KB rounded, else bytes. */
fun byteSize(bytes: Long?): Pair<String, String> {
    val b = bytes ?: 0L
    return when {
        b >= 1L shl 30 -> "gb" to "%.2f".format(b / 1073741824.0)
        b >= 1L shl 20 -> "mb" to "%.1f".format(b / 1048576.0)
        b >= 1024 -> "kb" to Math.round(b / 1024.0).toString()
        else -> "b" to b.toString()
    }
}
