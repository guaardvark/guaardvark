package com.guaardvark.mobile.ui.voice

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTouchInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.SocketState
import com.guaardvark.mobile.ui.chat.ChatActions
import com.guaardvark.mobile.ui.chat.ChatContent
import com.guaardvark.mobile.ui.chat.ChatItem
import com.guaardvark.mobile.ui.chat.ChatUiState
import com.guaardvark.mobile.ui.chat.VoiceSlots
import com.guaardvark.mobile.voice.MicKind
import com.guaardvark.mobile.voice.VoiceNotice
import com.guaardvark.mobile.voice.VoicePhase
import com.guaardvark.mobile.voice.VoiceSettings
import com.guaardvark.mobile.voice.VoiceState
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Chat's Voice tool: the large mic over the conversation, in the web UI's words. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class VoicePanelTest {
    @get:Rule val rule = createComposeRule()

    @Test fun holdTalksAndTheModeAndNoticesShowInTheWebUisWords() {
        val calls = mutableListOf<String>()
        var settings = VoiceSettings()
        val actions = VoiceActions(
            pressStart = { calls += "start" },
            holdConfirmed = { calls += "hold" },
            pressEnd = { calls += "end" },
            stop = { calls += "stop" },
            settings = { t -> settings = t(settings) },
        )
        val voice = VoiceSlots(
            VoiceState(
                phase = VoicePhase.LISTENING, mic = MicKind.HANDSFREE, heard = listOf("what is on the GPU"),
                notice = VoiceNotice(true, webKey = "messages.voiceSession.transcribeFailed", args = mapOf("reason" to "faster-whisper not available")),
            ),
            settings, actions, MicGate(granted = { true }, ask = {}), panel = true,
        )
        rule.setContent {
            WithWebStrings {
                ChatContent(ChatUiState(sessionId = "s1", items = listOf(ChatItem.User("u1", "what is on the GPU")), socket = SocketState.Connected), ChatActions(), voice)
            }
        }
        rule.onNodeWithTag("voicePanel").assertIsDisplayed()
        rule.onNodeWithText("Hands-free").assertIsDisplayed()
        rule.onNodeWithText("Listening").assertIsDisplayed()
        rule.onNodeWithText("Could not transcribe: faster-whisper not available").assertIsDisplayed()
        rule.onNodeWithText("“what is on the GPU”").assertIsDisplayed()

        rule.onNodeWithText("Push to talk").performClick()
        assertEquals("push", settings.activation)

        // A press held past the hold time is push to talk.
        rule.onNodeWithTag("mic").performTouchInput { down(center); advanceEventTime(600); up() }
        rule.waitForIdle()
        assertEquals(listOf("start", "hold", "end"), calls)

        rule.onNodeWithText("Stop listening").performClick()
        assertEquals("stop", calls.last())
    }
}
