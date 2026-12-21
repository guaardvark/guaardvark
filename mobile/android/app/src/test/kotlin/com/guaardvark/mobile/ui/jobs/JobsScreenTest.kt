package com.guaardvark.mobile.ui.jobs

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.jobs.parseJobEvent
import com.guaardvark.mobile.jobs.parseProgressEvent
import com.guaardvark.mobile.net.RefusalParser
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class JobsScreenTest {
    @get:Rule val rule = createComposeRule()
    private val running = parseJobEvent(fixture("events/job_event.json"))!!
    private val failedVideo = parseJobEvent(fixture("events/job_event_failed_video.json"))!!
    private val progress = parseProgressEvent(fixture("events/job_progress.json"))!!

    private fun show(state: JobsUiState, actions: JobsActions = JobsActions()) =
        rule.setContent { WithWebStrings { JobsContent(state, actions) } }

    @Test fun aTaskHeldForATimeReadsScheduledNotPending() {
        // job_registry.adapt_task with _waiting_metadata: a task held for a time, due far ahead.
        val held = parseJobEvent("""{"id":"task:23","kind":"task","status":"pending","label":"Evening bulletin","native_id":23,"started_at":"2026-12-20T00:46:53.180-05:00","metadata":{"schedule_type":"at","waiting":true,"due_date":"2099-01-01T23:01:00.000-05:00","queue_rank":null}}""")!!
        val night = parseJobEvent("""{"id":"task:24","kind":"task","status":"pending","label":"Overnight render","native_id":24,"metadata":{"schedule_type":"night_shift","waiting":true,"due_date":null,"queue_rank":1.0}}""")!!
        assertEquals(true, scheduledForMs(held) != null)
        assertEquals(null, scheduledForMs(held.copy(status = "running")))
        assertEquals(null, scheduledForMs(night))
        show(JobsUiState(active = listOf(held, night)))
        rule.onNodeWithText("Scheduled", substring = true).assertExists()
        rule.onNodeWithText("Task · Night shift").assertExists()
        rule.onNodeWithText("pending", substring = true).assertDoesNotExist()
    }

    @Test fun listDetailAndCancel() {
        var cancelled: String? = null
        show(JobsUiState(active = listOf(running), selected = running, running = mapOf(progress.jobId to progress)),
            JobsActions(cancel = { cancelled = it.id }))
        rule.onNodeWithText("Recent").assertExists()
        // The progress strip names the work ("Image") and puts the machine's line under it.
        rule.onNode(hasText("Image") and hasAnyAncestor(hasTestTag("running"))).assertExists()
        rule.onNode(hasText("Rendering 7 of 20") and hasAnyAncestor(hasTestTag("running"))).assertExists()
        rule.onNodeWithTag("jobDetail").assertExists()
        rule.onNodeWithTag("jobOutcome").assertExists()
        rule.onNodeWithText("Follow in the background").assertExists()
        rule.onNodeWithTag("cancelJob").performScrollTo().performClick()
        assertEquals("task:5", cancelled)
    }

    @Test fun failedVideoBatchOffersRetry() {
        var retried: String? = null
        show(JobsUiState(active = listOf(failedVideo), selected = failedVideo), JobsActions(retry = { retried = it.id }))
        rule.onAllNodesWithText("ComfyUI ran out of memory").assertCountEquals(2)
        rule.onNodeWithText("Cancel job").assertDoesNotExist()
        // The failed card and its detail both offer Retry; the detail's is the one pressed here.
        rule.onAllNodesWithText("Retry Batch").assertCountEquals(2)
        rule.onNode(hasText("Retry Batch") and hasAnyAncestor(hasTestTag("jobDetail"))).performScrollTo().performClick()
        assertEquals("video_gen:b42", retried)
    }

    @Test fun protectedCancelShowsTheBackendText() {
        val refused = RefusalParser.parse(401, fixture("refusal_api_key_required.json"), "/api/jobs/task:5/cancel")
        show(JobsUiState(active = listOf(running), error = refused))
        rule.onNodeWithText("This action needs guaardvark-host's API key.", substring = true).assertExists()
        rule.onNodeWithText("Add the API key here").assertExists()
    }

    @Test fun refusedCancelReason() {
        show(JobsUiState(active = listOf(running), message = "Cancel transport refused or kind not cancellable"))
        rule.onNodeWithTag("jobsMessage").assertExists()
    }

    private fun queued(id: String, state: com.guaardvark.mobile.data.QueueState) = com.guaardvark.mobile.data.QueuedGenerationEntity(
        id = id, machineId = "m1", kind = "IMAGE", route = "/api/batch-image/generate/prompts", body = "{}",
        summary = "prompt $id", state = state.name, createdAt = 1L, updatedAt = 1L, detail = null,
    )

    @Test fun savedCopyAndQueuedItemsInActivity() {
        var cancelled: String? = null
        var again: String? = null
        show(JobsUiState(active = listOf(running), savedAt = System.currentTimeMillis() - 120_000,
            queued = listOf(queued("q1", com.guaardvark.mobile.data.QueueState.QUEUED), queued("q2", com.guaardvark.mobile.data.QueueState.UNKNOWN))),
            JobsActions(cancelQueued = { cancelled = it }, sendQueuedAgain = { again = it }))
        rule.onNodeWithTag("savedCopy").assertExists()
        rule.onNodeWithText("Saved copy", substring = true).assertExists()
        rule.onNodeWithText("Waiting to send").assertExists()
        rule.onNodeWithText("prompt q1").assertExists()
        rule.onNodeWithText("Not known whether the machine received this", substring = true).assertExists()
        rule.onNodeWithTag("queueCancel").performClick()
        assertEquals("q1", cancelled)
        rule.onNodeWithTag("queueSendAgain").performScrollTo().performClick()
        assertEquals("q2", again)
    }

    /** A job that starts while the list is at the top lands in view, not above the screen. */
    @Test fun aJobThatStartsAboveTheTopRowComesIntoView() {
        val older = (1..20).map { n ->
            failedVideo.copy(id = "video_gen:old$n", label = "Older clip $n", startedAt = "2026-10-01T10:%02d:00".format(n), finishedAt = "2026-10-01T11:%02d:00".format(n))
        }
        var state by androidx.compose.runtime.mutableStateOf(JobsUiState(active = older))
        rule.setContent { WithWebStrings { JobsContent(state, JobsActions()) } }
        rule.onNodeWithText("Older clip 20").assertIsDisplayed()
        state = state.copy(active = listOf(running.copy(id = "task:new", label = "Fresh index run", startedAt = "2026-10-30T09:00:00")) + older)
        rule.onNodeWithText("Fresh index run").assertIsDisplayed()
    }

    /**
     * A finished self-improvement run says what it did and opens the Self-Improvement screen; the
     * machine's id is only under Details, and there is one way to close the dialog.
     */
    @Test fun aSelfImprovementRunSaysWhatItDidAndOpensItsScreen() {
        val run = com.guaardvark.mobile.net.GxJson.decodeFromString(com.guaardvark.mobile.net.JobDto.serializer(), """
            {"id":"self_improvement:9","kind":"self_improvement","native_id":9,"status":"completed","label":"Self-improvement #9",
             "started_at":"2026-12-15T02:00:00-05:00","finished_at":"2026-12-15T02:02:05-05:00","duration_s":125.5,"cancellable":false,
             "metadata":{"results_json":null,"trigger":"scheduled","native_status":"success","fixes_staged":2,"changed_files":["backend/services/a.py"]}}
        """.trimIndent())
        var opened: JobPlace? = null
        show(JobsUiState(history = true, historyRows = listOf(run), selected = run), JobsActions(open = { opened = it }))
        rule.onNodeWithText("Staged 2 fixes for your review").assertExists()
        rule.onNodeWithText("a.py").assertExists()
        rule.onNodeWithText("self_improvement:9").assertDoesNotExist()
        rule.onNode(hasText("Dismiss") and hasAnyAncestor(hasTestTag("jobDetail"))).assertDoesNotExist()
        rule.onNodeWithTag("jobMore").performScrollTo().performClick()
        rule.onNodeWithText("self_improvement:9").assertExists()
        rule.onNodeWithText("The schedule").assertExists()
        rule.onNodeWithTag("openJobPlace").performClick()
        assertEquals(JobPlace.SELF_IMPROVEMENT, opened)
    }
}
