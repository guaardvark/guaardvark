package com.guaardvark.mobile.ui.agent

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.agent.AttemptState
import com.guaardvark.mobile.agent.LearningEvent
import com.guaardvark.mobile.agent.reduceAttempt
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.net.DemonstrationsDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class AgentScreenTest {
    @get:Rule val rule = createComposeRule()
    private fun ev(name: String, file: String) = LearningEvent.parse(name, fixture("events/$file"))!!
    private fun show(state: AgentUiState, actions: AgentActions = AgentActions()) =
        rule.setContent { WithWebStrings { AgentContent(state, actions) } }

    @Test fun displayNotRunningInTheWebUisWords() {
        show(AgentUiState(displayReady = true, problem = CaptureProblem.NOT_RUNNING))
        rule.onNodeWithText("Agent display not running").assertExists()
        rule.onNodeWithText("2fps", substring = true).assertExists()
    }

    @Test fun questionWithOptionsAnswers() {
        var answer: String? = null
        show(AgentUiState(question = ev("agent:learning_question", "agent_learning_question.json") as LearningEvent.Question),
            AgentActions(answer = { answer = it }))
        rule.onNodeWithText("Clarification").assertExists()
        rule.onNodeWithText("Which field holds the date?").assertExists()
        rule.onNodeWithText("The second").performScrollTo().performClick()
        assertEquals("The second", answer)
    }

    @Test fun guidedStepConfirmAndCorrect() {
        var confirmed = false
        var corrected = false
        val a = reduceAttempt(AttemptState("Open mail", "guided", 5), ev("agent:step_preview", "agent_step_preview.json"))
        show(AgentUiState(attempt = a), AgentActions(confirm = { confirmed = true }, correct = { corrected = true }))
        rule.onNodeWithText("Step 3 of 5").assertExists()
        rule.onNodeWithText("click: Search box").assertExists()
        rule.onNodeWithTag("stepConfirm").performScrollTo().performClick()
        rule.onNodeWithTag("stepCorrect").performScrollTo().performClick()
        assertTrue(confirmed && corrected)
    }

    @Test fun aStepThatRanAsksDidItWork() {
        val verdicts = mutableListOf<String>()
        val a = reduceAttempt(AttemptState("Open mail", "guided", 5), ev("agent:step_review", "agent_step_review.json"))
        show(AgentUiState(attempt = a), AgentActions(review = { verdicts += it }))
        rule.onNodeWithText("Did this step work?").assertExists()
        rule.onNodeWithText("the box did not take focus", substring = true).assertExists()
        rule.onNodeWithText("type: the search words", substring = true).assertExists()
        rule.onNodeWithTag("stepWorked").performScrollTo().performClick()
        rule.onNodeWithTag("stepRetry").performScrollTo().performClick()
        rule.onNodeWithTag("stepStop").performScrollTo().performClick()
        assertEquals(listOf("ok", "retry", "stop"), verdicts)
    }

    @Test fun completedAttemptAndDemos() {
        val done = reduceAttempt(AttemptState("Open mail", "guided", 5), ev("agent:attempt_complete", "agent_attempt_complete.json"))
        show(AgentUiState(attempt = done))
        rule.onNodeWithText("Success!").assertExists()
        rule.onNodeWithText("5 of 5 steps completed").assertExists()
    }

    @Test fun demonstrationsListAttempts() {
        var attempted: Int? = null
        val demos = decode<DemonstrationsDto>("demonstrations.json").demonstrations
        show(AgentUiState(demos = demos), AgentActions(attempt = { attempted = it.id }))
        rule.onNodeWithText("Open mail").assertExists()
        rule.onNodeWithText("Agent attempts this demo").performScrollTo().performClick()
        assertEquals(1, attempted)
    }
}
