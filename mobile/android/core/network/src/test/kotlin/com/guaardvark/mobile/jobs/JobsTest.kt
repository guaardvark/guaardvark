package com.guaardvark.mobile.jobs

import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.JobsDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JobsTest {
    private fun fx(n: String) = JobsTest::class.java.getResource("/fixtures/$n")!!.readText()

    @Test fun jobEventsFoldIntoTheList() {
        // backend/utils/unified_progress_system.py emits job:event with Job.to_dict to jobs:all.
        val list = GxJson.decodeFromString(JobsDto.serializer(), fx("jobs.json")).jobs
        val updated = upsertJob(list, parseJobEvent(fx("events/job_event.json"))!!)
        assertEquals(1, updated.size)
        assertEquals(80.0, updated.single().progress!!, 0.0)
        val done = upsertJob(updated, parseJobEvent(fx("events/job_event_done.json"))!!)
        assertEquals("completed", done.single().status)
        val video = parseJobEvent(fx("events/job_event_failed_video.json"))!!
        assertTrue(canRetry(video))
        assertFalse(canRetry(done.single()))
        assertEquals(2, upsertJob(done, video).size)
    }

    @Test fun filterBySearchAndStatus() {
        val rows = listOf(parseJobEvent(fx("events/job_event.json"))!!, parseJobEvent(fx("events/job_event_failed_video.json"))!!)
        assertEquals(1, filterJobs(rows, setOf("failed"), "").size)
        assertEquals("video_gen:b42", filterJobs(rows, emptySet(), "beach").single().id)
        assertEquals(2, filterJobs(rows, emptySet(), "").size)
    }

    @Test fun progressFooterFeed() {
        // backend/utils/unified_progress_system.py:ProgressEvent.to_dict on job_progress
        val p = parseProgressEvent(fx("events/job_progress.json"))
        assertNotNull(p)
        val running = applyProgress(emptyMap(), p!!)
        assertEquals("Rendering 7 of 20", running["img_batch_7"]!!.message)
        assertTrue(applyProgress(running, parseProgressEvent(fx("events/job_progress_done.json"))!!).isEmpty())
    }

    private fun job(json: String) = parseJobEvent(json)!!

    @Test fun imageBatchesAreOnTheJobsPage() {
        // frontend/src/api/jobsService.js JOB_KINDS_FOR_JOBS_PAGE lists image_batch (Image Gen and infographic batches).
        assertTrue("image_batch" in JobKinds.JOBS_PAGE)
    }

    @Test fun newestFirstReadsTheTimesNotTheText() {
        // 03:30Z, its text sorting after [newer]'s.
        val older = job("""{"id":"a","kind":"video_gen","status":"completed","started_at":"2026-12-05T03:28:00+00:00","finished_at":"2026-12-05T03:30:00+00:00"}""")
        // 04:00Z, written in the machine's -05:00.
        val newer = job("""{"id":"b","kind":"image_batch","status":"completed","started_at":"2026-12-04T22:59:00-05:00","finished_at":"2026-12-04T23:00:00-05:00"}""")
        val queued = job("""{"id":"c","kind":"video_gen","status":"pending"}""")
        assertEquals(listOf("c", "b", "a"), sortJobsNewestFirst(listOf(older, newer, queued)).map { it.id })
    }

    @Test fun anEventWithoutProgressKeepsTheProgressShown() {
        val r1 = upsertJob(emptyList(), job("""{"id":"v","kind":"video_gen","status":"running","progress":40.0}"""))
        val r2 = upsertJob(r1, job("""{"id":"v","kind":"video_gen","status":"running"}"""))
        assertEquals(40.0, r2.single().progress!!, 0.0)
        val r3 = upsertJob(r2, job("""{"id":"v","kind":"video_gen","status":"running","progress":55.0}"""))
        assertEquals(55.0, r3.single().progress!!, 0.0)
    }

    @Test fun factsFromEachKindsMetadata() {
        val video = jobFacts(job("""{"id":"video_gen:B","kind":"video_gen","status":"running","metadata":{"total_videos":3,"completed_videos":1,"failed_videos":0,"model":"wan22_5b","stage":"gpu_wait","gpu_wait_reason":"A render holds the card","queue_position":2,"is_running":true}}"""))
        assertEquals(JobFacts(model = "wan22_5b", done = 1, total = 3, stage = "gpu_wait", waitReason = "A render holds the card"), video)
        val images = jobFacts(job("""{"id":"image_batch:I","kind":"image_batch","status":"completed","metadata":{"batch_kind":"image","completed_images":4,"failed_images":1,"total_images":5}}"""))
        assertEquals(JobFacts(done = 4, total = 5, failed = 1), images)
        val waiting = jobFacts(job("""{"id":"video_gen:Q","kind":"video_gen","status":"pending","metadata":{"total_videos":1,"completed_videos":0,"queue_position":3,"is_running":false,"model":null}}"""))
        assertEquals(3, waiting.queuePosition)
        assertEquals(null, waiting.model)
        val mv = jobFacts(job("""{"id":"music_video:19","kind":"music_video","status":"running","metadata":{"clip_count":28,"clips_done":15,"current_stage":"rendering"}}"""))
        assertEquals(JobFacts(done = 15, total = 28, stage = "rendering"), mv)
    }

    @Test fun subJobsDoNotAnnounceTheirEnd() {
        assertTrue(notifiesOnFinish(job("""{"id":"video_gen:B","kind":"video_gen","status":"completed"}""")))
        assertFalse(notifiesOnFinish(job("""{"id":"video_render:p1","kind":"video_render","status":"completed"}""")))
        assertFalse(notifiesOnFinish(job("""{"id":"demo:26","kind":"demo","status":"completed","parent_id":"demo:13"}""")))
    }

    @Test fun aGpuClaimStandInHidesBesideItsBatch() {
        val batch = job("""{"id":"video_gen:B","kind":"video_gen","status":"running","started_at":"2026-12-04T22:05:24.197-05:00","metadata":{"batch_id":"B"}}""")
        val standIn = job("""{"id":"video_render:video_render_ab12","kind":"video_render","status":"running","started_at":"2026-12-04T22:05:25.004-05:00","metadata":{"process_type":"video_render","fallback":true,"batch_id":null}}""")
        val images = job("""{"id":"image_batch:I","kind":"image_batch","status":"running"}""")
        assertEquals(listOf(batch), hideGpuClaimStandIns(listOf(batch, standIn)))
        // Beside unrelated work it is the only sign of the GPU work, as in the web footer.
        assertEquals(listOf(standIn, images), hideGpuClaimStandIns(listOf(standIn, images)))
        val batchDone = job("""{"id":"video_gen:B","kind":"video_gen","status":"completed"}""")
        assertEquals(listOf(batchDone, standIn), hideGpuClaimStandIns(listOf(batchDone, standIn)))
        val standInDone = job("""{"id":"video_render:video_render_ab12","kind":"video_render","status":"completed","metadata":{"fallback":true}}""")
        assertEquals(listOf(batchDone), hideGpuClaimStandIns(listOf(batchDone, standInDone)))
        assertFalse(canFollow(standIn))
        assertTrue(canFollow(batch))
        assertFalse(notifiesOnFinish(standInDone))
    }

    @Test fun renderEventsFoldByTheirVideoRenderId() {
        val r1 = upsertJob(emptyList(), job("""{"id":"video_render:clip1","kind":"video_render","status":"running","progress":10.0,"started_at":"2026-12-04T22:05:24.197-05:00"}"""))
        val r2 = upsertJob(r1, job("""{"id":"video_render:clip1","kind":"video_render","status":"running","progress":35.0,"started_at":"2026-12-04T22:05:24.197-05:00"}"""))
        assertEquals(35.0, r2.single().progress!!, 0.0)
        assertTrue("video_render" in JobKinds.JOBS_PAGE)
    }

    @Test fun progressStripFoldsTheRenderIntoItsBatchAndHidesTheStandIn() {
        val batch = job("""{"id":"video_gen:B","kind":"video_gen","status":"running","label":"VideoGen [generate]: A red car","native_id":"B","progress":1.0,"metadata":{"batch_id":"B","current_item":"clip1","total_videos":1,"completed_videos":0,"failed_videos":0}}""")
        // ProgressEvent.to_dict spreads additional_data into the top level.
        val standIn = parseProgressEvent("""{"job_id":"video_render_ab12","progress":0,"message":"Starting video_render... (Video Gen batch)","status":"start","process_type":"video_render","fallback":true}""")!!
        val render = parseProgressEvent("""{"job_id":"clip1","progress":55,"message":"denoising 11/20","status":"processing","process_type":"video_render","batch_id":"B"}""")!!
        val images = parseProgressEvent("""{"job_id":"img_batch_7","progress":35,"message":"Rendering 7 of 20","status":"processing","process_type":"image_generation"}""")!!
        assertEquals(
            listOf(StripLine("video_gen:B", "video_gen", "VideoGen [generate]: A red car", "denoising 11/20", 55.0), StripLine("img_batch_7", "image_generation", null, "Rendering 7 of 20", 35.0)),
            progressStrip(listOf(standIn, render, images), listOf(batch)),
        )
        // Alone, the stand-in is the only sign of the GPU work; it shows without a made-up bar.
        assertEquals(listOf(StripLine("video_render_ab12", "video_render", "Video Gen batch", null, null, starting = true)), progressStrip(listOf(standIn), emptyList()))
        // A nested additional_data is read too; the clip matched by current_item counts within its batch.
        val nested = parseProgressEvent("""{"job_id":"clip2","progress":50,"status":"processing","process_type":"video_render","additional_data":{"fallback":false}}""")!!
        val three = job("""{"id":"video_gen:C","kind":"video_gen","status":"running","label":"VideoGen: three","native_id":"C","metadata":{"batch_id":"C","current_item":"clip2","total_videos":3,"completed_videos":1,"failed_videos":0}}""")
        assertEquals(50.0, progressStrip(listOf(nested), listOf(three)).single().progress!!, 0.001)
    }

    @Test fun progressStripNamesTheWorkAndCountsJobsWaitingTheSameWay() {
        fun ev(id: String, msg: String) = parseProgressEvent("""{"job_id":"$id","progress":0,"message":"$msg","status":"processing","process_type":"image_generation"}""")!!
        val wait = "3D model: waiting for the GPU. GPU is held by video_render:image_to_3d_70cf6532 \u2014 wait for completion"
        val start = parseProgressEvent("""{"job_id":"image_generation_a1","progress":0,"message":"Starting image_generation... (3D model)","status":"start","process_type":"image_generation"}""")!!
        assertEquals(
            listOf(
                StripLine("image_generation_a1", "image_generation", "3D model", null, null, starting = true),
                StripLine("image_generation_b2", "image_generation", "3D model", null, null, GpuWait.HELD, count = 3),
            ),
            progressStrip(listOf(start, ev("image_generation_b2", wait), ev("image_generation_c3", wait), ev("image_generation_d4", wait)), emptyList()),
        )
        assertEquals(PlainProgress("Image edit", "not enough free memory on the card", GpuWait.WAITING), plainProgress("Image edit: waiting for the GPU. not enough free memory on the card."))
        assertEquals(PlainProgress(null, "Rendering 7 of 20"), plainProgress("Rendering 7 of 20"))
    }
}
