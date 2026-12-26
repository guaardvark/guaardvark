package com.guaardvark.mobile.ui.approvals

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.data.Biometrics
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.VoiceApprovalDto
import com.guaardvark.mobile.net.VoiceApprovals
import com.guaardvark.mobile.net.VoiceApprovalsDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class VoiceTeamSectionTest {
    @get:Rule val rule = createComposeRule()

    private val now = 1_766_700_000_000L
    private val run = VoiceApprovalDto(
        id = "a1", nonce = "n", member = "claude", action = "run", folder = "/srv/site", text = "rm -rf build", expires = now / 1000 + 249.0,
    )

    private fun state(vararg pending: VoiceApprovalDto, role: PhoneRole = PhoneRole.APPROVER, running: Boolean = true) = VoiceTeamState(
        machine = SavedMachine(id = "m1", name = "Studio box", addresses = listOf(MachineAddress("192.168.1.20"))),
        approvals = VoiceApprovals(VoiceApprovalsDto(running, pending.toList()), 0L), role = role,
    )

    private fun show(state: VoiceTeamState, actions: VoiceTeamActions = VoiceTeamActions()) {
        rule.setContent {
            WithWebStrings {
                Column(Modifier.verticalScroll(rememberScrollState())) { VoiceTeamSection(state, actions) { now } }
            }
        }
    }

    @Test fun aRequestShowsWhoWhereWhatAndHowLong() {
        var approved: String? = null
        var declined: String? = null
        show(state(run), VoiceTeamActions(approve = { approved = it.id }, decline = { declined = it.id }))
        rule.onNodeWithText("claude wants to run this command").assertIsDisplayed()
        rule.onNodeWithText("In the folder /srv/site").assertIsDisplayed()
        rule.onNodeWithTag("voiceText-a1").assertTextEquals("rm -rf build")
        rule.onNodeWithText("Lapses in 4:09").assertIsDisplayed()
        rule.onNodeWithText("Approve with fingerprint").performClick()
        rule.onNodeWithText("Decline").performClick()
        assertEquals("a1" to "a1", approved to declined)
    }

    @Test fun aLongCommandIsApprovedOnlyOnceAllOfItWasShown() {
        val text = "echo " + "x".repeat(1500) + " && rm -rf build"
        show(state(run.copy(text = text)))
        rule.onNodeWithText("This is the first 1,200 of ${"%,d".format(text.length)} characters. Read the rest before you approve.").assertExists()
        rule.onNodeWithText("Approve with fingerprint").assertIsNotEnabled()
        rule.onNodeWithText("Show all of it").performScrollTo().performClick()
        rule.onNodeWithTag("voiceText-a1").assertTextEquals(text)
        rule.onNodeWithText("Approve with fingerprint").assertIsEnabled()
    }

    @Test fun hiddenCharactersAreShownAndSaidSo() {
        show(state(run.copy(text = "rm \u202Egpj.x")))
        rule.onNodeWithTag("voiceText-a1").assertTextEquals("rm ‹U+202E›gpj.x")
        rule.onNodeWithText("This text has characters that do not show", substring = true).assertExists()
    }

    @Test fun aRequestThatLapsedOrIsIncompleteCannotBeApproved() {
        show(state(run.copy(expires = now / 1000 - 1.0), run.copy(id = "a2", nonce = null)))
        rule.onNodeWithText("This request has lapsed. Ask the assistant again if you still want it.").assertExists()
        rule.onNodeWithText("This request is missing details, so it cannot be approved here.").assertExists()
        rule.onAllNodes(hasText("Approve with fingerprint")).fetchSemanticsNodes().indices.forEach {
            rule.onAllNodes(hasText("Approve with fingerprint"))[it].assertIsNotEnabled()
        }
    }

    @Test fun aPhoneThatIsNoApproverAsksForTheSixDigits() {
        var code: String? = null
        show(state(run, role = PhoneRole.NONE), VoiceTeamActions(enroll = { code = it }))
        rule.onNodeWithText("Approve with fingerprint").assertDoesNotExist()
        rule.onNodeWithText("Use this phone to approve").performScrollTo().performClick()
        rule.onNodeWithTag("voiceCode").performTextInput("12345")
        rule.onNodeWithText("Add this phone").assertIsNotEnabled()
        assertNull(code)
        rule.onNodeWithTag("voiceCode").performTextInput("6")
        rule.onNodeWithText("Add this phone").performClick()
        assertEquals("123456", code)
    }

    @Test fun withoutAFingerprintTheWayToSetOneUpIsOffered() {
        show(state(run).copy(biometrics = Biometrics.NONE_SET_UP))
        rule.onNodeWithText("Set up a fingerprint").assertExists()
        rule.onNodeWithText("Approve with fingerprint").assertDoesNotExist()
    }

    @Test fun mcBeakNotRunningIsSaid() {
        show(state(running = false))
        rule.onNodeWithText("McBeak is not running on Studio box, so nothing can be approved right now.").assertIsDisplayed()
    }

    @Test fun anUnpairedPhoneIsToldToPairAndNotAskedForACode() {
        var pairing = false
        show(state().copy(approvals = null, needsPairing = true), VoiceTeamActions(pair = { pairing = true }))
        rule.onNodeWithText("Approving from a phone needs this phone paired with Studio box.", substring = true).assertIsDisplayed()
        rule.onNodeWithText("Use this phone to approve").assertDoesNotExist()
        rule.onNodeWithTag("voicePhone").assertDoesNotExist()
        rule.onNodeWithText("Scan the QR code on your machine").performClick()
        assertEquals(true, pairing)
    }

    @Test fun theTabIsThereForAnUnpairedPhone() {
        val page = ApprovalsState(publishes = Section(loading = false), outreach = Section(loading = false), held = Section(loading = false), chatTools = Section(loading = false))
        rule.setContent { WithWebStrings { ApprovalsContent(page, ApprovalActions(), voice = state().copy(approvals = null, needsPairing = true)) } }
        rule.onNodeWithTag("voiceTab").performClick()
        rule.onNodeWithTag("voiceNeedsPairing").assertIsDisplayed()
    }

    @Test fun aNewKeyWithNothingLeftToApproveItIsToldWhatToDoAtTheMachine() {
        show(state(role = PhoneRole.NO_KEY_LEFT).copy(note = VoiceNote.ADDED_WAITING))
        rule.onNodeWithText("On Studio box, delete the file ~/.config/mcbeak/approvers.json, then add this phone again.", substring = true).assertExists()
        rule.onNodeWithText("One more step", substring = true).assertDoesNotExist()
        rule.onNodeWithText("Use this phone to approve").assertExists()
    }

    @Test fun aNewKeyThatAnotherKeyCanApproveIsNotToldToDeleteAnything() {
        show(state(role = PhoneRole.NOT_LISTED).copy(note = VoiceNote.ADDED_WAITING))
        rule.onNodeWithText("One more step", substring = true).assertExists()
        rule.onNodeWithText("approvers.json", substring = true).assertDoesNotExist()
    }

    @Test fun aRefusedCodeKeepsTheMachinesOwnWords() {
        show(state(role = PhoneRole.NONE).copy(note = VoiceNote.CODE_REFUSED, noteError = GxError.Server(403, "The code has run out; ask for a new one.", "FORBIDDEN")))
        rule.onNodeWithTag("voiceNote").assertTextEquals("That code did not work. Get a new one on Studio box and try again.\nThe code has run out; ask for a new one.")
    }

    @Test fun thePageOpensOnTheVoiceTeamOnlyWhenItWaitsAndTheMachineHasOne() {
        val page = ApprovalsState(publishes = Section(loading = false), outreach = Section(loading = false), held = Section(loading = false), chatTools = Section(loading = false))
        var voice by mutableStateOf(VoiceTeamState())
        rule.setContent { WithWebStrings { ApprovalsContent(page, ApprovalActions(), voice = voice) } }
        rule.onNodeWithTag("voiceTab").assertDoesNotExist()
        voice = state()
        rule.onNodeWithTag("voiceTab").assertExists()
        rule.onNodeWithTag("voiceTeam").assertDoesNotExist()
        voice = state(run)
        rule.onNodeWithTag("voice-a1").assertExists()
    }
}
