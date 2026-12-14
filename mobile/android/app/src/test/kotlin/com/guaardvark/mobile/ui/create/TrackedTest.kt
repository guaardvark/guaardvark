package com.guaardvark.mobile.ui.create

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The status words a followed batch or job can carry (batch_video_generator.py adds "paused"). */
class TrackedTest {
    @Test fun aPausedBatchIsNeitherRunningNorFinished() {
        val paused = Tracked("VideoBatch_12-01-2026_001", "a quay at dawn", status = "paused")
        assertTrue(paused.paused)
        assertFalse(paused.finished || paused.succeeded)
        val running = paused.copy(status = "running")
        assertFalse(running.paused || running.finished)
        assertTrue(paused.copy(status = "completed").let { it.finished && it.succeeded && !it.paused })
        // A word a newer machine adds is followed like a running job, not treated as an end.
        assertFalse(paused.copy(status = "resuming").let { it.finished || it.paused })
    }
}
