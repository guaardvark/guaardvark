package com.guaardvark.mobile.i18n

import com.guaardvark.mobile.ui.shell.Workspaces
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.util.Locale

/** Runs against the web UI's real translation files, with Android's ICU plural rules. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class I18nTest {
    private val localesDir = generateSequence(File("").absoluteFile) { it.parentFile }
        .map { File(it, "frontend/src/locales") }
        .first { it.isDirectory }

    private val i18n = I18n(
        open = { path -> File(localesDir, path.removePrefix("locales/")).takeIf { it.isFile }?.inputStream() },
        available = localesDir.list()!!.toList(),
    )

    @Test fun englishAndGermanFromTheWebUi() {
        assertEquals("Chat", i18n.t("navigation.items.chat", Locale.ENGLISH))
        assertNotEquals("navigation.groups.System", i18n.t("navigation.groups.System", Locale.GERMAN))
    }

    /** Reads one language at a time, without the English fallback, so a missing name shows. */
    @Test fun everyTabIsNamedInEveryLanguage() {
        val overlay = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "app/src/main/locale-overlay") }.first { it.isDirectory }
        val tabs = (Workspaces.menu + Workspaces.byId(Workspaces.ACTIVITY)).flatMap { it.tabs }
        val languages = localesDir.list()!!.filter { File(localesDir, it).isDirectory }
        val missing = languages.flatMap { lang ->
            val only = listOf(localesDir, overlay).map { dir ->
                I18n(open = { p -> File(dir, p.removePrefix("locales/")).takeIf { it.isFile && it.parentFile!!.name == lang }?.inputStream() }, available = listOf(lang))
            }
            tabs.filter { t -> t.labelKey == null || only.all { it.t(t.labelKey, Locale.forLanguageTag(lang)) == t.labelKey } }.map { "$lang: ${it.id}" }
        }
        assertEquals(12, languages.size)
        assertEquals(emptyList<String>(), missing)
    }

    @Test fun interpolation() {
        val text = i18n.t("messages.access.keyRequired", Locale.ENGLISH, mapOf("machine" to "box"))
        assertEquals(
            "Enter box's API key in Settings → Access. It is shown when it is created, and box keeps it in its .env file as GUAARDVARK_API_KEY.",
            text,
        )
    }

    @Test fun cldrPluralsThroughIcu() {
        val ru = Locale.forLanguageTag("ru")
        assertEquals("1 элемент", i18n.t("documents.folder.itemCount", ru, mapOf("count" to 1)))
        assertEquals("21 элемент", i18n.t("documents.folder.itemCount", ru, mapOf("count" to 21)))
        assertEquals("3 элементов", i18n.t("documents.folder.itemCount", ru, mapOf("count" to 3)))
        assertEquals("5 элементов", i18n.t("documents.folder.itemCount", ru, mapOf("count" to 5)))
        val pl = Locale.forLanguageTag("pl")
        assertEquals("2 elementów", i18n.t("documents.folder.itemCount", pl, mapOf("count" to 2)))
        assertEquals("1 個のアイテム", i18n.t("documents.folder.itemCount", Locale.JAPANESE, mapOf("count" to 1)))
        // Russian has no _other for a fraction: falls back to English _other.
        assertEquals("1.5 items", i18n.t("documents.folder.itemCount", ru, mapOf("count" to 1.5)))
    }

    @Test fun languageFolders() {
        assertEquals("pt-BR", i18n.languageFor(Locale.forLanguageTag("pt-BR")))
        assertEquals("pt-BR", i18n.languageFor(Locale.forLanguageTag("pt")))
        assertEquals("zh-CN", i18n.languageFor(Locale.forLanguageTag("zh-Hans-CN")))
        assertEquals("de", i18n.languageFor(Locale.forLanguageTag("de-AT")))
        assertEquals("en", i18n.languageFor(Locale.forLanguageTag("sv")))
    }

    @Test fun fallbacks() {
        val small = I18n(
            open = { p ->
                when (p) {
                    "locales/en/a.json" -> """{"x": "English {{n}}", "y_zero": "none", "y_other": "{{count}} things"}"""
                    "locales/de/a.json" -> """{"z": "nur Deutsch"}"""
                    else -> null
                }?.byteInputStream()
            },
            available = listOf("en", "de"),
        )
        assertEquals("English 3", small.t("a.x", Locale.GERMAN, mapOf("n" to 3)))
        assertEquals("nur Deutsch", small.t("a.z", Locale.GERMAN))
        assertEquals("a.missing", small.t("a.missing", Locale.GERMAN))
        assertEquals("none", small.t("a.y", Locale.ENGLISH, mapOf("count" to 0)))
        assertEquals("2 things", small.t("a.y", Locale.ENGLISH, mapOf("count" to 2)))
        assertEquals("English {{n}}", small.t("a.x", Locale.ENGLISH))
    }

    /** The plural strings the MOB-8 screens use (Film Crew's flagged shots), in the three plural-heavy locales. */
    @Test fun newScreenPluralsInJapanesePolishAndRussian() {
        val key = "filmCrew.storyboard.flaggedCount"
        val pl = Locale.forLanguageTag("pl")
        assertEquals("1 ujęcie zostało oznaczone przez kuratora:", i18n.t(key, pl, mapOf("count" to 1)))
        assertEquals("3 ujęcia zostało oznaczonych przez kuratora:", i18n.t(key, pl, mapOf("count" to 3)))
        assertEquals("5 ujęć zostało oznaczonych przez kuratora:", i18n.t(key, pl, mapOf("count" to 5)))
        assertEquals("22 ujęcia zostało oznaczonych przez kuratora:", i18n.t(key, pl, mapOf("count" to 22)))
        val ru = Locale.forLanguageTag("ru")
        assertEquals("1 кадр был отмечен куратором:", i18n.t(key, ru, mapOf("count" to 1)))
        assertEquals("21 кадр был отмечен куратором:", i18n.t(key, ru, mapOf("count" to 21)))
        assertEquals("2 кадров было отмечено куратором:", i18n.t(key, ru, mapOf("count" to 2)))
        assertEquals("11 кадров было отмечено куратором:", i18n.t(key, ru, mapOf("count" to 11)))
        // Japanese has one form for every count.
        assertEquals("キュレーターにより以下の1のショットにフラグが立てられました：", i18n.t(key, Locale.JAPANESE, mapOf("count" to 1)))
        assertEquals("キュレーターにより以下の4のショットにフラグが立てられました：", i18n.t(key, Locale.JAPANESE, mapOf("count" to 4)))
        // The shell's words come from the web UI in each language.
        assertEquals("ホーム", i18n.t("navigation.workspaces.home", Locale.JAPANESE))
        assertEquals("Strona główna", i18n.t("navigation.workspaces.home", pl))
        assertEquals("Главная", i18n.t("navigation.workspaces.home", ru))
    }
}
