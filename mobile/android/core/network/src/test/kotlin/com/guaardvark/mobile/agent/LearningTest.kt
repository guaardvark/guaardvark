package com.guaardvark.mobile.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Payloads from backend/socketio_events.py's emit_learning_* / emit_step_* helpers. */
class LearningTest {
    private fun ev(name: String, file: String) =
        LearningEvent.parse(name, LearningTest::class.java.getResource("/fixtures/events/$file")!!.readText())!!

    @Test fun guidedAttemptFlow() {
        var a = AttemptState("Open mail", "guided", totalSteps = 5)
        a = reduceAttempt(a, ev("agent:step_preview", "agent_step_preview.json"))
        assertTrue(a.canConfirm)
        assertEquals("click: Search box", a.stepDescription)
        assertEquals(2, a.stepIndex)
        a = reduceAttempt(a, ev("agent:step_executed", "agent_step_executed.json"))
        assertFalse(a.canConfirm)
        assertEquals(3, a.stepIndex)
        a = reduceAttempt(a, ev("agent:attempt_complete", "agent_attempt_complete.json"))
        assertTrue(a.complete && a.success)
        assertEquals(5, a.stepsCompleted)
        assertFalse("only guided attempts ask", reduceAttempt(AttemptState("x", "supervised", 5), ev("agent:step_preview", "agent_step_preview.json")).canConfirm)
    }

    @Test fun packetsMatchTheHandlers() {
        assertEquals("""{"step_index":2}""", stepConfirm(2).toString())
        val correct = stepCorrect(2)
        assertEquals(2, correct.getInt("step_index"))
        assertEquals(0, correct.getJSONObject("correction").length())
        val q = ev("agent:learning_question", "agent_learning_question.json") as LearningEvent.Question
        assertEquals(listOf("The first", "The second"), q.options)
        val answer = learningAnswer(q.questionId, "The first")
        assertEquals(3, answer.getInt("question_id"))
        assertEquals("The first", answer.getString("answer"))
        assertEquals(4, (ev("agent:learning_mode_stopped", "agent_learning_mode_stopped.json") as LearningEvent.Stopped).stepCount)
    }

    @Test fun aStepThatRanWaitsForAVerdict() {
        var a = AttemptState("Open mail", "guided", totalSteps = 5)
        a = reduceAttempt(a, ev("agent:step_review", "agent_step_review.json"))
        assertTrue(a.canReview)
        assertFalse(a.canConfirm)
        val r = a.review!!
        assertEquals(2, r.stepIndex)
        assertFalse(r.machineSuccess)
        assertEquals("the box did not take focus", r.error)
        assertEquals("type: the search words", r.nextDescription)
        assertEquals("Search box", a.stepDescription)
        a = reduceAttempt(a, ev("agent:step_signed", "agent_step_signed.json"))
        assertFalse(a.canReview)
        val again = reduceAttempt(reduceAttempt(AttemptState("x", "guided", 5), ev("agent:step_review", "agent_step_review.json")),
            ev("agent:attempt_complete", "agent_attempt_complete.json"))
        assertFalse("a finished attempt asks nothing", again.canReview)
    }

    @Test fun theVerdictNamesItsStep() {
        assertEquals("""{"step_index":2,"verdict":"ok"}""", stepVerdict(2, "ok").toString())
        assertEquals("retry", stepVerdict(2, "retry").getString("verdict"))
        assertTrue(runCatching { stepVerdict(2, "stop") }.isFailure)
    }
}
