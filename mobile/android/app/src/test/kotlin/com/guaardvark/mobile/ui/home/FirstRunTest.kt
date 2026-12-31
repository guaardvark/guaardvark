package com.guaardvark.mobile.ui.home

import android.app.Application
import android.content.Context
import android.content.Intent
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.ui.create.CommonActions
import com.guaardvark.mobile.ui.create.CreateCommon
import com.guaardvark.mobile.ui.create.CreateHost
import com.guaardvark.mobile.ui.create.CreateNav
import com.guaardvark.mobile.ui.create.ImageCreateContent
import com.guaardvark.mobile.ui.create.ImageCreateState
import com.guaardvark.mobile.ui.create.LocalCreateHost
import com.guaardvark.mobile.ui.create.Tracked
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

/** What a person without a machine, or with a new one, is offered first. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class FirstRunTest {
    @get:Rule val rule = createComposeRule()
    private val app: Application = ApplicationProvider.getApplicationContext()

    @Test fun theInstallLinkGoesToTheComputerThroughTheShareSheet() {
        rule.setContent { WithWebStrings { GetGuaardvarkDialog(onDismiss = {}) } }
        rule.onNodeWithTag("getSendLink").performClick()
        val chooser = shadowOf(app).nextStartedActivity
        assertEquals(Intent.ACTION_CHOOSER, chooser.action)
        @Suppress("DEPRECATION") val sent = chooser.getParcelableExtra<Intent>(Intent.EXTRA_INTENT)!!
        assertTrue(sent.getStringExtra(Intent.EXTRA_TEXT)!!.endsWith(GUAARDVARK_SITE))
    }

    @Test fun aRatingIsAskedForOnceAfterThreeDifferentRenders() {
        repeat(5) { RatePrompt.finished(app, "same") }
        RatePrompt.finished(app, "second")
        assertFalse(RatePrompt.due(app))
        RatePrompt.finished(app, "third")
        assertTrue(RatePrompt.due(app))
        rule.setContent { WithWebStrings { RateCard() } }
        rule.onNodeWithTag("rateYes").performClick()
        assertEquals("market", shadowOf(app).nextStartedActivity.data!!.scheme)
        rule.onNodeWithTag("rateCard").assertDoesNotExist()
        RatePrompt.finished(app, "fourth")
        assertFalse(RatePrompt.due(app))
    }

    private val running = Tracked("ImageBatch_2", "a harbor at dusk", status = "running", percent = 40)

    private fun show(t: Tracked, host: CreateHost) = rule.setContent {
        CompositionLocalProvider(LocalCreateHost provides host) {
            WithWebStrings { ImageCreateContent(CreateCommon(tracked = listOf(t)), ImageCreateState(), CommonActions(), {}, {}, CreateNav()) }
        }
    }

    @Test @Config(sdk = [30]) fun aRunningRenderCanBeFollowed() {
        val followed = mutableListOf<String>()
        show(running, CreateHost(follow = { followed += it; true }))
        rule.onNodeWithTag("tellMe").performScrollTo().performClick()
        rule.waitForIdle()
        assertEquals(listOf(running.id), followed)
        rule.onNodeWithTag("tellMeAnswer").assertExists()
        rule.onNodeWithTag("tellMe").assertDoesNotExist()
    }

    @Test fun theDemoSaysItsResultIsASampleAndNeverCountsIt() {
        show(Tracked("ImageBatch_1", "a harbor at dusk", status = "completed"), CreateHost(demo = true))
        rule.onNodeWithTag("demoSample").assertExists()
        rule.onNodeWithTag("tellMe").assertDoesNotExist()
        assertTrue(app.getSharedPreferences("gx_rate", Context.MODE_PRIVATE).all.isEmpty())
    }
}
