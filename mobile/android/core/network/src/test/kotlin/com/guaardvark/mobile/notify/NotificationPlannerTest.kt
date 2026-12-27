package com.guaardvark.mobile.notify

import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.net.AgentResultDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class NotificationPlannerTest {
    private fun fx(n: String) = NotificationPlannerTest::class.java.getResource("/fixtures/$n")!!.readText()
    private val running = parseJobEvent(fx("events/job_event.json"))!!
    private val done = parseJobEvent(fx("events/job_event_done.json"))!!
    private val failedVideo = parseJobEvent(fx("events/job_event_failed_video.json"))!!
    private val hour = 3_600_000L

    @Test fun firstContactOnlyRecords() {
        val (w, n) = plan(MachineWatch(), Observation(1, true, true, listOf(done, failedVideo), 3, AgentResultDto(false, "stuck", runId = "r1")))
        assertTrue(n.isEmpty())
        assertEquals("completed", w.jobs[done.id])
        assertEquals(3, w.approvalsWaiting)
    }

    @Test fun transitionsNotifyOnce() {
        val (w1, _) = plan(MachineWatch(), Observation(1, true, true, listOf(running), 0, AgentResultDto(true, "completed", runId = "r1")))
        val (w2, n2) = plan(w1, Observation(2, true, true, listOf(done), 2, AgentResultDto(false, "stuck", runId = "r2")))
        assertEquals(listOf(
            NotificationRequest.JobDone(done),
            NotificationRequest.ApprovalsWaiting(2, 2),
            NotificationRequest.AgentProblem("stuck"),
        ), n2)
        val (_, n3) = plan(w2, Observation(3, true, true, listOf(done), 2, AgentResultDto(false, "stuck", runId = "r2")))
        assertTrue("nothing new, nothing sent", n3.isEmpty())
    }

    @Test fun aVoiceTeamRequestIsToldOnceEvenOnTheFirstContact() {
        val (w1, n1) = plan(MachineWatch(), Observation(1, true, true, voiceApprovals = mapOf("a" to 60_000L)))
        assertEquals(listOf(NotificationRequest.VoiceTeamWaiting(60_000)), n1)
        val (w2, n2) = plan(w1, Observation(2, true, true, voiceApprovals = mapOf("a" to 30_000L)))
        assertTrue("told already", n2.isEmpty())
        // One lapsed and another came: the count is the same, the request is new.
        val (w3, n3) = plan(w2, Observation(3, true, true, voiceApprovals = mapOf("b" to 90_000L)))
        assertEquals(listOf(NotificationRequest.VoiceTeamWaiting(90_000)), n3)
        val (w4, n4) = plan(w3, Observation(4, true, true, voiceApprovals = null))
        assertTrue(n4.isEmpty() && w4.voiceApprovals == setOf("b"))
        assertTrue("lapsed before it was seen", plan(w4, Observation(5, true, true, voiceApprovals = mapOf("c" to 0L))).second.isEmpty())
    }

    @Test fun aJobThatFinishedBetweenPollsIsReported() {
        val (w1, _) = plan(MachineWatch(), Observation(1_000, true, true, emptyList()))
        // failedVideo finished at 2026-10-29T12:06:00Z, after the first contact at t=1000 ms.
        val (_, n) = plan(w1, Observation(2_000, true, true, listOf(failedVideo)))
        assertEquals(listOf(NotificationRequest.JobFailed(failedVideo)), n)
    }

    @Test fun awayFromHomeNothingChangesAndUnreachableStopsOnce() {
        val (w1, _) = plan(MachineWatch(), Observation(0, true, true, emptyList()))
        val (away, nAway) = plan(w1, Observation(10 * hour, false, false))
        assertEquals(w1, away)
        assertTrue(nAway.isEmpty())
        val (u1, n1) = plan(w1, Observation(hour, true, false))
        assertTrue(n1.isEmpty())
        val (u2, n2) = plan(u1, Observation(hour + STOP_AFTER_MS, true, false))
        assertEquals(listOf(NotificationRequest.StoppedChecking(hour)), n2)
        assertTrue(u2.paused)
        val (_, n3) = plan(u2, Observation(hour + 2 * STOP_AFTER_MS, true, false))
        assertTrue("said once", n3.isEmpty())
        val (back, _) = plan(u2, Observation(hour + 3 * STOP_AFTER_MS, true, true, emptyList()))
        assertTrue(!back.paused && back.unreachableSince == null)
    }

    @Test fun machineTimes() {
        // 2026-10-29T12:06:00Z
        val at = 1_793_275_560_000L
        assertEquals(at, machineTimeMs("2026-10-29T13:06:00+01:00"))
        assertEquals(at, machineTimeMs("2026-10-29T12:06:00+00:00"))
        assertEquals(at, machineTimeMs("2026-10-29T12:06:00Z"))
        assertEquals(at + 197, machineTimeMs("2026-10-29T07:06:00.197781-05:00"))
        // backend/utils/clock.py wire_time: milliseconds and the offset.
        assertEquals(at + 197, machineTimeMs("2026-10-29T07:06:00.197-05:00"))
        // An older machine sends naive wall-clock time; it is read in the phone's zone, not as UTC.
        assertEquals(at, machineTimeMs("2026-10-29T07:06:00", java.time.ZoneOffset.ofHours(-5)))
        assertEquals(at, machineTimeMs("2026-10-29 07:06:00", java.time.ZoneOffset.ofHours(-5)))
        assertEquals(at, machineTimeMs("2026-10-29T12:06:00", java.time.ZoneOffset.UTC))
        assertEquals(null, machineTimeMs("yesterday"))
    }
}
