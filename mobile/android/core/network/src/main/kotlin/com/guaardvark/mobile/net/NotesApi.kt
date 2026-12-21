package com.guaardvark.mobile.net

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST

/**
 * The Notes page's one document (backend/api/state_api.py:get_sticky_notes_state and
 * save_sticky_notes_state; pages/StickyNotesPage.jsx). The whole board is one JSON object that a
 * save replaces, so the app reads it fresh, changes only the notes it touched and writes every
 * other key (layout, colours, pins, layout mode) back as it found them.
 */
interface NotesApi {
    /** Before the first save the machine answers 200 with a bare null; an older one answered 404 {"error": "Sticky notes state not found."}. */
    @GET("api/state/sticky-notes")
    suspend fun get(): Response<JsonElement>

    @POST("api/state/sticky-notes")
    suspend fun save(@Body body: JsonObject): Response<JsonObject>
}

/** One note as the phone shows it. [html] is the web UI's contentEditable HTML. */
data class Note(val id: String, val title: String, val html: String, val pinned: Boolean, val closedAt: String? = null)

/** Pure edits of the board document, so the parts the phone does not show survive a save. */
object NotesBoard {
    /** StickyNotesPage.jsx NOTE_COLORS: a new note takes the next one. */
    val COLORS = listOf(
        "rgba(0, 128, 128, 0.15)", "rgba(30, 30, 30, 0.95)", "rgba(138, 155, 174, 0.2)", "rgba(0, 229, 255, 0.12)",
        "rgba(206, 147, 216, 0.15)", "rgba(255, 255, 255, 0.08)", "rgba(0, 102, 102, 0.3)", "rgba(40, 40, 40, 0.9)",
    )

    private fun JsonObject.obj(k: String): JsonObject = this[k] as? JsonObject ?: JsonObject(emptyMap())
    private fun JsonElement?.str(k: String): String? = ((this as? JsonObject)?.get(k) as? JsonPrimitive)?.contentOrNull

    /** Open notes, pinned first (the page's pinned order), then in board order. */
    fun open(doc: JsonObject): List<Note> {
        val pinned = doc.obj("pinnedNotes")
        return doc.obj("notes").map { (id, n) ->
            Note(id, n.str("title").orEmpty(), n.str("content").orEmpty(), (pinned[id] as? JsonPrimitive)?.contentOrNull == "true")
        }.sortedByDescending { it.pinned }
    }

    /** Closed notes, newest first. */
    fun closed(doc: JsonObject): List<Note> =
        doc.obj("closedNotes").map { (id, n) ->
            Note(id, n.str("title").orEmpty(), n.str("content").orEmpty(), n.str("pinned") == "true", n.str("closedAt"))
        }.sortedByDescending { it.closedAt ?: "" }

    private fun JsonObject.with(k: String, v: JsonElement) = JsonObject(this + (k to v))
    private fun JsonObject.without(k: String) = JsonObject(this - k)

    private fun stamp(doc: JsonObject, now: String) = doc.with("lastSaved", JsonPrimitive(now))

    /** handleAddNote: an empty note with the next colour. The page adds its layout cell on load. */
    fun add(doc: JsonObject, id: String, title: String, html: String, now: String): JsonObject {
        val notes = doc.obj("notes")
        val note = buildJsonObject { put("content", html); put("title", title) }
        val colors = doc.obj("noteColors").with(id, JsonPrimitive(COLORS[notes.size % COLORS.size]))
        return stamp(doc.with("notes", notes.with(id, note)).with("noteColors", colors), now)
    }

    /** A note's title and text; every other key of the note is kept. */
    fun edit(doc: JsonObject, id: String, title: String, html: String, now: String): JsonObject {
        val notes = doc.obj("notes")
        val old = notes[id] as? JsonObject ?: return doc
        return stamp(doc.with("notes", notes.with(id, old.with("title", JsonPrimitive(title)).with("content", JsonPrimitive(html)))), now)
    }

    /** handleDeleteNote for an open note: gone from notes, colours, minimised, pins and the layout. */
    fun delete(doc: JsonObject, id: String, now: String): JsonObject {
        var d = doc
        for (k in listOf("notes", "noteColors", "minimizedCards", "pinnedNotes")) if (d[k] is JsonObject) d = d.with(k, d.obj(k).without(id))
        (d["layout"] as? kotlinx.serialization.json.JsonArray)?.let { arr ->
            d = d.with("layout", kotlinx.serialization.json.JsonArray(arr.filterNot { it.str("i") == id }))
        }
        if (d.obj("closedNotes").containsKey(id)) d = d.with("closedNotes", d.obj("closedNotes").without(id))
        return stamp(d, now)
    }

    /** handleReopenNote: back on the board with its title, text and colour. */
    fun reopen(doc: JsonObject, id: String, now: String): JsonObject {
        val c = doc.obj("closedNotes")[id] as? JsonObject ?: return doc
        val note = buildJsonObject { put("title", c.str("title").orEmpty()); put("content", c.str("content").orEmpty()) }
        var d = doc.with("closedNotes", doc.obj("closedNotes").without(id))
        d = d.with("notes", d.obj("notes").with(id, note))
        d = d.with("noteColors", d.obj("noteColors").with(id, JsonPrimitive(c.str("color") ?: COLORS[0])))
        if (c.str("pinned") == "true") d = d.with("pinnedNotes", d.obj("pinnedNotes").with(id, JsonPrimitive(true)))
        return stamp(d, now)
    }

    /** handleAddNote's id. */
    fun newId(nowMs: Long) = "note-$nowMs"
}

/**
 * Note text for a plain editor. The web UI stores contentEditable HTML; the phone edits text with
 * line breaks. A note the person does not change is written back unchanged, formatting and all.
 */
object NoteText {
    private val BLOCK = Regex("""(?i)<\s*(br|/div|/p|/li|/h[1-6])\s*/?>""")
    private val TAG = Regex("<[^>]*>")

    fun toPlain(html: String): String = TAG.replace(BLOCK.replace(html, "\n"), "")
        .replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"").replace("&#39;", "'").replace("&amp;", "&")
        .trimEnd('\n')

    fun toHtml(plain: String): String = plain
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .split('\n').joinToString("<br>")
}
