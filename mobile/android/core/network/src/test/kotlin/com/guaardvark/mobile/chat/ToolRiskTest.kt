package com.guaardvark.mobile.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ToolRiskTest {
    private val plain = ApprovalCard("a1", "r1", false, null, null, null, null)

    @Test fun codeWarningsAndAlwaysNeedStrongAuth() {
        assertTrue(ToolRisk.needsStrongAuth("execute_python", plain, ApprovalAnswer.APPROVED))
        assertTrue(ToolRisk.needsStrongAuth("system_command", plain, ApprovalAnswer.APPROVED))
        assertTrue(ToolRisk.needsStrongAuth("search_documents", plain.copy(warning = "adds a network call"), ApprovalAnswer.APPROVED))
        assertTrue(ToolRisk.needsStrongAuth("search_documents", plain, ApprovalAnswer.APPROVED_ALWAYS))
        assertFalse(ToolRisk.needsStrongAuth("search_documents", plain, ApprovalAnswer.APPROVED))
        assertFalse("declining is never gated", ToolRisk.needsStrongAuth("execute_python", plain, ApprovalAnswer.REJECTED))
    }

    @Test fun oneAnswerDecidesTheWholeBatch() {
        val calls = listOf(
            ToolCallState("find_files", null, approval = plain),
            ToolCallState("execute_python", null, approval = plain),
            ToolCallState("system_command", null, approval = plain.copy(approvalId = "a2")),
        )
        assertEquals(listOf("find_files", "execute_python"), ToolRisk.batch(calls, plain).map { it.tool })
        assertTrue("a harmless card carries its neighbour", ToolRisk.batchNeedsStrongAuth(calls, "find_files", plain, ApprovalAnswer.APPROVED))
        assertFalse("declining is never gated", ToolRisk.batchNeedsStrongAuth(calls, "find_files", plain, ApprovalAnswer.REJECTED))
        assertFalse("another card's tools do not count", ToolRisk.batchNeedsStrongAuth(calls.take(1) + calls.last(), "find_files", plain, ApprovalAnswer.APPROVED))
    }

    @Test fun responsePacketMatchesTheHandler() {
        val once = approvalResponse("s1", plain, "execute_python", ApprovalAnswer.APPROVED)
        assertEquals("s1", once.getString("session_id"))
        assertTrue(once.getBoolean("approved"))
        assertEquals("once", once.getString("approval_scope"))
        assertEquals("a1", once.getString("approval_id"))
        assertEquals("r1", once.getString("request_id"))
        assertFalse(once.has("tools"))
        val always = approvalResponse("s1", plain, "web_search", ApprovalAnswer.APPROVED_ALWAYS)
        assertEquals("always", always.getString("approval_scope"))
        assertEquals("web_search", always.getJSONArray("tools").getString(0))
        assertFalse(approvalResponse("s1", plain, "x", ApprovalAnswer.REJECTED).getBoolean("approved"))
    }
}
