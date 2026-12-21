package com.guaardvark.mobile.ui.approvals

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.net.ConnectionsDto
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.OutreachDraftDto
import com.guaardvark.mobile.net.PublishesDto
import com.guaardvark.mobile.net.RefusalParser
import com.guaardvark.mobile.net.ScanDto
import com.guaardvark.mobile.net.ScansDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ApprovalsScreenTest {
    @get:Rule val rule = createComposeRule()

    private val publishes = decode<PublishesDto>("publishes.json").publishes
    private val connections = decode<ConnectionsDto>("connections.json").connections
    private val drafts = decode<List<OutreachDraftDto>>("outreach_queue.json")
    private val scans = decode<Envelope<ScansDto>>("scans.json").data!!.scans.filter { it.actionable }
    private val detail = decode<Envelope<ScanDto>>("scan_detail.json").data!!

    private fun state() = ApprovalsState(
        publishes = Section(publishes, null, false), connections = connections,
        outreach = Section(drafts, null, false), held = Section(scans, null, false),
        chatTools = Section(listOf("web_search"), null, false),
    )

    private fun show(state: ApprovalsState, actions: ApprovalActions) =
        rule.setContent { WithWebStrings { ApprovalsContent(state, actions) } }

    @Test fun publishApproveAndRejectWithReason() {
        var approved: Int? = null
        var rejected: Pair<Int, String>? = null
        show(state(), ApprovalActions(approvePublish = { approved = it.id }, rejectPublish = { p, r -> rejected = p.id to r }))
        rule.onNodeWithText("v3.4.2 is out").assertIsDisplayed()
        rule.onNodeWithText("Approving sends this to Team channel on the next pass.").assertIsDisplayed()
        rule.onNodeWithText("Approve").performClick()
        assertEquals(12, approved)
        rule.onNodeWithText("Reject").performClick()
        rule.onNodeWithText("Reject this publish?").assertExists()
        rule.onNodeWithTag("rejectReason").performTextInput("wrong channel")
        rule.onNodeWithText("Keep it").assertExists()
        rule.onAllNodesWithTextReject()
        assertEquals(12 to "wrong channel", rejected)
    }

    private fun androidx.compose.ui.test.junit4.ComposeContentTestRule.onAllNodesWithTextReject() {
        // Two "Reject" texts exist while the dialog is open; the dialog's is the last one.
        val nodes = onAllNodes(androidx.compose.ui.test.hasText("Reject") and androidx.compose.ui.test.hasClickAction())
        nodes.fetchSemanticsNodes().size.let { n -> nodes[n - 1].performClick() }
    }

    @Test fun aWaitingPostOffersOneWayToStopIt() {
        show(state(), ApprovalActions())
        rule.onNodeWithText("Reject").assertIsDisplayed()
        rule.onNodeWithText("Cancel").assertDoesNotExist()
    }

    @Test fun aPostShowsItsMediaInsteadOfACount() {
        val refs = kotlinx.serialization.json.Json.parseToJsonElement(
            """[{"path": "/srv/out/clip.mp4", "mime": "video/mp4", "bytes": 10, "document_id": 41},
               {"path": "/srv/out/still.png", "mime": "image/png", "bytes": 10, "document_id": 42},
               {"path": "/srv/out/loose.png", "mime": "image/png", "bytes": 10}]""",
        ) as kotlinx.serialization.json.JsonArray
        val withMedia = publishes.first().copy(mediaRefs = refs)
        show(state().copy(publishes = Section(listOf(withMedia), null, false)), ApprovalActions())
        rule.onNodeWithTag("publishMedia-${withMedia.id}").assertExists()
        // Two files the machine can name: a row of stills that opens them full screen on this page.
        rule.onNodeWithTag("mediaStripItem-1").performClick()
        rule.onNodeWithTag("fullScreenPager").assertExists()
        rule.onNodeWithText("loose.png").assertExists()
        rule.onNodeWithText("3 media item(s)").assertDoesNotExist()
    }

    @Test fun mediaRefsReadAsKindAndDocument() {
        val refs = kotlinx.serialization.json.Json.parseToJsonElement(
            """[{"path": "/a/b/song.wav", "mime": "audio/wav", "document_id": 7, "alt_text": " Opening theme "}, {"mime": "image/jpeg"}, "junk"]""",
        ) as kotlinx.serialization.json.JsonArray
        assertEquals(listOf(PostMedia(7, "audio", "song.wav", "Opening theme"), PostMedia(null, "image", "image")), postMedia(refs))
    }

    @Test fun refusedSectionShowsTheBackendTextAndTheKey() {
        var addKey = false
        val refused = RefusalParser.parse(401, fixture("refusal_api_key_required.json"), "/api/connections/publishes")
        show(state().copy(publishes = Section(emptyList(), refused, false)), ApprovalActions(addKey = { addKey = true }))
        rule.onNodeWithText("This action needs guaardvark-host's API key.", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Add the API key here").performClick()
        assertTrue(addKey)
    }

    @Test fun heldChangeApprovalNeedsTheConfirmation() {
        var approved: Int? = null
        show(state().copy(heldDetail = detail), ApprovalActions(approveHeld = { s, _ -> approved = s.id }))
        rule.onNodeWithText("Code changes (1)").performClick()
        rule.onNodeWithTag("held-detail").assertIsDisplayed()
        rule.onNodeWithText("+import requests", substring = true).assertIsDisplayed()
        rule.onNodeWithTag("heldApprove").performScrollTo().performClick()
        assertEquals(null, approved)
        rule.onNodeWithText("Apply this change?").assertExists()
        rule.onNodeWithTag("heldConfirm").performClick()
        assertEquals(9, approved)
    }

    @Test fun opensOnTheFirstTabWithSomethingWaiting() {
        show(state().copy(publishes = Section(emptyList(), null, false)), ApprovalActions())
        rule.onNodeWithText("Nice write-up.").assertIsDisplayed()
    }

    @Test fun outreachAndChatTools() {
        var draft: Pair<Int, String>? = null
        var asked: String? = null
        show(state(), ApprovalActions(approveDraft = { d, t -> draft = d.id to t }, askAgain = { asked = it }))
        rule.onNodeWithText("Outreach (1)").performClick()
        rule.onNodeWithText("Nice write-up.").assertIsDisplayed()
        rule.onNodeWithText("Approve").performClick()
        assertEquals(5 to "Nice write-up.", draft)
        rule.onNodeWithText("Chat tools").performClick()
        rule.onNodeWithText("Ask again").performClick()
        assertEquals("web_search", asked)
    }
}
