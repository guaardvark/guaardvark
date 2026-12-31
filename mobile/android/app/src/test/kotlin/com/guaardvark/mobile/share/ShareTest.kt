package com.guaardvark.mobile.share

import org.junit.Assert.assertFalse
import android.content.Intent
import android.net.Uri
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.safeName
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.ProjectDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ShareTest {
    @get:Rule val rule = createComposeRule()
    private val home = SavedMachine(id = "m1", name = "Studio", addresses = listOf(MachineAddress("192.168.1.20", 5000)))
    private val projects = decode<List<ProjectDto>>("projects.json")

    @Test fun readsTextLinksAndStreams() {
        val text = SharedContent.from(Intent(Intent.ACTION_SEND).setType("text/plain")
            .putExtra(Intent.EXTRA_TEXT, "https://example.org/a").putExtra(Intent.EXTRA_SUBJECT, "A page"))
        assertTrue(text.isLink)
        assertEquals("A page\nhttps://example.org/a", text.fullText)
        val one = Uri.parse("content://media/external/images/1")
        val image = SharedContent.from(Intent(Intent.ACTION_SEND).setType("image/png").putExtra(Intent.EXTRA_STREAM, one))
        assertEquals(listOf(one), image.uris)
        val two = Uri.parse("content://docs/2")
        val many = SharedContent.from(Intent(Intent.ACTION_SEND_MULTIPLE).setType("*/*")
            .putParcelableArrayListExtra(Intent.EXTRA_STREAM, arrayListOf(one, two, one)))
        assertEquals(listOf(one, two), many.uris)
        assertTrue(SharedContent.from(Intent(Intent.ACTION_VIEW)).isEmpty)
    }

    @Test fun grantsReadAccessThroughClipDataOnly() {
        val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
        val uris = listOf(Uri.parse("content://a/1"), Uri.parse("content://a/2"))
        val i = Intent().grantingRead(uris, ctx)
        assertEquals(uris, i.grantedUris())
        assertTrue(i.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
        assertNull(i.extras)
    }

    @Test fun aFileSharedWithoutReadAccessStillOpensTheNextScreen() {
        val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
        val uris = listOf(Uri.parse("content://a/1"))
        val started = mutableListOf<Intent>()
        startGrantingRead(Intent("open"), uris, ctx) {
            if (it.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0) throw SecurityException("no access to give")
            started += it
        }
        assertEquals(listOf("open"), started.map { it.action })
        assertEquals(uris, started.single().grantedUris())
    }

    @Test fun inboxIsTakenOnceAndOnlyForItsMachine() {
        ShareInbox.put(PendingChatShare("m1", "hello", emptyList()))
        assertNull(ShareInbox.take("m2"))
        assertEquals("hello", ShareInbox.take("m1")!!.text)
        assertNull(ShareInbox.take("m1"))
    }

    @Test fun fileNamesTheBackendAccepts() {
        assertEquals("a_b_.txt", safeName("a<b>.txt"))
        assertEquals("report.pdf", safeName("/storage/x/report.pdf"))
        assertEquals("shared", safeName("..."))
    }

    @Test fun pickMachineAndDestinationThenSend() {
        var dest: ShareDestination? = null
        var sent = false
        val state = ShareUiState(
            content = SharedContent(text = "Read this"), machines = listOf(home), machine = home, projects = projects, loaded = true,
        )
        rule.setContent { WithWebStrings { ShareContent(state, false, {}, { dest = it }, { sent = true }, {}, {}) } }
        rule.onNodeWithText("Read this").assertExists()
        rule.onNodeWithTag("destProject-2").performScrollTo().performClick()
        assertEquals(ShareDestination.Documents(2), dest)
        rule.onNodeWithTag("shareSend").performScrollTo().assertIsEnabled().performClick()
        assertTrue(sent)
    }

    @Test fun tooLargeFilesBlockSending() {
        val big = LocalFile(Uri.parse("content://a/1"), "movie.mov", 150L * 1024 * 1024, "video/quicktime")
        val state = ShareUiState(content = SharedContent(uris = listOf(big.uri)), files = listOf(big), machines = listOf(home), machine = home,
            destination = ShareDestination.Documents(), loaded = true)
        rule.setContent { WithWebStrings { ShareContent(state, false, {}, {}, {}, {}, {}) } }
        rule.onNodeWithText("movie.mov is 150.0 MB; the machine accepts files up to 100 MB.").assertExists()
        rule.onNodeWithTag("shareSend").assertIsNotEnabled()
    }

    @Test fun noMachineOffersToAddOne() {
        var add = false
        rule.setContent { WithWebStrings { ShareContent(ShareUiState(content = SharedContent(text = "x"), loaded = true), false, {}, {}, {}, {}, { add = true }) } }
        rule.onNodeWithText("Add a machine first; shared items go to one of your machines.").assertExists()
    }

    @Test fun textThatFailedToUploadCanBeSharedAgain() {
        val again = ShareUploadService.sendAgainIntent(ApplicationProvider.getApplicationContext(), "A page\nhttps://example.org/a")
        assertEquals(ShareActivity::class.java.name, again.component!!.className)
        assertEquals("A page\nhttps://example.org/a", SharedContent.from(again).fullText)
    }

    @Test fun onlyAnUploadAsksForNotificationsAndOnlyUntilAllowed() {
        val app = ApplicationProvider.getApplicationContext<android.app.Application>()
        org.robolectric.Shadows.shadowOf(app).denyPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        assertTrue(needsNotificationAnswer(app, ShareDestination.Documents()))
        assertFalse(needsNotificationAnswer(app, ShareDestination.NewChat))
        org.robolectric.Shadows.shadowOf(app).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        assertFalse(needsNotificationAnswer(app, ShareDestination.Documents()))
    }
}
