package com.guaardvark.mobile.net

import com.guaardvark.mobile.chat.ChatEvent
import com.guaardvark.mobile.chat.ChatTurn
import com.guaardvark.mobile.chat.CompletePayload
import com.guaardvark.mobile.chat.MediaKind
import com.guaardvark.mobile.chat.complete
import com.guaardvark.mobile.jobs.isGpuClaimStandIn
import com.guaardvark.mobile.jobs.notifiesOnFinish
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Places where the backend's answer and the app's reading of it had drifted apart on the
 * screens the app already has. Each body is the shape the named backend function builds.
 */
class MainScreensContractTest {
    private fun obj(text: String) = GxJson.parseToJsonElement(text).jsonObject

    /** backend/services/job_registry.py: a claim for non-video work is a "unified" job with the mark in additional_data. */
    @Test fun aGpuClaimStandInIsKnownWhateverKindItBecame() {
        val unified = GxJson.decodeFromString(JobDto.serializer(), """{"id":"unified:image_generation_1a2b","kind":"unified","status":"completed","label":"Image generation","metadata":{"process_type":"image_generation","additional_data":{"fallback":true}}}""")
        val render = GxJson.decodeFromString(JobDto.serializer(), """{"id":"video_render:video_render_3c4d","kind":"video_render","status":"running","metadata":{"fallback":true}}""")
        val real = GxJson.decodeFromString(JobDto.serializer(), """{"id":"unified:image_generation_5e6f","kind":"unified","status":"completed","metadata":{"additional_data":{"batch_id":"b1"}}}""")
        assertTrue(isGpuClaimStandIn(unified) && isGpuClaimStandIn(render))
        assertFalse(notifiesOnFinish(unified))
        assertFalse(isGpuClaimStandIn(real))
        assertTrue(notifiesOnFinish(real))
    }

    /** backend/services/unified_chat_engine.py: generated_images holds videos and sounds too, marked by "type". */
    @Test fun aTurnsMediaKeepItsKind() {
        val done = complete(ChatTurn(requestId = "r1"), CompletePayload.from(obj(
            """{"response":"Here they are.","request_id":"r1","generated_images":[
                {"url":"/api/outputs/clip.mp4","type":"video","alt":"A clip"},
                {"url":"/api/outputs/line.wav","type":"audio","alt":"Spoken: hello"},
                {"url":"/api/outputs/still.png","type":"image","alt":"A still"},
                {"url":"/api/outputs/older.png","alt":"From a machine that sends no type"}]}""")))
        assertEquals(listOf(MediaKind.VIDEO, MediaKind.AUDIO, MediaKind.IMAGE, MediaKind.IMAGE), done.media.map { it.kind })
    }

    /**
     * backend/api/batch_image_generation_api.py:generate_from_prompts passes the failure record as
     * data, which response_utils.make_response files under error.context; the video routes use
     * error.details.
     */
    @Test fun anImageRefusalsFailureRecordIsReadFromWhereTheImageRoutePutsIt() {
        val body = obj("""{"success":false,"status_code":409,"message":"SDXL is not installed.","error":{"code":"MODEL_NOT_INSTALLED","message":"SDXL is not installed.","context":{"failure":{"kind":"model_not_installed","label":"Model not installed","message":"SDXL is not installed.","action":"Open Manage models and install it.","retryable":false}}}}""")
        val f = CreateFailure.from(GxError.Server(409, "SDXL is not installed.", "MODEL_NOT_INSTALLED", body), CreateSurface.IMAGE)!!
        assertEquals("model_not_installed", f.kind)
        assertEquals("/batch-images", f.installAt)
        assertEquals("Model not installed", f.label)
        assertEquals("Open Manage models and install it.", f.action)
        // With no record at all a 409 still reads as a busy card, as before.
        val bare = CreateFailure.from(GxError.Server(409, "The GPU is busy.", null, obj("""{"error":"The GPU is busy."}""")), CreateSurface.IMAGE)!!
        assertEquals("vram_busy", bare.kind)
        assertNull(bare.installAt)
    }

    /** backend/app.py's health checks: "busy" is a service that answered late because its workers are occupied. */
    @Test fun aBusyServiceIsNotDown() {
        assertTrue(listOf("up", "busy", "Busy", "ok", "running").all(::serviceAnswers))
        assertFalse(listOf("down", "degraded", "starting", "", null).any(::serviceAnswers))
    }

    /** backend/models.py:Document.to_dict sends indexing_job_id; only an upload's answer (files_api.py) sends job_id. */
    @Test fun aFilesJobIsReadUnderEitherName() {
        fun file(text: String) = GxJson.decodeFromString(FileDto.serializer(), text)
        assertEquals("idx_77", file("""{"id":5,"filename":"notes.pdf","indexing_job_id":"idx_77"}""").jobId)
        assertEquals("up_1", file("""{"id":5,"filename":"notes.pdf","job_id":"up_1","indexing_job_id":"idx_77"}""").jobId)
        assertNull(file("""{"id":5,"filename":"notes.pdf","indexing_job_id":null}""").jobId)
    }

    /** pipeline_service.py: a gate's change can be saved while its work is not queued; the answer then says so. */
    @Test fun aGateAnswerThatWasNotQueuedCarriesItsWarning() {
        fun mv(text: String) = GxJson.decodeFromString(MusicVideoDto.serializer(), text)
        assertEquals("Saved, but the render could not be queued.", mv("""{"id":7,"dispatched":false,"warning":"Saved, but the render could not be queued."}""").unqueuedWarning)
        assertNull(mv("""{"id":7,"dispatched":true,"warning":"ignored"}""").unqueuedWarning)
        assertNull(mv("""{"id":7,"status":"generating"}""").unqueuedWarning)
        val waiting = GxJson.decodeFromString(ProductionDto.serializer(), """{"id":3,"gpu_wait":{"stage":"rendering","reason":"a video render holds the card","since":"2026-12-01T09:00:00-05:00"}}""")
        assertEquals("a video render holds the card", waiting.gpuWaitReason)
        assertNull(GxJson.decodeFromString(ProductionDto.serializer(), """{"id":3}""").gpuWaitReason)
        val rows = GxJson.decodeFromString(ProductionsDto.serializer(), """{"productions":[{"id":3,"gpu_wait":{"stage":"rendering","reason":"busy","since":null}},{"id":4,"gpu_wait":null}]}""")
        assertEquals(listOf(true, false), rows.productions.map { it.waitingForGpu })
    }

    /** Fields of chat events the app parsed past: read now, shown by no screen yet. */
    @Test fun chatEventsKeepTheFieldsTheMachineSends() {
        val outcome = ChatEvent.parse("chat:thinking", """{"session_id":"s1","iteration":2,"kind":"outcome","outcome":"The form was submitted.","source":"agent"}""") as ChatEvent.Thinking
        assertEquals(listOf<String?>("outcome", "The form was submitted.", null), listOf(outcome.kind, outcome.outcome, outcome.status))
        val result = ChatEvent.parse("chat:tool_result", """{"session_id":"s1","tool":"edit_code","duration_ms":812,"result":{"success":true,"output":"done","undo":{"id":"u1"},"verification":{"passed":true},"card":{"type":"diff"}}}""") as ChatEvent.ToolResult
        assertEquals(true, result.success)
        assertTrue(result.result!!.keys.containsAll(listOf("undo", "verification", "card")))
        val saved = ChatEvent.parse("chat:message_saved", """{"session_id":"s1","request_id":"r1","message_id":41,"role":"assistant","context_used":{"tokens":1200}}""") as ChatEvent.MessageSaved
        assertTrue(saved.contextUsed != null && saved.messageId == 41L)
        assertNull((ChatEvent.parse("chat:message_saved", """{"session_id":"s1","message_id":42,"role":"user"}""") as ChatEvent.MessageSaved).contextUsed)
        val done = CompletePayload.from(obj("""{"response":"Rendering now.","pending_media":[{"batch_id":"VideoBatch_12-01-2026_001","type":"video","caption":"A quay at dawn","studio_url":"/video"}]}"""))
        assertEquals("video", (done.pendingMedia.single()["type"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertTrue(CompletePayload.from(obj("""{"response":"Done."}""")).pendingMedia.isEmpty())
    }

    /** Fields the last backend release added to answers the app already reads; all optional. */
    @Test fun newerFieldsOfTheDirectorsAndVideoAnswersAreRead() {
        val mv = GxJson.decodeFromString(MusicVideoDto.serializer(), """{"id":7,"status":"generating","current_stage":"generating","dispatched":false,"warning":"Saved, but the render could not be queued.","storyboard_error":"ComfyUI stopped","clips":[
            {"index":0,"status":"done","lip_sync":{"state":"offset","offset_ms":180}},
            {"index":1,"status":"failed","error":"interrupted"},
            {"index":2,"status":"done","lip_sync":{"state":"in_sync"}},
            {"index":3,"status":"done"}]}""")
        assertEquals(false, mv.dispatched)
        assertEquals("ComfyUI stopped", mv.storyboardError)
        assertEquals(listOf("offset", null, "in_sync", null), mv.clips.map { it.lipSyncState })
        assertEquals(listOf(true, false, false, false), mv.clips.map { it.offVoice })
        assertEquals("interrupted", mv.clips[1].error)

        val production = GxJson.decodeFromString(ProductionDto.serializer(), """{"id":3,"status":"rendering","current_stage":"rendering","gpu_wait":{"stage":"rendering","reason":"a video render holds the card","since":"2026-12-01T09:00:00-05:00"},"shots":[{"id":11,"character_name":"Ranger","dialogue_text":"Hold the line.","image_loras_stale":true,"lip_sync":{"state":"low"}}]}""")
        assertEquals("rendering", (production.gpuWait!!["stage"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertTrue(production.shots.single().imageLorasStale)
        assertEquals("Hold the line.", production.shots.single().dialogueText)
        assertNull(GxJson.decodeFromString(ProductionDto.serializer(), """{"id":3,"gpu_wait":null}""").gpuWait)

        val status = GxJson.decodeFromString(VideoStatusDto.serializer(), """{"batch_id":"VideoBatch_12-01-2026_001","status":"completed","total_videos":2,"completed_videos":2,"flagged_videos":1,"needs_review_videos":1,"results":[{"item_id":"a","success":true,"review":{"state":"needs_review","reasons":["flicker"]}},{"item_id":"b","success":true}]}""")
        assertEquals(listOf(1, 1), listOf(status.flagged, status.needsReview))
        assertEquals("needs_review", (status.results.first().review!!["state"] as kotlinx.serialization.json.JsonPrimitive).content)
        val models = GxJson.decodeFromString(VideoModelsDto.serializer(), """{"total_vram_mb":16376,"models":[{"id":"wan22-14b-i2v","below_card_floor":true},{"id":"ltx2"}]}""")
        assertEquals(listOf(true, false), models.models.map { it.belowCardFloor })
        assertEquals(16376.0, models.totalVramMb!!, 0.0)
        val failure = GxJson.decodeFromString(FailureDto.serializer(), """{"kind":"vram_busy","label":"GPU busy","retryable":true,"retry_after_s":[60,180],"license":{"model":"some-model","ack":"non_commercial"}}""")
        assertEquals(listOf(60.0, 180.0), failure.retryAfterS)
        assertTrue(failure.license != null)
        assertTrue(GxJson.decodeFromString(FailureDto.serializer(), """{"kind":"oom","retry_after_s":[]}""").retryAfterS.isEmpty())
    }
}
