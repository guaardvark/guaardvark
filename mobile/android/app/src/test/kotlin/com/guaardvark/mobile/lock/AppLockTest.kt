package com.guaardvark.mobile.lock

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.ui.common.StrongAuth
import com.guaardvark.mobile.ui.common.StrongAuthResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class AppLockTest {
    @get:Rule val rule = createComposeRule()

    @Test fun locksAtColdStartAndAfterTheChosenTimeOnly() {
        val on = AppSettings(appLock = true, lockAfterSeconds = 60)
        assertFalse(lockNeeded(AppSettings(), null, 0))
        assertTrue(lockNeeded(on, null, 0))
        assertFalse(lockNeeded(on, 1_000, 60_999))
        assertTrue(lockNeeded(on, 1_000, 61_000))
        assertTrue(lockNeeded(on.copy(lockAfterSeconds = 0), 1_000, 1_000))
    }

    @Test fun asksAtOnceAndOpensOnlyWhenPassed() {
        val answers = ArrayDeque(listOf(StrongAuthResult.FAILED, StrongAuthResult.PASSED))
        var asked = 0
        var unlocked = 0
        val auth = StrongAuth { _, _, done -> asked++; done(answers.removeFirst()) }
        rule.setContent { LockScreen(checking = false, onUnlocked = { unlocked++ }, auth = auth) }
        rule.waitForIdle()
        assertEquals(1, asked)
        assertEquals(0, unlocked)
        rule.onNodeWithTag("unlock").performClick()
        assertEquals(1, unlocked)
    }

    @Test fun aPhoneWithoutAScreenLockSaysSoAndCanOpen() {
        var unlocked = false
        rule.setContent { LockScreen(checking = false, onUnlocked = { unlocked = true }, auth = { _, _, done -> done(StrongAuthResult.UNAVAILABLE) }) }
        rule.onNodeWithText("This phone has no screen lock", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Open").performClick()
        assertTrue(unlocked)
    }
}
