package com.guaardvark.mobile.notify

import android.app.NotificationManager
import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.applyOpenIntent
import com.guaardvark.mobile.data.AppSettings
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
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
    private val store = MachineStore(context)
    private val machine = SavedMachine(id = "m1", name = "Studio box", addresses = listOf(MachineAddress("192.168.1.20")))
    private val other = SavedMachine(id = "m2", name = "Render box", addresses = listOf(MachineAddress("192.168.1.21")))
    private val done = parseJobEvent(fixture("events/job_event_done.json"))!!

    init {
        shadowOf(context as android.app.Application).grantPermissions(android.Manifest.permission.POST_NOTIFICATIONS)
        Notifier.createChannels(context)
    }

    @After
    fun tearDown() = runBlocking {
        store.machines.first().forEach { store.remove(it.id) }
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
        assertEquals(machine.id, intent.getStringExtra(Notifier.EXTRA_MACHINE_ID))
        assertEquals(setOf(Notifier.EXTRA_ROUTE, Notifier.EXTRA_MACHINE_ID), intent.extras!!.keySet())
    }

    @Test fun aVoiceTeamRequestIsItsOwnNotificationAndLeavesWhenItLapses() {
        Notifier.post(context, machine, NotificationRequest.ApprovalsWaiting(1, 1), AppSettings())
        Notifier.post(context, machine, NotificationRequest.VoiceTeamWaiting(240_000), AppSettings())
        val all = shadowOf(nm).allNotifications
        assertEquals(2, all.size)
        val n = all.single { it.extras.getString("android.title") == "The voice team needs your approval" }
        assertEquals("Studio box", n.extras.getCharSequence("android.text").toString())
        assertEquals(240_000, n.timeoutAfter)
        assertEquals("approvals", shadowOf(n.contentIntent).savedIntent.getStringExtra(Notifier.EXTRA_ROUTE))
    }

    @Test fun twoMachinesKeepDistinctPendingIntentsForTheSameRoute() {
        Notifier.post(context, machine, NotificationRequest.ApprovalsWaiting(1, 0), AppSettings())
        Notifier.post(context, other, NotificationRequest.ApprovalsWaiting(2, 0), AppSettings())
        val byMachine = shadowOf(nm).allNotifications.associateBy {
            shadowOf(it.contentIntent).savedIntent.getStringExtra(Notifier.EXTRA_MACHINE_ID)
        }
        assertEquals(setOf(machine.id, other.id), byMachine.keys)
        val firstPi = shadowOf(byMachine.getValue(machine.id).contentIntent)
        val secondPi = shadowOf(byMachine.getValue(other.id).contentIntent)
        assertNotEquals(firstPi.requestCode, secondPi.requestCode)
        assertEquals("approvals", firstPi.savedIntent.getStringExtra(Notifier.EXTRA_ROUTE))
        assertEquals("approvals", secondPi.savedIntent.getStringExtra(Notifier.EXTRA_ROUTE))
        assertNotEquals(
            Notifier.openRequestCode("jobs", machine.id),
            Notifier.openRequestCode("approvals", machine.id),
        )
    }

    @Test fun openingANotificationSelectsItsMachineBeforeNavigatingAndIgnoresUnknownIds() = runBlocking {
        store.upsert(machine)
        store.upsert(other)
        store.select(machine.id)

        val intentForOther = shadowOf(Notifier.openIntent(context, "approvals", other.id)).savedIntent
        var routeOpened: String? = null
        var selectedWhenNavigating: String? = null
        applyOpenIntent(intentForOther, store) { route ->
            routeOpened = route
            selectedWhenNavigating = runBlocking { store.selectedId.first() }
        }
        assertEquals("approvals", routeOpened)
        assertEquals(other.id, selectedWhenNavigating)

        val intentForRemoved = shadowOf(Notifier.openIntent(context, "jobs", "removed-id")).savedIntent
        var secondRoute: String? = null
        applyOpenIntent(intentForRemoved, store) { secondRoute = it }
        assertEquals("jobs", secondRoute)
        assertEquals("an id that is no longer saved is ignored", other.id, store.selectedId.first())
    }

    @Test fun aToolJobIsCalledByItsNameNotByItsLastStep() {
        val job = done.copy(id = "unified:image_generation_1", kind = "unified", label = "3D model: done")
        Notifier.post(context, machine, NotificationRequest.JobDone(job), AppSettings(), followed = true)
        val n = shadowOf(nm).allNotifications.single { it.flags and android.app.Notification.FLAG_GROUP_SUMMARY == 0 }
        assertEquals("Finished: 3D model", n.extras.getString("android.title"))
        assertEquals("3D model", job.copy(label = "3D model: denoising (low noise) 4/12").name)
        assertEquals("a prompt with a colon keeps all of it", "3D model: a chair", job.copy(kind = "image_batch", label = "3D model: a chair").name)
    }

    @Test fun aChannelTurnedOffPostsNothing() {
        Notifier.post(context, machine, NotificationRequest.JobDone(done), AppSettings(notifyJobs = false))
        Notifier.post(context, machine, NotificationRequest.ApprovalsWaiting(2, 1), AppSettings(notifyApprovals = false))
        assertTrue(shadowOf(nm).allNotifications.isEmpty())
        Notifier.post(context, machine, NotificationRequest.StoppedChecking(0), AppSettings(notifyJobs = false))
        assertFalse("machine status is always said once", shadowOf(nm).allNotifications.isEmpty())
    }
}
