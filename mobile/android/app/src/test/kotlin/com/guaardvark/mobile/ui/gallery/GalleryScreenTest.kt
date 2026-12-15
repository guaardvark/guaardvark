package com.guaardvark.mobile.ui.gallery

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.BrowseDto
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.ui.library.AppMsg
import com.guaardvark.mobile.ui.library.Msg
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The outputs gallery with fixtures/browse_media_all.json (files_api.py:browse_folder, recursive media). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class GalleryScreenTest {
    @get:Rule val rule = createComposeRule()
    private val items = decode<Envelope<BrowseDto>>("browse_media_all.json").data!!.documents

    @Test fun gridShowsEveryKindWithDurationsAndOpensTheViewer() {
        var viewed: FileDto? = null
        var kind: String? = null
        rule.setContent { WithWebStrings { GalleryContent(GalleryUiState(items = items), GalleryActions(view = { viewed = it }, toggleKind = { kind = it })) } }
        rule.onNodeWithText("Lo-fi beat, 90 bpm").assertExists()
        rule.onNodeWithText("0:05").assertExists()
        rule.onNodeWithText("1:02").assertExists()
        rule.onNodeWithText("Videos").performClick()
        assertEquals("video", kind)
        rule.onNodeWithTag("tile-clip_0001.mp4").performClick()
        assertEquals(31, viewed!!.intId)
    }

    @Test fun viewerShowsWhatItWasMadeFromAndSavesAndShares() {
        var saved: Int? = null
        var shared: Int? = null
        val pic = items.first { it.filename == "sunset.png" }
        rule.setContent {
            WithWebStrings { GalleryContent(GalleryUiState(items = items, viewing = pic), GalleryActions(save = { saved = it.intId }, share = { shared = it.intId })) }
        }
        rule.onNodeWithTag("viewer").assertExists()
        rule.onNodeWithText("flux-dev").assertExists()
        rule.onNodeWithText("1024×768").assertExists()
        rule.onNodeWithTag("viewerSave").performClick()
        // A picture with a prompt offers the ways to share it; the plain one is first.
        rule.onNodeWithTag("viewerShare").performClick()
        rule.onNodeWithTag("shareFile").performClick()
        assertEquals(12, saved)
        assertEquals(12, shared)
    }

    @Test fun viewerSharesAPictureWithItsPrompt() {
        var withPrompt: Int? = null
        val pic = items.first { it.filename == "sunset.png" }
        rule.setContent {
            WithWebStrings { GalleryContent(GalleryUiState(items = items, viewing = pic), GalleryActions(shareWithPrompt = { withPrompt = it.intId })) }
        }
        rule.onNodeWithTag("viewerShare").performClick()
        rule.onNodeWithText("Share with its prompt").performClick()
        assertEquals(12, withPrompt)
    }

    @Test fun aLongPressPicksTilesToShareTogether() {
        var picked: String? = null
        rule.setContent {
            WithWebStrings { GalleryContent(GalleryUiState(items = items, selected = setOf(items.first().id.toString())), GalleryActions(toggleSelect = { picked = it.filename })) }
        }
        rule.onNodeWithTag("gallerySelection").assertExists()
        rule.onNodeWithText("1 selected").assertExists()
        // With something picked, a tap picks instead of opening the viewer.
        rule.onNodeWithTag("tile-${items.last().filename}").performClick()
        assertEquals(items.last().filename, picked)
        rule.onNodeWithTag("viewer").assertDoesNotExist()
    }

    @Test fun savedSaysWhereToFindIt() {
        rule.setContent { WithWebStrings { GalleryContent(GalleryUiState(items = items, message = Msg(AppMsg.SAVED, mapOf("name" to "sunset.png", "folder" to "Pictures/Guaardvark"))), GalleryActions()) } }
        rule.onNodeWithText("Saved sunset.png to Pictures/Guaardvark").assertExists()
    }

    @Test fun empty() {
        rule.setContent { WithWebStrings { GalleryContent(GalleryUiState(), GalleryActions()) } }
        rule.onNodeWithText("No pictures, videos or sounds on this machine yet.").assertExists()
    }
}
