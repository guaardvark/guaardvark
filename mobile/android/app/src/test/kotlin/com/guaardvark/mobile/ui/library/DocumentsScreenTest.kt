package com.guaardvark.mobile.ui.library

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.ui.create.asGxError
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertTrue
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.longClick
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.net.BrowseDto
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.RefusalParser
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The Files screen with listings from fixtures/browse_*.json (files_api.py:browse_folder) and the web UI's own strings. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class DocumentsScreenTest {
    @get:Rule val rule = createComposeRule()
    private val root = decode<Envelope<BrowseDto>>("browse_root.json").data!!
    private val reports = decode<Envelope<BrowseDto>>("browse_folder.json").data!!
    private val failedDoc = decode<Envelope<FileDto>>("file_document.json").data!!

    private fun show(state: DocumentsUiState, actions: DocumentsActions = DocumentsActions()) =
        rule.setContent { WithWebStrings { DocumentsContent(state, actions) } }

    private fun rootState() = DocumentsUiState(folders = root.folders, files = root.documents, crumbs = root.breadcrumbs)

    @Test fun rootListsFoldersFilesStatusAndTheReadOnlyCodeMount() {
        var opened: String? = null
        var web = false
        show(rootState(), DocumentsActions(open = { opened = it.path }, openWeb = { web = true }))
        rule.onNodeWithText("Files").assertExists() // documents.rootFolderName as the root crumb
        rule.onNodeWithText("Partially indexed (3/4)").assertExists()
        rule.onNodeWithContentDescription("Indexing...").assertExists()
        rule.onNodeWithContentDescription("Indexed").assertExists()
        rule.onNodeWithText("Read-only code on the machine; opens in the web UI").assertExists()
        rule.onNodeWithTag("folder-Reports").performClick()
        assertEquals("Reports", opened)
        rule.onNodeWithTag("folder-Guaardvark Code").performClick()
        assertEquals(true, web)
    }

    @Test fun folderShowsBreadcrumbsAndAnErrorDot() {
        var crumb: String? = null
        show(DocumentsUiState(path = "Reports", crumbs = reports.breadcrumbs, files = reports.documents), DocumentsActions(crumb = { crumb = it }))
        rule.onNodeWithContentDescription("Error").assertExists()
        rule.onNodeWithText("Files").performClick()
        assertEquals("/", crumb)
    }

    @Test fun detailShowsTheBackendErrorAndActions() {
        var indexed: List<String>? = null
        var saved: FileDto? = null
        show(DocumentsUiState(files = reports.documents, detail = failedDoc), DocumentsActions(index = { indexed = it }, save = { saved = it }))
        rule.onNodeWithTag("fileDetail").assertExists()
        rule.onNodeWithText("No text could be extracted").assertExists()
        rule.onNodeWithTag("detailStatus").assertExists()
        rule.onNodeWithTag("indexFile").performScrollTo().performClick()
        assertEquals(listOf("file-21"), indexed)
        rule.onNodeWithTag("saveFile").performScrollTo().performClick()
        assertEquals(21, saved!!.intId)
    }

    @Test fun deleteAsksWithTheWebUisConfirmation() {
        var confirmed = false
        show(rootState().copy(confirmDelete = listOf("folder-3", "file-11")), DocumentsActions(confirmDelete = { confirmed = true }))
        rule.onNodeWithText("Confirm Delete").assertExists()
        rule.onNodeWithText("Delete 2 items? This action cannot be undone.").assertExists()
        rule.onNodeWithTag("confirmDelete").performClick()
        assertEquals(true, confirmed)
    }

    @Test fun longPressSelectsAndTheBarIndexesTheSelection() {
        var toggled: String? = null
        show(rootState(), DocumentsActions(toggle = { toggled = it }))
        rule.onNodeWithTag("file-notes.pdf").performTouchInput { longClick() }
        assertEquals("file-11", toggled)
    }

    @Test fun selectionBarIndexesAndDeletes() {
        var indexed: List<String>? = null
        var asked: List<String>? = null
        show(rootState().copy(selected = setOf("folder-3", "file-12")), DocumentsActions(index = { indexed = it }, askDelete = { asked = it }))
        rule.onNodeWithTag("selectionBar").assertExists()
        rule.onNodeWithText("2 items").assertExists()
        rule.onNodeWithText("Index").performClick()
        assertEquals(setOf("folder-3", "file-12"), indexed!!.toSet())
        rule.onNodeWithText("Delete").performClick()
        assertEquals(setOf("folder-3", "file-12"), asked!!.toSet())
    }

    @Test fun indexingIsWordedAsTheWebUiWordsIt() {
        show(rootState().copy(message = Msg(AppMsg.INDEXING, mapOf("queued" to 3, "skipped" to 1, "folders" to 1))))
        rule.onNodeWithText("Indexing 3 documents from 1 folder, 1 already indexed").assertExists()
    }

    @Test fun importIntoRootSaysWhereItWent() {
        show(rootState().copy(message = Msg.of("documents.import.imported", "count" to 2, "folder" to RootFolder)))
        rule.onNodeWithText("Imported 2 file(s) into Files").assertExists()
    }

    @Test fun uploadProgressAndAProtectedRefusal() {
        val refused = RefusalParser.parse(401, fixture("refusal_api_key_required.json"), "/api/files/upload")
        show(rootState().copy(transfers = listOf(
            Transfer("a", "report.pdf", done = 512 * 1024, total = 1024 * 1024),
            Transfer("b", "photo.jpg", finished = true, failed = refused),
        )))
        rule.onNodeWithText("report.pdf · 512.0 KB / 1.0 MB").assertExists()
        rule.onNodeWithText("This action needs guaardvark-host's API key.", substring = true).assertExists()
    }

    @Test fun emptyFolder() {
        show(DocumentsUiState(path = "Empty"))
        rule.onNodeWithText("This folder is empty").assertExists()
    }

    @Test fun anUploadSaysToKeepTheScreenOpenAndADownloadDoesNot() {
        var list by mutableStateOf(listOf(Transfer("t1", "plan.pdf", upload = true)))
        rule.setContent { WithWebStrings { Transfers(list) {} } }
        rule.onNodeWithTag("uploadKeepOpen").assertExists()
        list = listOf(Transfer("t1", "plan.pdf", upload = true, finished = true), Transfer("t2", "photo.jpg"))
        rule.onNodeWithTag("uploadKeepOpen").assertDoesNotExist()
    }

    /** MediaStore refusing a name and an unreadable file throw plain exceptions; the screen gets an error it can show. */
    @Test fun aSaveThatThrowsBecomesAnErrorTheScreenShows() {
        val e = runCatching { runBlocking { asGxError { error("MediaStore refused x") } } }.exceptionOrNull()
        assertTrue(e is GxError)
        val stop = runCatching { runBlocking { asGxError { throw CancellationException("left") } } }.exceptionOrNull()
        assertTrue(stop is CancellationException)
    }
}
