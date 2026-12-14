package com.guaardvark.mobile.net

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The board document as pages/StickyNotesPage.jsx:saveState writes it and
 * backend/api/state_api.py:save_sticky_notes_state stores it.
 */
class NotesBoardTest {
    private val doc = GxJson.parseToJsonElement("""
        {"notes":{"note-1":{"title":"Groceries","content":"<b>milk</b><br>eggs"},"note-2":{"title":"","content":"<div>call Sam</div>"}},
         "layout":[{"i":"note-1","x":0,"y":0,"w":3,"h":4},{"i":"note-2","x":3,"y":0,"w":3,"h":4}],
         "noteColors":{"note-1":"rgba(0, 128, 128, 0.15)","note-2":"rgba(30, 30, 30, 0.95)"},
         "minimizedCards":{"note-2":true},"pinnedNotes":{"note-2":true},
         "closedNotes":{"note-0":{"title":"Old","content":"done","color":"rgba(40, 40, 40, 0.9)","pinned":false,"closedAt":"2026-10-01T10:00:00Z"}},
         "layoutMode":"compact","lastSaved":"2026-10-30T10:00:00Z"}
    """.trimIndent()).jsonObject

    @Test fun pinnedFirstThenBoardOrder() {
        assertEquals(listOf("note-2", "note-1"), NotesBoard.open(doc).map { it.id })
        assertEquals(listOf("note-0"), NotesBoard.closed(doc).map { it.id })
    }

    @Test fun editKeepsEverythingElse() {
        val d = NotesBoard.edit(doc, "note-1", "Shopping", "milk", "now")
        assertEquals("Shopping", d["notes"]!!.jsonObject["note-1"]!!.jsonObject["title"]!!.jsonPrimitive.content)
        assertEquals(doc["layout"], d["layout"])
        assertEquals(doc["noteColors"], d["noteColors"])
        assertEquals("compact", d["layoutMode"]!!.jsonPrimitive.content)
        assertEquals(doc["notes"]!!.jsonObject["note-2"], d["notes"]!!.jsonObject["note-2"])
    }

    @Test fun deleteRemovesTheNoteFromEveryMap() {
        val d = NotesBoard.delete(doc, "note-2", "now")
        assertFalse(d["notes"]!!.jsonObject.containsKey("note-2"))
        assertFalse(d["pinnedNotes"]!!.jsonObject.containsKey("note-2"))
        assertFalse(d["minimizedCards"]!!.jsonObject.containsKey("note-2"))
        assertEquals(listOf("note-1"), (d["layout"] as JsonArray).map { it.jsonObject["i"]!!.jsonPrimitive.content })
    }

    @Test fun addTakesTheNextColourAndReopenRestoresTheClosedOne() {
        val a = NotesBoard.add(doc, "note-9", "", "", "now")
        assertEquals(NotesBoard.COLORS[2], a["noteColors"]!!.jsonObject["note-9"]!!.jsonPrimitive.content)
        val r = NotesBoard.reopen(doc, "note-0", "now")
        assertTrue(r["notes"]!!.jsonObject.containsKey("note-0"))
        assertFalse(r["closedNotes"]!!.jsonObject.containsKey("note-0"))
        assertEquals("rgba(40, 40, 40, 0.9)", r["noteColors"]!!.jsonObject["note-0"]!!.jsonPrimitive.content)
    }

    @Test fun textRoundTrip() {
        assertEquals("milk\neggs", NoteText.toPlain("<b>milk</b><br>eggs"))
        assertEquals("call Sam", NoteText.toPlain("<div>call Sam</div>"))
        assertEquals("a &lt;b&gt;<br>c &amp; d", NoteText.toHtml("a <b>\nc & d"))
        assertEquals("a <b>\nc & d", NoteText.toPlain(NoteText.toHtml("a <b>\nc & d")))
    }

    @Test fun emptyDocumentIsAnEmptyBoard() {
        assertEquals(emptyList<Note>(), NotesBoard.open(JsonObject(emptyMap())))
    }
}
