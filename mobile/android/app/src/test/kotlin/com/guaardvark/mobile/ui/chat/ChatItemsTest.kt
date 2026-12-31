package com.guaardvark.mobile.ui.chat

import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.HistoryDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ChatItemsTest {
    @Test fun historyHydratesLikeChatPage() {
        val items = historyToItems(decode<HistoryDto>("history.json").messages)
        assertTrue(items[0] is ChatItem.User)
        val reply = (items[1] as ChatItem.Assistant).turn
        assertEquals("r1", reply.requestId)
        assertEquals(77L, reply.messageId)
        assertEquals(false, reply.verified)
        assertEquals("search_documents", reply.toolCalls.single().tool)
        val (text, images) = splitImages(reply.content)
        assertEquals("Hello there.", text)
        assertEquals("/api/tools/screenshots/agent/s.png?sig=abc", images.single().url)
        assertEquals("p1", (items[2] as ChatItem.Assistant).turn.plan!!.id)
    }

    @Test fun aFileTheChatCannotTakeIsRefusedInPlainWords() {
        val zip = com.guaardvark.mobile.data.ChatDocuments.refusal("photos.zip", 10, "application/zip")!!
        val big = com.guaardvark.mobile.data.ChatDocuments.refusal("scan.pdf", 150L * 1024 * 1024, "application/pdf")!!
        org.junit.Assert.assertTrue(zip.startsWith("photos.zip") && big.contains("150.0 MB"))
        org.junit.Assert.assertFalse((zip + big).contains("*"))
        org.junit.Assert.assertNull(com.guaardvark.mobile.data.ChatDocuments.refusal("notes.txt", 10, null))
    }
}
