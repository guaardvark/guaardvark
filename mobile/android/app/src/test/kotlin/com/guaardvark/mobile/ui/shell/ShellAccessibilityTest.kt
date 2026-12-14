package com.guaardvark.mobile.ui.shell

import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertContentDescriptionEquals
import androidx.compose.ui.test.assertHeightIsAtLeast
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertWidthIsAtLeast
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.WithWebStrings
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The shell as TalkBack and large text meet it: spoken labels, roles, touch targets, 200 % text. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ShellAccessibilityTest {
    @get:Rule val rule = createComposeRule()

    private fun role(r: Role) = SemanticsMatcher.expectValue(SemanticsProperties.Role, r)

    @Test fun everyBottomBarItemAndThePlusHaveASpokenLabel() {
        rule.setContent { WithWebStrings { ShellBottomBar(BottomTab.CHAT, {}, {}) } }
        rule.onNodeWithTag("bar-HOME").assertContentDescriptionEquals("Home").assert(role(Role.Tab))
        rule.onNodeWithTag("bar-CHAT").assertContentDescriptionEquals("Chat").assertIsSelected()
        rule.onNodeWithTag("bar-MEDIA").assertContentDescriptionEquals("Media")
        rule.onNodeWithTag("bar-ACTIVITY").assertContentDescriptionEquals("Activity")
        rule.onNodeWithTag("create").assertContentDescriptionEquals("Create").assert(role(Role.Button))
            .assertWidthIsAtLeast(48.dp).assertHeightIsAtLeast(48.dp)
    }

    @Test fun topBarBackAndMenuAreLabelledAndTabsAreTabs() {
        rule.setContent {
            WithWebStrings {
                Column {
                    ShellTopBar("Studio", onBack = null, onMenu = {}, trailing = {})
                    ShellTopTabs(Workspaces.byId(Workspaces.CHAT).tabs, "chat") {}
                }
            }
        }
        rule.onNodeWithTag("logoMenu").assertWidthIsAtLeast(48.dp).assert(role(Role.Button))
        rule.onNodeWithTag("tab-chat").assert(role(Role.Tab)).assertIsSelected().assertHeightIsAtLeast(48.dp)
    }

    @Test fun backArrowIsSpoken() {
        rule.setContent { WithWebStrings { ShellTopBar("Chat", onBack = {}, onMenu = {}, trailing = {}) } }
        rule.onNodeWithContentDescription("Back").assertExists()
    }

    @Test fun tabsGrowWithTwoHundredPercentText() {
        rule.setContent {
            val d = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(d.density, fontScale = 2f)) {
                WithWebStrings { ShellTopTabs(Workspaces.byId(Workspaces.CHAT).tabs, "chat") {} }
            }
        }
        // 15 sp at 200 % is about 40 dp of line height plus the 3 dp indicator: the cell grows past 48 dp.
        rule.onNodeWithTag("tab-chat").assertHeightIsAtLeast(48.dp)
        rule.onNodeWithText("Voice").assertExists()
    }
}
