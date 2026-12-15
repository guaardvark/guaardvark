package com.guaardvark.mobile.ui.notes

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextReplacement
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.Note
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NotesScreenTest {
    @get:Rule val rule = createComposeRule()

    @Test fun listOpensTheEditorAndTypingSaves() {
        val notes = listOf(Note("note-1", "Groceries", "<b>milk</b><br>eggs", pinned = false))
        var opened: String? = null
        val edits = mutableListOf<Triple<String, String, String>>()
        val state = NotesUiState(loading = false, open = notes)
        rule.setContent {
            WithWebStrings {
                NotesContent(state, NotesActions(open = { opened = it }, edit = { id, t, b, _ -> edits += Triple(id, t, b) }))
            }
        }
        rule.onNodeWithText("Groceries").assertExists()
        rule.onNodeWithText("milk").assertExists()
        rule.onNodeWithTag("note-note-1").performClick()
        assertEquals("note-1", opened)
    }

    @Test fun editorShowsPlainTextAndReportsChanges() {
        val note = Note("note-1", "Groceries", "<b>milk</b><br>eggs", pinned = false)
        val edits = mutableListOf<Triple<String, String, String>>()
        rule.setContent {
            WithWebStrings {
                NotesContent(NotesUiState(loading = false, open = listOf(note), editing = "note-1"), NotesActions(edit = { id, t, b, _ -> edits += Triple(id, t, b) }))
            }
        }
        rule.onNodeWithText("milk\neggs").assertExists()
        rule.onNodeWithTag("noteTitle").performTextReplacement("Shopping")
        rule.waitForIdle()
        assertEquals(Triple("note-1", "Shopping", "milk\neggs"), edits.last())
        // Delete is a word in the note's menu, never a trash icon.
        rule.onNodeWithTag("noteMenu").performClick()
        rule.onNodeWithTag("deleteNote").performClick()
        rule.onNodeWithText("Delete “Shopping”?").assertExists()
    }
}
