package com.guaardvark.mobile.ui.chat

import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.getValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.hasText
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.chat.ApprovalAnswer
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.answer
import com.guaardvark.mobile.chat.reduce
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.event
import com.guaardvark.mobile.net.HistoryDto
import com.guaardvark.mobile.net.PlanDto
import com.guaardvark.mobile.net.SocketState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The chat screen against turns built from the backend's own event payloads. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ChatScreenTest {
    @get:Rule val rule = createComposeRule()

    private fun turn(vararg events: Pair<String, String>) =
        events.fold(ChatTurn(requestId = "r1")) { t, (n, f) -> reduce(t, event(n, f)) }

    private fun show(state: ChatUiState, actions: ChatActions = ChatActions()) =
        rule.setContent { WithWebStrings { ChatContent(state, actions) } }

    @Test fun streamedTextAndApprovalCardWithTheWebUisChoices() {
        var answered: Triple<String, String?, ApprovalAnswer>? = null
        val live = turn("chat:token" to "chat_token.json", "chat:token" to "chat_token_2.json",
            "chat:tool_call" to "chat_tool_call_python.json", "chat:tool_approval_request" to "chat_tool_approval_request.json")
        show(
            ChatUiState(sessionId = "s1", items = listOf(ChatItem.User("u1", "Run the check")), live = live, socket = SocketState.Connected),
            ChatActions(answer = { tc, card, a -> answered = Triple(tc.tool, card.approvalId, a) }),
        )
        rule.onNodeWithTag("chatList").performScrollToNode(hasText("Hello"))
        rule.onNodeWithText("Hello").assertExists()
        rule.onNodeWithText("Waiting for your approval...").assertExists()
        rule.onNodeWithTag("tool-approval-card").assertIsDisplayed()
        rule.onNodeWithText("Always approve").assertIsDisplayed()
        rule.onNodeWithText("Reject").assertIsDisplayed()
        rule.onNodeWithText("Approve").performClick()
        assertEquals(Triple("execute_python", "a1", ApprovalAnswer.APPROVED), answered)
        rule.onNodeWithTag("stop").assertIsDisplayed()
    }

    @Test fun consentCardOffersOnlyConsentOrDecline() {
        show(ChatUiState(sessionId = "s1", live = turn("chat:tool_approval_request" to "chat_tool_approval_request_consent.json")))
        rule.onNodeWithTag("consent-approval-card").assertIsDisplayed()
        rule.onNodeWithText("I have the right to use this likeness").assertIsDisplayed()
        rule.onNodeWithText("Decline").assertIsDisplayed()
        rule.onNodeWithText("Always approve").assertDoesNotExist()
    }

    @Test fun warningIsShownOnTheCard() {
        show(ChatUiState(sessionId = "s1", live = turn("chat:tool_approval_request" to "chat_tool_approval_request_warning.json")))
        rule.onNodeWithText("This change adds a network call.").assertIsDisplayed()
    }

    @Test fun answeredCardHasNoButtonsAndAnIgnoredAnswerSaysWhy() {
        val asked = turn("chat:tool_approval_request" to "chat_tool_approval_request.json")
        show(ChatUiState(sessionId = "s1", live = reduce(answer(asked, "a1", ApprovalAnswer.APPROVED), event("chat:tool_approval_ignored", "chat_tool_approval_ignored.json"))))
        rule.onNodeWithText("Always approve").assertDoesNotExist()
        rule.onNodeWithTag("approvalIgnored").assertIsDisplayed()
        rule.onNodeWithText("No approval card matching this answer is waiting.").assertIsDisplayed()
    }

    @Test fun planCardOffersWhatPlanCardJsOffers() {
        var approved: Pair<String, String>? = null
        var rejected = false
        val withPlan = turn("chat:complete" to "chat_complete_plan.json")
        show(ChatUiState(sessionId = "s1", items = listOf(ChatItem.Assistant("a", withPlan))),
            ChatActions(plan = PlanActions(approve = { p, m -> approved = p.id to m }, reject = { rejected = true })))
        listOf("Waiting for your approval", "Approve", "Keep planning", "Edit", "Reject").forEach {
            rule.onNodeWithTag("chatList").performScrollToNode(hasText(it))
            rule.onNodeWithText(it).assertIsDisplayed()
        }
        rule.onNodeWithText("Approve and allow its actions").performClick()
        assertEquals("p1" to "allow_plan_tools", approved)
        rule.onNodeWithText("Reject").performClick()
        assertTrue(rejected)
    }

    @Test fun pausedPlanOffersRetrySkipReplanDrop() {
        val plan: PlanDto = decode<com.guaardvark.mobile.net.PlanEnvelope>("plan_get.json").plan!!.copy(status = "paused", pausedReason = "step_failed")
        var cont: String? = null
        show(ChatUiState(sessionId = "s1", items = listOf(ChatItem.Assistant("a", ChatTurn(status = com.guaardvark.mobile.chat.TurnStatus.COMPLETE, plan = plan)))),
            ChatActions(plan = PlanActions(cont = { _, a -> cont = a })))
        rule.onNodeWithText("Paused: a step failed").assertIsDisplayed()
        rule.onNodeWithText("Plan the rest again").assertIsDisplayed()
        rule.onNodeWithText("Drop the rest").assertIsDisplayed()
        rule.onNodeWithText("Skip the step").performClick()
        assertEquals("skip", cont)
        rule.onNodeWithText("Retry the step").performClick()
        assertEquals("retry", cont)
    }

    @Test fun historyIndicatorsAndErrors() {
        val history = historyToItems(decode<HistoryDto>("history.json").messages)
        val self = turn("chat:complete" to "chat_complete_self_analysis.json")
        val failed = turn("chat:error" to "chat_error.json")
        show(ChatUiState(sessionId = "s1", items = history + ChatItem.Assistant("x", self) + ChatItem.Assistant("y", failed),
            socket = SocketState.Refused("Connection rejected by server", keySaved = false)))
        rule.onNodeWithTag("chatList").performScrollToNode(hasText("Find my invoice"))
        rule.onNodeWithText("Find my invoice").assertExists()
        rule.onNodeWithText("Connection rejected by server").assertIsDisplayed()
        rule.onNodeWithText("Add the API key here").assertIsDisplayed()
        listOf("Response reached the output limit.", "Assembled from tool results", "Error: Ollama is not running.").forEach {
            rule.onNodeWithTag("chatList").performScrollToNode(hasText(it, substring = true))
            rule.onNodeWithText(it, substring = true).assertIsDisplayed()
        }
    }

    @Test fun composerSendsTheText() {
        var sent: String? = null
        show(ChatUiState(sessionId = "s1"), ChatActions(send = { sent = it }))
        rule.onNodeWithTag("composer").performTextInput("hello machine")
        rule.onNodeWithTag("send").performClick()
        assertEquals("hello machine", sent)
    }

    @Test fun aLostConnectionSaysSoAndOffersToTryAgain() {
        var reconnects = 0
        show(ChatUiState(sessionId = "s1", socket = SocketState.Lost), ChatActions(reconnect = { reconnects++ }))
        rule.onNodeWithTag("socketLost").assertIsDisplayed()
        rule.onNodeWithText("Lost the live connection to the machine.").assertIsDisplayed()
        rule.onNodeWithText("Try again").performClick()
        assertEquals(1, reconnects)
    }

    @Test fun withNoComputerTheTextStaysAndTheScreenSaysWhy() {
        var sent: String? = null
        var add = false
        show(ChatUiState(noMachine = true), ChatActions(send = { sent = it }, addMachine = { add = true }))
        rule.onNodeWithTag("composer").performTextInput("Plan the garden")
        rule.onNodeWithTag("needsMachine").assertDoesNotExist()
        rule.onNodeWithTag("send").performClick()
        assertEquals(null, sent)
        rule.onNodeWithText("Plan the garden").assertExists()
        rule.onNodeWithText("Add your computer first. Your message stays here until then.").assertExists()
        rule.onNodeWithTag("addComputer").performClick()
        assertTrue(add)
    }

    @Test fun aNewChatOffersThreeStartersAndSendsTheOneTapped() {
        var sent: String? = null
        show(ChatUiState(sessionId = "s1"), ChatActions(send = { sent = it }))
        rule.onNodeWithText("What can you do?").assertExists()
        rule.onNodeWithText("Help me plan my week").assertExists()
        rule.onNodeWithText("Make a picture of a red roadster at dusk").performClick()
        assertEquals("Make a picture of a red roadster at dusk", sent)
    }

    @Test fun aChatWithMessagesHasNoStarters() {
        show(ChatUiState(sessionId = "s1", items = listOf(ChatItem.User("u1", "Hi"))))
        rule.onNodeWithTag("chatStarters").assertDoesNotExist()
    }

    @Test fun anUnsentMessageComesBackBeforeWhatWasTypedSince() {
        var state by mutableStateOf(ChatUiState(sessionId = "s1"))
        rule.setContent { WithWebStrings { ChatContent(state, ChatActions(consumeUnsent = { state = state.copy(unsent = null) })) } }
        rule.onNodeWithTag("composer").performTextInput("and the second part")
        state = state.copy(unsent = "The first part")
        rule.waitForIdle()
        rule.onNodeWithText("The first part\nand the second part").assertExists()
        assertEquals(null, state.unsent)
    }
}
