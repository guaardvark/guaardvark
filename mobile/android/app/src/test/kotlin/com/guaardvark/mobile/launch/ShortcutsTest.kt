package com.guaardvark.mobile.launch

import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.MainActivity
import com.guaardvark.mobile.notify.Notifier
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Tiles and the widget open a screen by name and carry nothing else. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ShortcutsTest {
    private val context = ApplicationProvider.getApplicationContext<android.content.Context>()

    @Test fun eachShortcutOpensItsScreenWithOnlyTheRouteName() {
        val intents = Shortcut.entries.map { it.intent(context) }
        assertEquals(listOf("chat/new", "voice", "create"), intents.map { it.getStringExtra(Notifier.EXTRA_ROUTE) })
        intents.forEach { i ->
            assertEquals(MainActivity::class.java.name, i.component?.className)
            assertEquals(setOf(Notifier.EXTRA_ROUTE), i.extras!!.keySet())
        }
        // Distinct data, so the system keeps one PendingIntent per shortcut.
        assertEquals(3, intents.map { it.data }.toSet().size)
    }
}
