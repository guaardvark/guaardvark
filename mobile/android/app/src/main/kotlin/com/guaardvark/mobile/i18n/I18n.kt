package com.guaardvark.mobile.i18n

import android.content.Context
import android.icu.text.PluralRules
import android.icu.util.ULocale
import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalConfiguration
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import java.io.InputStream
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

/**
 * The web UI's translations, read from the assets the build copies out of
 * frontend/src/locales (locales/<lng>/<area>.json), looked up as i18next does
 * for the web UI: keys are "<area>.<path>", {{name}} is replaced from the
 * arguments, and a "count" argument picks key_zero (for 0), then key_<CLDR
 * category> (one, two, few, many, other), then the key itself. A missing string
 * falls back to English, then to the key.
 */
class I18n(
    private val open: (String) -> InputStream?,
    available: Collection<String>,
    private val pluralCategory: (language: String, count: Double) -> String = ::icuCategory,
) {
    private val languages = available.toSet()
    private val areas = ConcurrentHashMap<String, JsonObject>()
    private val json = Json { ignoreUnknownKeys = true }

    /** The folder for [locale]: "pt-BR", "zh-CN", "de" …, or "en" when the web UI has none. */
    fun languageFor(locale: Locale): String {
        val tag = locale.toLanguageTag()
        val lang = locale.language
        return when {
            tag in languages -> tag
            "$lang-${locale.country}" in languages -> "$lang-${locale.country}"
            lang in languages -> lang
            else -> languages.firstOrNull { it.substringBefore('-') == lang } ?: "en"
        }
    }

    /** True when [key] has an English string: the web UI has it. */
    fun has(key: String): Boolean = raw("en", key) != null

    fun t(key: String, locale: Locale = Locale.getDefault(), args: Map<String, Any?> = emptyMap()): String {
        val lang = languageFor(locale)
        val text = resolve(lang, key, args) ?: resolve("en", key, args) ?: return key
        return interpolate(text, args)
    }

    private fun resolve(lang: String, key: String, args: Map<String, Any?>): String? {
        val count = (args["count"] as? Number)?.toDouble()
        if (count != null) {
            if (count == 0.0) raw(lang, "${key}_zero")?.let { return it }
            raw(lang, "${key}_${pluralCategory(lang, count)}")?.let { return it }
            raw(lang, "${key}_other")?.let { return it }
        }
        return raw(lang, key)
    }

    private fun raw(lang: String, key: String): String? {
        val area = key.substringBefore('.', "")
        if (area.isEmpty()) return null
        val obj = areaOf(lang, area) ?: return null
        var node: JsonElement = obj
        for (part in key.substringAfter('.').split('.')) {
            node = (node as? JsonObject)?.get(part) ?: return null
        }
        return (node as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotEmpty() }
    }

    private fun areaOf(lang: String, area: String): JsonObject? {
        if (lang !in languages) return null
        val cacheKey = "$lang/$area"
        areas[cacheKey]?.let { return it }
        val stream = runCatching { open("locales/$lang/$area.json") }.getOrNull() ?: return null
        val parsed = stream.use { s ->
            runCatching { json.parseToJsonElement(s.readBytes().toString(Charsets.UTF_8)) as? JsonObject }.getOrNull()
        } ?: JsonObject(emptyMap())
        areas[cacheKey] = parsed
        return parsed
    }

    private fun interpolate(text: String, args: Map<String, Any?>): String =
        PLACEHOLDER.replace(text) { m ->
            val name = m.groupValues[1]
            if (args.containsKey(name)) format(args[name]) else m.value
        }

    private fun format(v: Any?): String = when (v) {
        null -> ""
        is Double -> if (v % 1.0 == 0.0) v.toLong().toString() else v.toString()
        is Float -> if (v % 1f == 0f) v.toLong().toString() else v.toString()
        else -> v.toString()
    }

    companion object {
        private val PLACEHOLDER = Regex("""\{\{\s*([^},\s]+)\s*(?:,[^}]*)?\}\}""")

        fun forAssets(context: Context): I18n {
            val assets = context.applicationContext.assets
            val langs = runCatching { assets.list("locales")?.toList() }.getOrNull().orEmpty()
            return I18n({ path -> assets.open(path) }, langs.ifEmpty { listOf("en") })
        }

        /** The CLDR plural category of [count] in [language], as Intl.PluralRules gives the web UI. */
        fun icuCategory(language: String, count: Double): String =
            PluralRules.forLocale(ULocale.forLanguageTag(language)).select(count)
    }
}

val LocalI18n = staticCompositionLocalOf<I18n> { error("I18n not provided") }

/** A web UI string by its key, in the app's current language. */
@Composable
fun tr(key: String, vararg args: Pair<String, Any?>): String {
    val locale = LocalConfiguration.current.locales[0]
    return LocalI18n.current.t(key, locale, args.toMap())
}
