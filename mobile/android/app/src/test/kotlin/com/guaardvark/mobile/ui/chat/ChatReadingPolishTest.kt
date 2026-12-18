package com.guaardvark.mobile.ui.chat

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.UriHandler
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performFirstLinkClick
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.ToolCallState
import com.guaardvark.mobile.chat.TurnStatus
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Reading polish in chat: code block labels, truncation notice, copy actions and tappable links. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ChatReadingPolishTest {
    @get:Rule val rule = createComposeRule()

    private fun clipboardText(): String? {
        val cm = ApplicationProvider.getApplicationContext<Context>()
            .getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        return cm.primaryClip?.getItemAt(0)?.text?.toString()
    }

    @Test
    fun codeBlockShowsLanguageAndCopiesWithFeedback() {
        rule.setContent {
            WithWebStrings {
                MarkdownText("```kotlin\nfun greet() = \"hi\"\n```", Color.Black)
            }
        }
        rule.onNodeWithTag("codeLanguage").assertTextEquals("kotlin")
        rule.onNodeWithTag("codeCopy").performClick()
        rule.onNodeWithText("Copied").assertExists()
        assertEquals("fun greet() = \"hi\"", clipboardText())
    }

    @Test
    fun longCodeBlockExplainsTruncationAndCopiesFullText() {
        val full = "x".repeat(CODE_DISPLAY_LIMIT) + "END_OF_BLOCK"
        rule.setContent {
            WithWebStrings {
                CodeBlock(full, "python")
            }
        }
        rule.onNodeWithTag("codeLanguage").assertTextEquals("python")
        rule.onNodeWithTag("codeTruncated").assertExists()
        rule.onNodeWithText("END_OF_BLOCK", substring = true).assertDoesNotExist()
        rule.onNodeWithTag("codeCopy").performClick()
        rule.onNodeWithText("Copied").assertExists()
        assertEquals(full, clipboardText())
    }

    @Test
    fun markdownAndBareHttpsLinksOpenInBrowser() {
        val opened = mutableListOf<String>()
        val handler = object : UriHandler {
            override fun openUri(uri: String) {
                opened += uri
            }
        }
        rule.setContent {
            WithWebStrings {
                CompositionLocalProvider(LocalUriHandler provides handler) {
                    Column {
                        MarkdownText("Read [the guide](https://example.org/guide) now.", Color.Black)
                        MarkdownText("Or visit https://example.org/docs.", Color.Black)
                    }
                }
            }
        }
        rule.onNodeWithText("Read the guide now.").performFirstLinkClick()
        rule.onNodeWithText("Or visit https://example.org/docs.").performFirstLinkClick()
        assertEquals(listOf("https://example.org/guide", "https://example.org/docs"), opened)
    }

    @Test
    fun assistantReplyCopyCopiesOnlyReplyTextNotToolCards() {
        val turn = ChatTurn(
            requestId = "r1",
            status = TurnStatus.COMPLETE,
            content = "Here is the answer.",
            toolCalls = listOf(
                ToolCallState(
                    tool = "search_documents",
                    params = null,
                    pending = false,
                    success = true,
                    output = "TOOL_OUTPUT_NOT_COPIED",
                ),
            ),
        )
        rule.setContent {
            WithWebStrings {
                AssistantTurn(turn, onAnswer = { _, _, _ -> }, plan = PlanActions())
            }
        }
        rule.onNodeWithTag("replyCopy").performClick()
        rule.onNodeWithText("Copied").assertExists()
        assertEquals("Here is the answer.", clipboardText())
    }

    @Test
    fun unfinishedAndEmptyRepliesHideCopyAction() {
        val streaming = ChatTurn(requestId = "r1", status = TurnStatus.STREAMING, content = "Halfway...")
        val toolOnly = ChatTurn(
            requestId = "r2",
            status = TurnStatus.COMPLETE,
            content = "",
            toolCalls = listOf(ToolCallState(tool = "search_documents", params = null, pending = false, success = true)),
        )
        rule.setContent {
            WithWebStrings {
                Column {
                    AssistantTurn(streaming, onAnswer = { _, _, _ -> }, plan = PlanActions())
                    AssistantTurn(toolOnly, onAnswer = { _, _, _ -> }, plan = PlanActions())
                }
            }
        }
        rule.onNodeWithTag("replyCopy").assertDoesNotExist()
    }

    @Test
    fun codeFenceAndUrlHelpersHandleEdgeCases() {
        assertEquals("kotlin" to "val x = 1", splitCodeFence("kotlin\nval x = 1\n"))
        assertEquals(null to "plain", splitCodeFence("\nplain\n"))
        assertEquals(null to "one line", splitCodeFence("one line"))
        assertEquals("https://example.org/a" to ".", trimBareUrl("https://example.org/a."))
        assertEquals("https://example.org/Foo_(bar)" to ").", trimBareUrl("https://example.org/Foo_(bar))."))
        assertTrue(trimBareUrl("https://example.org/a?x=1&y=2").second.isEmpty())
    }
}
