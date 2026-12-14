package com.guaardvark.mobile.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatTurnTest {
    private fun run(vararg f: EventFixture, start: ChatTurn = ChatTurn(requestId = "r1")) =
        f.fold(start) { t, e -> reduce(t, e.parsed()) }

    @Test fun everyFixtureParses() {
        EventFixture.entries.forEach { assertNotNull(it.source, ChatEvent.parse(it.event, it.json)) }
        EventFixture.entries.forEach { assertTrue(it.event in ChatEvent.NAMES) }
    }

    @Test fun tokensStreamAndResetDropsReasoningText() {
        val t = run(EventFixture.THINKING, EventFixture.TOKEN, EventFixture.TOKEN_2)
        assertEquals("Hello", t.content)
        assertEquals(TurnStatus.STREAMING, t.status)
        assertEquals("Final", reduce(t, EventFixture.TOKEN_RESET.parsed()).content)
    }

    @Test fun completeReplacesStreamedTextSoAReconnectNeitherLosesNorRepeats() {
        // Only the first delta arrived before the socket dropped; the gap is marked.
        val partial = run(EventFixture.TOKEN).copy(streamGap = true)
        val done = reduce(partial, EventFixture.COMPLETE.parsed())
        assertEquals("Hello there.", done.content)
        assertFalse(done.streamGap)
        assertEquals(TurnStatus.COMPLETE, done.status)
        assertEquals(false, done.verified)
    }

    @Test fun toolCallThenResult() {
        val t = run(EventFixture.TOOL_CALL, EventFixture.TOOL_RESULT)
        val tc = t.toolCalls.single()
        assertEquals("search_documents", tc.tool)
        assertFalse(tc.pending)
        assertEquals(true, tc.success)
        assertTrue(tc.output!!.contains("invoice.pdf"))
        assertEquals(42.0, tc.durationMs!!, 0.0)
    }

    @Test fun approvalRequestMarksTheAnnouncedCall() {
        val t = run(EventFixture.TOOL_CALL_PYTHON, EventFixture.APPROVAL)
        val tc = t.toolCalls.single()
        assertEquals(TurnStatus.WAITING_APPROVAL, t.status)
        assertEquals("a1", tc.approval!!.approvalId)
        assertEquals("r1", tc.approval!!.requestId)
        assertTrue(tc.awaitingApproval)
        val streamed = reduce(t, EventFixture.TOOL_OUTPUT_CHUNK.parsed())
        assertEquals("1\n", streamed.toolCalls.single().outputChunks)
    }

    @Test fun approvalRequestWithoutCallCreatesTheCardAndTheLaterCallFillsIt() {
        val t = run(EventFixture.APPROVAL)
        assertTrue(t.toolCalls.single().awaitingCall)
        val filled = reduce(t, EventFixture.TOOL_CALL_PYTHON.parsed())
        assertEquals(1, filled.toolCalls.size)
        assertFalse(filled.toolCalls.single().awaitingCall)
    }

    @Test fun consentAndWarningCards() {
        val consent = run(EventFixture.APPROVAL_CONSENT).toolCalls.single().approval!!
        assertTrue(consent.consent)
        assertEquals("Use this face?", consent.consentPrompt)
        assertEquals("/api/outputs/edit_inputs/face.png", consent.consentImageUrl)
        val warn = run(EventFixture.APPROVAL_WARNING).toolCalls.single().approval!!
        assertEquals("This change adds a network call.", warn.warning)
    }

    @Test fun answeredCardCannotBeAnsweredAgainAndIgnoredIsShown() {
        val t = run(EventFixture.APPROVAL)
        val a = answer(t, "a1", ApprovalAnswer.APPROVED)
        assertEquals(ApprovalAnswer.APPROVED, a.toolCalls.single().approval!!.answer)
        assertEquals(ApprovalAnswer.APPROVED, answer(a, "a1", ApprovalAnswer.REJECTED).toolCalls.single().approval!!.answer)
        val ignored = reduce(t, EventFixture.APPROVAL_IGNORED.parsed())
        assertEquals("No approval card matching this answer is waiting.", ignored.toolCalls.single().approval!!.ignored)
        assertFalse(ignored.toolCalls.single().awaitingApproval)
    }

    @Test fun mediaScreenshotsAndIndicators() {
        val t = run(EventFixture.IMAGE_SCREENSHOT, EventFixture.IMAGE_SCREENSHOT, EventFixture.VIDEO, EventFixture.AUDIO)
        assertEquals(3, t.media.size)
        assertEquals("/api/tools/screenshots/agent/step_3.png?sig=abc123", t.media.first().url)
        val s = run(EventFixture.COMPLETE_SELF)
        assertTrue(s.truncated)
        assertTrue(s.synthesized)
        assertNotNull(s.selfAnalysis)
    }

    @Test fun agentStepsAndReasoning() {
        val t = run(EventFixture.THINKING_AGENT, EventFixture.REASONING_DELTA)
        assertEquals("Click the address bar", t.agentSteps.single().reasoning)
        assertEquals("Let me think", t.reasoning)
        assertEquals("Let me think about it.", reduce(t, EventFixture.REASONING_DONE.parsed()).reasoning)
    }

    @Test fun planCardFromCompleteAndUpdates() {
        val t = run(EventFixture.COMPLETE_PLAN)
        assertEquals("awaiting_approval", t.plan!!.status)
        assertEquals(listOf("list_files", "rename_file"), t.plan!!.tools)
        val u = run(EventFixture.PLAN_UPDATE, EventFixture.PLAN_STEP, start = t)
        assertEquals("executing", u.plan!!.status)
        assertEquals("Rename", u.planStepTitle)
    }

    @Test fun errorsKeepTheBackendText() {
        val e = run(EventFixture.ERROR_ATTACHMENT)
        assertEquals(TurnStatus.ERROR, e.status)
        assertEquals("attachment_too_large", e.errorCode)
        assertTrue(e.error!!.startsWith("Attachment is 9.1 MB"))
        assertEquals(TurnStatus.ABORTED, run(EventFixture.TOKEN, EventFixture.ABORTED).status)
    }

    @Test fun messageSavedNamesTheRow() {
        assertEquals(77L, run(EventFixture.MESSAGE_SAVED).messageId)
        assertNull(run(EventFixture.MESSAGE_SAVED, start = ChatTurn(requestId = "other")).messageId)
    }
}
