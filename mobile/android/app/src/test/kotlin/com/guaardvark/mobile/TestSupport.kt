package com.guaardvark.mobile

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import com.guaardvark.mobile.chat.ChatEvent
import com.guaardvark.mobile.i18n.I18n
import com.guaardvark.mobile.i18n.LocalI18n
import com.guaardvark.mobile.net.GxJson
import java.io.File
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

/**
 * The web UI's real strings, so the tests find the same words a person sees: frontend/src/locales
 * with the app's locale-overlay filling keys the web files lack, as the build's copyWebLocales
 * task assembles them (a web string always wins).
 */
val webI18n: I18n by lazy {
    val dir = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "frontend/src/locales") }.first { it.isDirectory }
    val overlay = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "src/main/locale-overlay") }
        .firstOrNull { it.isDirectory } ?: File("app/src/main/locale-overlay")
    I18n({ p ->
        val rel = p.removePrefix("locales/")
        val web = File(dir, rel).takeIf { it.isFile }?.readText()?.let { GxJson.parseToJsonElement(it).jsonObject }
        val extra = File(overlay, rel).takeIf { it.isFile }?.readText()?.let { GxJson.parseToJsonElement(it).jsonObject }
        val merged = when {
            web == null && extra == null -> null
            web == null -> extra
            extra == null -> web
            else -> fillMissing(web, extra)
        }
        merged?.toString()?.byteInputStream()
    }, dir.list()!!.toList())
}

/** [base] with every key of [extra] it lacks, recursively; what [base] has is kept. */
private fun fillMissing(base: JsonObject, extra: JsonObject): JsonObject = JsonObject(
    base + extra.mapNotNull { (k, v) ->
        val cur = base[k]
        when {
            cur == null -> k to v
            cur is JsonObject && v is JsonObject -> k to fillMissing(cur, v)
            else -> null
        }
    }
)

@Composable
fun WithWebStrings(content: @Composable () -> Unit) = CompositionLocalProvider(LocalI18n provides webI18n, content = content)

fun fixture(path: String): String = object {}.javaClass.getResource("/fixtures/$path")!!.readText()

/** An event from fixtures/events, read by the app's own parser. */
fun event(name: String, file: String): ChatEvent = ChatEvent.parse(name, fixture("events/$file"))!!

inline fun <reified T> decode(path: String): T = GxJson.decodeFromString(fixture(path))
