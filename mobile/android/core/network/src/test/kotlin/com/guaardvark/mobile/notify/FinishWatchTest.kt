package com.guaardvark.mobile.notify

import com.guaardvark.mobile.jobs.parseJobEvent
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FinishWatchTest {
    private fun job(id: String, status: String, kind: String = "video_gen") =
        parseJobEvent("""{"id":"$id","kind":"$kind","status":"$status"}""")!!

    @Test fun aFinishHeardHappenIsNews() {
        val w = FinishWatch()
        assertFalse(w.onEvent(job("video_gen:A", "running")))
        assertTrue(w.onEvent(job("video_gen:A", "completed")))
        assertFalse("the machine sends the same state again", w.onEvent(job("video_gen:A", "completed")))
    }

    @Test fun aJobFirstHeardAsFinishedIsNotNews() {
        assertFalse(FinishWatch().onEvent(job("video_gen:A", "completed")))
    }

    @Test fun anOldBatchSavedAgainDuringTheNextRenderIsNotNews() {
        // A was seen running, then the app left the screen while A finished. Back on screen the
        // watch starts over from the machine's list, so A's later re-sent "completed" says nothing,
        // while B, running now, still reports its own end.
        val w = FinishWatch()
        w.onEvent(job("video_gen:A", "running"))
        w.reset()
        w.beginSeed()
        w.seed(listOf(job("video_gen:A", "completed"), job("video_gen:B", "running")))
        assertFalse(w.onEvent(job("video_gen:A", "completed")))
        assertFalse(w.onEvent(job("video_gen:B", "running")))
        assertTrue(w.onEvent(job("video_gen:B", "completed")))
    }

    @Test fun aListReadBeforeAnEventDoesNotUndoIt() {
        val w = FinishWatch()
        w.onEvent(job("video_gen:A", "running"))
        w.beginSeed()
        assertTrue(w.onEvent(job("video_gen:A", "completed")))
        // The list was read before A finished; it must not make A look open again.
        w.seed(listOf(job("video_gen:A", "running")))
        assertFalse(w.onEvent(job("video_gen:A", "completed")))
    }

    @Test fun cancelledAndSubJobsAreNotAnnounced() {
        val w = FinishWatch()
        w.onEvent(job("video_gen:A", "running"))
        assertFalse(w.onEvent(job("video_gen:A", "cancelled")))
        w.onEvent(job("video_render:p", "running", kind = "video_render"))
        assertFalse(w.onEvent(job("video_render:p", "completed", kind = "video_render")))
    }

    @Test fun aGpuClaimStandInIsNeverAFinish() {
        val w = FinishWatch()
        val open = parseJobEvent("""{"id":"video_render:video_render_ab12","kind":"video_render","status":"running","metadata":{"fallback":true}}""")!!
        val done = parseJobEvent("""{"id":"video_render:video_render_ab12","kind":"video_render","status":"completed","metadata":{"fallback":true}}""")!!
        w.onEvent(open)
        assertFalse(w.onEvent(done))
    }
}
