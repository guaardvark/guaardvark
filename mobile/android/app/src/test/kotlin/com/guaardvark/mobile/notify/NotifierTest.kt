package com.guaardvark.mobile.notify

import android.app.NotificationManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.net.MachineAddress
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NotifierTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val nm = context.getSystemService(NotificationManager::class.java)
    private val machine = SavedMachine(id = "m1", name = "Studio box", addresses = listOf(MachineAddress("192.168.1.20")))
    private val done = parseJobEvent(fixture("events/job_event_done.json"))!!

    init {
        shadowOf(context as android.app.Application).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        Notifier.createChannels(context)
    }

    @Test fun channelsExist() {
        listOf(Notifier.CHANNEL_JOBS, Notifier.CHANNEL_APPROVALS, Notifier.CHANNEL_AGENT, Notifier.CHANNEL_STATUS, Notifier.CHANNEL_FOLLOW)
            .forEach { assertTrue(it, nm.getNotificationChannel(it) != null) }
    }

    @Test fun jobDoneCarriesTheLabelWithAKindOnlyPublicVersionAndOpensJobs() {
        Notifier.post(context, machine, NotificationRequest.JobDone(done), AppSettings())
        val all = shadowOf(nm).allNotifications
        val n = all.single { it.flags and android.app.Notification.FLAG_GROUP_SUMMARY == 0 }
        assertTrue("one summary for the machine's group", all.any { it.flags and android.app.Notification.FLAG_GROUP_SUMMARY != 0 && it.group == n.group })
        assertEquals(Notifier.CHANNEL_JOBS, n.channelId)
        assertEquals("Finished: Index project docs", n.extras.getString("android.title"))
        assertEquals("Studio box", n.extras.getCharSequence("android.text").toString())
        assertEquals("the label holds the prompt or a file name", "Finished: A job", n.publicVersion.extras.getString("android.title"))
        val intent = shadowOf(n.contentIntent).savedIntent
        assertEquals("jobs", intent.getStringExtra(Notifier.EXTRA_ROUTE))
        assertEquals(setOf(Notifier.EXTRA_ROUTE), intent.extras!!.keySet())
    }

    @Test fun aChannelTurnedOffPostsNothing() {
        Notifier.post(context, machine, NotificationRequest.JobDone(done), AppSettings(notifyJobs = false))
        Notifier.post(context, machine, NotificationRequest.ApprovalsWaiting(2, 1), AppSettings(notifyApprovals = false))
        assertTrue(shadowOf(nm).allNotifications.isEmpty())
        Notifier.post(context, machine, NotificationRequest.StoppedChecking(0), AppSettings(notifyJobs = false))
        assertFalse("machine status is always said once", shadowOf(nm).allNotifications.isEmpty())
    }
}
