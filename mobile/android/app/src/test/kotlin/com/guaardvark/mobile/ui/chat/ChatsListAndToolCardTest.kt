package com.guaardvark.mobile.ui.chat

import org.junit.Assert.assertTrue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.chat.ToolCallState
import com.guaardvark.mobile.data.ChatSessionEntity
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ChatsListAndToolCardTest {
    @get:Rule val rule = createComposeRule()

    private fun session(id: String, preview: String) = ChatSessionEntity(
        machineId = "m1", sessionId = id, preview = preview, responsePreview = "", mode = "chat",
        messageCount = 2, lastActivity = null, createdAt = null,
    )

    private val sessions = listOf(session("s1", "Storyboard for the harbor song"), session("s2", "Index the brand guide"))

    /** A press and hold picks a chat; the bar then archives or deletes, and Delete asks first. */
    @Test fun pressAndHoldPicksChatsThenArchiveOrDelete() {
        var archived: Pair<Collection<String>, Boolean>? = null
        var deleted: Collection<String>? = null
        rule.setContent {
            WithWebStrings {
                ChatsContent(sessions, emptySet(), null, false, ChatsActions(
                    archive = { ids, on -> archived = ids to on }, delete = { deleted = it },
                ))
            }
        }
        rule.onNodeWithTag("selectionBar").assertDoesNotExist()
        rule.onNodeWithTag("chat-s1").performTouchInput { longClick() }
        rule.onNodeWithTag("selectionBar").assertExists()
        rule.onNodeWithText("1 selected").assertExists()
        // With one picked, a tap picks another instead of opening it.
        rule.onNodeWithTag("chat-s2").performClick()
        rule.onNodeWithText("2 selected").assertExists()
        rule.onNodeWithTag("deletePicked").performClick()
        rule.onNodeWithText("Delete 2 chats?").assertExists()
        rule.onNodeWithTag("confirmDeleteChats").performClick()
        assertEquals(setOf("s1", "s2"), deleted?.toSet())

        rule.onNodeWithTag("chat-s1").performTouchInput { longClick() }
        rule.onNodeWithTag("archivePicked").performClick()
        assertEquals(setOf("s1") to true, archived?.let { it.first.toSet() to it.second })
        rule.onNodeWithTag("archiveUndoBar").assertExists()
    }

    /** Archived chats leave the main list and are one tap away under Archived. */
    @Test fun archivedChatsHaveTheirOwnList() {
        var opened: String? = null
        rule.setContent { WithWebStrings { ChatsContent(sessions, setOf("s2"), null, false, ChatsActions(open = { opened = it })) } }
        rule.onNodeWithText("Index the brand guide").assertDoesNotExist()
        rule.onNodeWithTag("chatsArchived").performClick()
        rule.onNodeWithText("Index the brand guide").assertExists()
        rule.onNodeWithText("Storyboard for the harbor song").assertDoesNotExist()
        rule.onNodeWithTag("chat-s2").performClick()
        assertEquals("s2", opened)
    }

    /** A running generation reads as what it is making, with a bar; its parameters are not on the card. */
    @Test fun aRunningToolReadsInWordsNotJson() {
        val tc = ToolCallState(
            tool = "generate_video",
            params = buildJsonObject { put("prompt", JsonPrimitive("A tram crossing Neon Harbor at dusk")); put("num_frames", JsonPrimitive(81)) },
            pending = true,
            outputChunks = "{\"progress\": 0.4}",
        )
        rule.setContent { WithWebStrings { ToolCard(tc) { _, _, _ -> } } }
        rule.onNodeWithText("Generate video").assertExists()
        rule.onNodeWithTag("toolSubject").assertExists()
        rule.onNodeWithText("A tram crossing Neon Harbor at dusk").assertExists()
        rule.onNodeWithTag("toolWorking").assertExists()
        rule.onNodeWithText("num_frames", substring = true).assertDoesNotExist()
        // A tap on the card opens nothing; Technical details does.
        rule.onNodeWithText("Generate video").performClick()
        rule.onNodeWithText("num_frames", substring = true).assertDoesNotExist()
        rule.onNodeWithTag("toolDetails").performClick()
        rule.onNodeWithText("num_frames", substring = true).assertExists()
    }

    @Test fun plainWordsHelpers() {
        assertEquals("Generate video", toolTitle("generate_video"))
        assertEquals(null, lastPlainLine("{\"a\":1}"))
        assertEquals("Rendering clip 2 of 4", lastPlainLine("Starting\nRendering clip 2 of 4\n"))
        assertEquals(listOf("Num frames" to "81"), paramLines(buildJsonObject { put("num_frames", JsonPrimitive(81)); put("nested", buildJsonObject { }) }))
    }

    @Test fun anEmptyListOffersANewChatOnceTheMachineAnswered() {
        var created = false
        var loaded by mutableStateOf(false)
        rule.setContent { WithWebStrings { ChatsContent(emptyList(), emptySet(), null, false, ChatsActions(create = { created = true }), loaded) } }
        rule.onNodeWithTag("chatsEmpty").assertDoesNotExist()
        loaded = true
        rule.onNodeWithText("No chats yet").assertExists()
        rule.onNodeWithTag("newChat").performClick()
        assertTrue(created)
    }
}
