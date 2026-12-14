package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory

/**
 * VarkVid, Long Take, video to GIF and the song file format against answers written by the
 * backend's own handlers (fixtures/studio/SOURCES.md). Requests are answered by an interceptor,
 * so no connection is opened.
 */
class StudioApiTest {
    private val routes = mutableMapOf<String, Pair<Int, String>>()
    private val seen = mutableListOf<Request>()

    private fun fx(n: String) = StudioApiTest::class.java.getResource("/fixtures/studio/$n")!!.readText()
    private fun route(method: String, path: String, code: Int, fixture: String) { routes["$method $path"] = code to fx(fixture) }

    private val http = OkHttpClient.Builder().addInterceptor { chain ->
        val r = chain.request()
        seen += r
        val (code, text) = routes["${r.method} ${r.url.encodedPath}"] ?: (404 to """{"error":"Not Found","message":"Resource not found"}""")
        Response.Builder().request(r).protocol(Protocol.HTTP_1_1).code(code).message("fixture")
            .body(text.toResponseBody("application/json".toMediaType())).build()
    }.build()

    private val retrofit = Retrofit.Builder().baseUrl("http://192.0.2.10:5000/").client(http)
        .addConverterFactory(GxJson.asConverterFactory("application/json".toMediaType())).build()
    private val varkvid = retrofit.create(VarkVidApi::class.java)
    private val takes = retrofit.create(LongTakeApi::class.java)
    private val gifs = retrofit.create(VideoGifApi::class.java)
    private val c = GxClient(MachineAddress("192.0.2.10", 5000), { null })

    private fun sent(): JsonObject = Buffer().also { seen.last().body!!.writeTo(it) }.readUtf8().let { GxJson.parseToJsonElement(it).jsonObject }
    private fun JsonObject.s(k: String) = this[k]?.jsonPrimitive?.content

    @Test fun varkVidStatusSaysWhatAPlanCanAskFor() = runTest {
        route("GET", "/api/varkvid/status", 200, "varkvid_status.json")
        val s = c.on(varkvid, "s") { status() }.data!!
        assertEquals(VARKVID_LENGTHS, s.lengths)
        assertTrue(s.melt && s.canSpeak && s.canRender)
        assertEquals("planner-test", s.model)
        assertEquals(listOf("af_heart", "am_michael"), s.voiceGroups.first().voices.map { it.id })
        assertEquals("clone:narrator.wav", s.savedVoices.single().id)
        assertEquals(listOf("en_US-ryan-high"), s.voices["piper"])
        assertEquals("calm-01", s.tracks.single().id)
        assertTrue(s.looks.isNotEmpty() && s.looks.all { it.id.isNotEmpty() })
        val limits = s.limits!!
        assertTrue(limits.brief!! > limits.briefMin!!)
        assertTrue("title" in s.templates)
        // An answer with nothing in it still reads: nothing can render there.
        assertFalse(GxJson.decodeFromString(VarkVidStatusDto.serializer(), "{}").canRender)
    }

    @Test fun varkVidBodiesFollowThePage() {
        val plan = varkVidPlanRequest(VarkVidAsk("  How a tide table works. "), notes = "shorter")
        assertEquals("How a tide table works.", plan.s("brief"))
        assertEquals("shorter", plan.s("notes"))
        assertEquals(listOf("wide"), (plan["shapes"] as JsonArray).map { it.jsonPrimitive.content })
        // No length: the plan route then uses its own, and make chooses one from the brief.
        assertFalse(plan.containsKey("seconds") || plan.containsKey("look") || plan.containsKey("previous"))
        val make = varkVidMakeRequest(VarkVidAsk("A brief.", seconds = 90, shapes = VARKVID_SHAPES, voice = "af_heart", track = "none"), review = true, document = "412")
        assertEquals("90", make.s("seconds"))
        assertEquals("true", make.s("review"))
        assertEquals("af_heart", make.s("voice"))
        assertEquals("none", make.s("track"))
        assertEquals("412", make.s("document"))
        assertEquals(JsonObject(emptyMap()), varkVidRunRenderRequest())
        assertEquals("tall", (varkVidRunRenderRequest(shapes = listOf("tall"))["shapes"] as JsonArray).single().jsonPrimitive.content)
        val revise = varkVidReviseRequest(" make shot 2 shorter ", review = false)
        assertEquals("make shot 2 shorter", revise.s("instruction"))
        assertEquals("false", revise.s("review"))
    }

    @Test fun aPlanIsReadBackFromItsToolJob() = runTest {
        route("POST", "/api/varkvid/plan", 202, "varkvid_plan_202.json")
        val started = c.on(varkvid, "p") { plan(varkVidPlanRequest(VarkVidAsk("Explain how to read a tide table.", seconds = 30))) }.data!!
        assertTrue(started.jobId.startsWith("tooljob_"))
        assertEquals(ToolJobState.QUEUED, started.state)
        assertNull(started.result)
        assertNull(started.progressKey)
        assertEquals("30", sent().s("seconds"))

        route("GET", "/api/tools/jobs/${started.jobId}", 200, "tooljob_plan_done.json")
        val done = c.on(varkvid, "j") { toolJob(started.jobId, waitS = 20) }.data!!
        assertEquals("20", seen.last().url.queryParameter("wait_s"))
        val result = done.result!!
        assertTrue(done.state.finished && result.success)
        val plan = result.plan!!
        assertEquals("How a tide table works", plan.title)
        assertEquals(listOf("title", "closing"), plan.scenes.map { it.template })
        assertEquals("A tide table fits a whole day of water on one line.", plan.scenes.first().narration)
        assertEquals(41.0, plan.estimate!!.seconds!!, 0.0)
        assertEquals(28.0, plan.estimatedSeconds!!, 0.0)
        // The plan goes back to the machine as it came, with the keys this app has no field for.
        val body = varkVidRenderRequest(result.planJson!!, voice = "af_heart")
        assertTrue(body["plan"]!!.jsonObject.containsKey("repairs") && body["plan"]!!.jsonObject.containsKey("planner"))
        assertEquals("auto", body.s("engine"))
    }

    @Test fun aMadeVideoNamesItsRunItsPlanAndItsFiles() = runTest {
        route("POST", "/api/varkvid/make", 202, "varkvid_make_202.json")
        val started = c.on(varkvid, "m") { make(varkVidMakeRequest(VarkVidAsk("Explain how to read a tide table."), review = true)) }.data!!
        assertNotNull(started.runId)
        assertEquals(12, started.progressKey!!.length)
        assertTrue(started.seconds!!.toInt() in VARKVID_LENGTHS)
        assertFalse(sent().containsKey("seconds"))

        route("GET", "/api/tools/jobs/review", 200, "tooljob_make_review_done.json")
        val review = c.on(varkvid, "j") { toolJob("review") }.data!!.result!!
        assertTrue(review.forReview && review.videos.isEmpty())
        assertEquals("20261201-090000-tide-table", review.runId)
        assertTrue(review.text!!.startsWith("Plan written for VarkVid run"))
        assertEquals(2, review.plan!!.shots.size)
        assertEquals("Explain how to read a tide table.", review.plan!!.asked!!.brief)

        route("GET", "/api/tools/jobs/rendered", 200, "tooljob_make_rendered_done.json")
        val rendered = c.on(varkvid, "j") { toolJob("rendered") }.data!!.result!!
        assertFalse(rendered.forReview)
        assertEquals("/api/varkvid/files/20261201-090000-tide-table/wide/video.mp4", rendered.videos["wide"])
        assertEquals("http://192.0.2.10:5000/api/varkvid/files/20261201-090000-tide-table/wide/video.mp4", c.resolve(rendered.videos["wide"]!!))

        // A render started from a plan card answers with the run itself.
        route("GET", "/api/tools/jobs/card", 200, "tooljob_render_done.json")
        val card = c.on(varkvid, "j") { toolJob("card") }.data!!.result!!
        assertEquals("20261201-090000-tide-table", card.runId)
        assertTrue(card.run!!.rendered)
        assertEquals(rendered.videos, card.videos)
        assertNull(card.text)
    }

    @Test fun aToolJobThatFailsWaitsOrIsGoneIsToldApart() = runTest {
        route("GET", "/api/tools/jobs/failed", 200, "tooljob_failed.json")
        val failed = c.on(varkvid, "j") { toolJob("failed") }.data!!
        assertEquals(ToolJobState.FAILED, failed.state)
        assertEquals("No chat model is set. Pick one in Settings.", failed.result?.error)
        assertNull(failed.result?.plan)

        route("GET", "/api/tools/jobs/waiting", 200, "tooljob_waiting_for_gpu.json")
        val waiting = c.on(varkvid, "j") { toolJob("waiting") }.data!!
        assertEquals(ToolJobState.QUEUED, waiting.state)
        assertTrue(waiting.note!!.startsWith("Waiting for the GPU"))

        route("GET", "/api/tools/jobs/gone", 404, "tooljob_restarted_404.json")
        try { c.on(varkvid, "j") { toolJob("gone") }; fail() } catch (e: GxError.Server) {
            assertEquals(404, e.status)
            assertEquals("restarted", e.body!!.s("reason"))
            assertTrue(e.serverMessage!!.contains("before the Guaardvark backend last restarted"))
        }

        // A status word or result shape from a newer machine reads as "still going", never as a crash.
        val newer = GxJson.decodeFromString(ToolJobDto.serializer(), """{"job_id":"tooljob_abc123_0123456789ab","status":"paused","result":{"success":true,"output":[1,2]},"lane":3}""")
        assertEquals(ToolJobState.UNKNOWN, newer.state)
        assertFalse(newer.state.finished)
        assertNull(newer.result?.plan)
        assertEquals(emptyMap<String, String>(), newer.result?.videos)
    }

    @Test fun varkVidRunsProgressAndRefusals() = runTest {
        route("GET", "/api/varkvid/runs", 200, "varkvid_runs.json")
        val run = c.on(varkvid, "r") { runs() }.data!!.runs.single()
        assertTrue(run.rendered)
        val wide = run.shapes["wide"]!!
        assertEquals("/api/varkvid/files/${run.id}/wide/video.mp4", wide.video)
        assertEquals("/api/varkvid/runs/${run.id}/poster/wide", wide.poster)
        assertEquals(12L, wide.bytes)
        assertEquals("Explain how to read a tide table.", run.planned!!.asked!!.brief)

        route("GET", "/api/varkvid/runs/kept", 200, "varkvid_run_review.json")
        val kept = c.on(varkvid, "r") { run("kept") }.data!!
        assertFalse(kept.rendered)
        assertEquals(2, kept.planned!!.shots.size)
        route("PUT", "/api/varkvid/runs/kept/plan", 200, "varkvid_run_review.json")
        c.on(varkvid, "r") { savePlan("kept", JsonObject(mapOf("plan" to kept.plan!!))) }
        assertTrue(sent()["plan"]!!.jsonObject.containsKey("asked"))

        route("GET", "/api/varkvid/progress/idle", 200, "varkvid_progress_idle.json")
        route("GET", "/api/varkvid/progress/draw", 200, "varkvid_progress_draw.json")
        val idle = c.on(varkvid, "p") { progress("idle") }.data!!
        assertEquals(VarkVidStage.IDLE, idle.state)
        assertEquals(0.0, idle.share, 0.0)
        val draw = c.on(varkvid, "p") { progress("draw") }.data!!
        assertEquals(VarkVidStage.DRAW, draw.state)
        assertEquals("Drawing the shots", draw.stage)
        assertEquals(0.25, draw.share, 0.0)
        assertEquals(listOf<Any?>("wide", 1, 2), listOf(draw.shape, draw.position, draw.count))
        // A machine that leaves "code" out of an idle answer, and a stage this app has no name for.
        assertEquals(VarkVidStage.IDLE, GxJson.decodeFromString(VarkVidProgressDto.serializer(), """{"stage":"","share":0}""").state)
        assertEquals(VarkVidStage.UNKNOWN, GxJson.decodeFromString(VarkVidProgressDto.serializer(), """{"stage":"Mixing","code":"mix","share":0.9}""").state)

        route("POST", "/api/varkvid/plan", 400, "varkvid_brief_too_short_400.json")
        try { c.on(varkvid, "p") { plan(varkVidPlanRequest(VarkVidAsk(""))) }; fail() } catch (e: GxError.Server) {
            assertEquals("BRIEF_TOO_SHORT", e.code)
            assertEquals("Say what the video is about, in a sentence or two.", e.serverMessage)
        }
        route("POST", "/api/varkvid/runs/kept/render", 400, "varkvid_cannot_render_400.json")
        try { c.on(varkvid, "r") { renderRun("kept") }; fail() } catch (e: GxError.Server) {
            assertEquals("CANNOT_RENDER", e.code)
        }
        route("GET", "/api/varkvid/runs/none", 404, "varkvid_run_not_found_404.json")
        try { c.on(varkvid, "r") { run("none") }; fail() } catch (e: GxError.Server) {
            assertEquals("NOT_FOUND", e.code)
        }
    }

    @Test fun aLongTakeIsCreatedPolledAndRead() = runTest {
        route("POST", "/api/long-shot", 202, "long_take_created_202.json")
        val body = longTakeRequest(" One push along the quay at dawn. ", 10.0, aspectRatio = "16:9", size = "draft")
        val created = c.on(takes, "c") { create(body) }
        assertEquals("One push along the quay at dawn.", sent().s("brief"))
        assertEquals("draft", sent()["settings"]!!.jsonObject.s("size"))
        assertFalse(sent().containsKey("run_through") || sent().containsKey("style"))
        assertTrue(created.id.startsWith("ls_"))
        assertTrue(created.running)
        assertEquals("plan", created.stage)
        assertEquals("task-contract", created.taskId)
        assertNull(created.plan)
        assertEquals(2, created.layout!!.segments)
        assertEquals(listOf<String?>("16:9", "draft"), listOf(created.aspectRatio, created.size))
        assertNotNull(created.settings!!["seed"])

        route("GET", "/api/long-shot/${created.id}", 200, "long_take_running.json")
        val running = c.on(takes, "t") { take(created.id) }
        assertEquals("starting", running.heartbeat?.phase)
        assertTrue(running.heartbeat?.ageS!! >= 0.0)

        route("GET", "/api/long-shot/done", 200, "long_take_done.json")
        val done = c.on(takes, "t") { take("done") }
        assertEquals(LongTakeState.DONE, done.state)
        assertFalse(done.running || done.finalStale)
        assertEquals("/api/long-shot/${done.id}/file/take.mp4", done.finalUrl)
        assertNull(done.heartbeat)
        assertEquals("standard", done.estimate!!.speedProfile)
        assertEquals(false, done.lightningInstalled)
        val plan = done.plan!!
        assertEquals("push_in", plan.move)
        assertEquals("Push toward the crane. Rise to the cab.", plan.motion)
        assertEquals(listOf(LongTakeRowState.DONE, LongTakeRowState.PENDING, LongTakeRowState.FAILED), plan.keyframes.map { it.state })
        assertEquals("/api/long-shot/${done.id}/file/keyframes/k0.png", plan.keyframes.first().url)
        assertEquals("the image model ran out of memory", plan.keyframes.last().error)
        assertTrue(plan.keyframes.first().canNest && !plan.keyframes.last().canNest)
        assertEquals(listOf(LongTakeRowState.PENDING, LongTakeRowState.STALE), plan.segments.map { it.state })
        assertEquals(1234567L, plan.segments.last().seed)
        assertEquals(311.5, plan.segments.last().renderS!!, 0.0)
    }

    @Test fun longTakesListLimitsAndRefusals() = runTest {
        route("GET", "/api/long-shot", 200, "long_takes.json")
        val listed = c.on(takes, "l") { list() }
        assertEquals(2, listed.takes.size)
        val failed = listed.takes.first { it.state == LongTakeState.FAILED }
        assertNull(failed.finalUrl)
        val done = listed.takes.first { it.state == LongTakeState.DONE }
        assertEquals("/api/long-shot/${done.id}/file/take.mp4", done.finalUrl)
        assertEquals("Along the quay", done.title)
        val limits = listed.limits!!
        assertEquals(4.0, limits.minS!!, 0.0)
        val length = limits.lengths.first()
        assertEquals(5.0, length.durationS!!, 0.0)
        assertTrue(length.estimates["16:9"]!!.containsKey("full"))
        assertEquals(2, listed.canvases["16:9"]!!["full"]!!.size)
        assertEquals("moss-image", listed.defaultKeyframeModel)
        assertEquals("Ranger", listed.cast.single().name)
        assertEquals(listOf("moss-image"), listed.keyframeModels.map { it.id })

        route("POST", "/api/long-shot/x/replan", 409, "long_take_running_409.json")
        try { c.on(takes, "r") { replan("x") }; fail() } catch (e: GxError.Server) {
            assertEquals(409, e.status)
            assertEquals("the plan stage is still running", e.serverMessage)
        }
        route("GET", "/api/long-shot/ls_000000000000", 404, "long_take_not_found_404.json")
        try { c.on(takes, "t") { take("ls_000000000000") }; fail() } catch (e: GxError.Server) {
            assertEquals("unknown long shot", e.serverMessage)
        }
        route("DELETE", "/api/long-shot/x", 200, "long_take_deleted.json")
        assertNotNull(c.on(takes, "d") { delete("x") }["deleted"])

        assertEquals(JsonObject(emptyMap()), longTakeOnly(null))
        assertEquals(listOf("0", "2"), (longTakeOnly(listOf(0, 2))["only"] as JsonArray).map { it.jsonPrimitive.content })
        // A take from a machine with a status this app has no name for, and no other field.
        val newer = GxJson.decodeFromString(LongTakeDto.serializer(), """{"id":"ls_0123456789ab","status":"upscaling"}""")
        assertEquals(LongTakeState.UNKNOWN, newer.state)
        assertFalse(newer.running)
        assertEquals(LongTakeRowState.UNKNOWN, LongTakeRowState.of("skipped"))
    }

    @Test fun aGifIsSuggestedMadeAndRefused() = runTest {
        route("GET", "/api/video-gif/limits", 200, "gif_limits.json")
        route("GET", "/api/video-gif/probe", 200, "gif_probe.json")
        route("POST", "/api/video-gif/convert", 201, "gif_made_201.json")
        val limits = c.on(gifs, "l") { limits() }.data!!
        assertEquals(listOf("original", "1:1", "4:5", "9:16", "16:9"), limits.aspects)
        assertEquals(30.0, limits.maxDurationS!!, 0.0)
        assertEquals(listOf(4, 30, 120, 960), listOf(limits.minFps, limits.maxFps, limits.minWidth, limits.maxWidth))

        val probe = c.on(gifs, "p") { probe(1, aspect = "1:1") }.data!!
        assertEquals(listOf("1", "1:1"), listOf(seen.last().url.queryParameter("document_id"), seen.last().url.queryParameter("aspect")))
        assertNull(seen.last().url.queryParameter("fps"))
        assertEquals("quay.mp4", probe.filename)
        assertEquals(listOf<Any?>(1280, 720, "16:9"), probe.source?.let { listOf(it.width, it.height, it.aspect) })
        val s = probe.suggestion!!
        assertEquals(6.0, s.duration!!, 0.0)
        assertFalse(s.ratioMeasured)
        assertTrue(s.notes.isNotEmpty())
        assertEquals(s.estimatedBytes, estimatedGifBytes(s.width!!, s.height!!, s.frames!!, s.bytesPerPixelFrame!!))
        assertEquals(limits.aspects, probe.aspects.map { it.id })
        assertTrue(probe.aspects.first().sizes.first().width > 0)

        val made = c.on(gifs, "c") { convert(gifRequest(1, start = 1.0, duration = 2.0, fps = 8, width = 320, aspect = "1:1", loop = false)) }.data!!
        assertEquals(listOf("1", "8", "320", "1:1", "false"), listOf("document_id", "fps", "width", "aspect", "loop").map { sent().s(it) })
        assertEquals("quay.gif", made.filename)
        assertEquals(".gif", made.type)
        assertNotNull(made.id)
        val gif = made.gif!!
        assertEquals(listOf<Any?>(100L, 16, 320, 320, false, "1:1"), listOf(gif.sizeBytes, gif.frames, gif.width, gif.height, gif.loop, gif.aspect))
        assertEquals(8.0, gif.fps!!, 0.0)
        assertEquals("video_to_gif", made.metadata!!.s("tool"))
        // Only the document and the loop are sent when nothing was chosen: the machine fills in its suggestion.
        assertEquals(setOf("document_id", "loop"), gifRequest(7).keys)

        route("POST", "/api/video-gif/convert", 400, "gif_invalid_field_400.json")
        try { c.on(gifs, "c") { convert(gifRequest(1, fps = 500)) }; fail() } catch (e: GxError.Server) {
            assertEquals("INVALID_FIELD", e.code)
            assertTrue(e.serverMessage!!.contains("fps"))
        }
        route("POST", "/api/video-gif/convert", 400, "gif_not_a_video_400.json")
        try { c.on(gifs, "c") { convert(gifRequest(2)) }; fail() } catch (e: GxError.Server) {
            assertEquals("NOT_A_VIDEO", e.code)
        }
    }

    @Test fun aSongIsAskedForAsWavOrMp3() {
        val wav = soundRequest(SoundKind.MUSIC, "slow brass", SoundOptions())
        assertFalse(wav.containsKey("output_format"))
        val mp3 = soundRequest(SoundKind.MUSIC, "slow brass", SoundOptions(musicFormat = "mp3"))
        assertEquals("mp3", mp3.s("output_format"))
        // MiniMax Music 3 writes FLAC whatever is asked, and effects and speech have no choice.
        assertFalse(soundRequest(SoundKind.MUSIC, "slow brass", SoundOptions(musicModel = "minimax-music3-int8", musicFormat = "mp3")).containsKey("output_format"))
        assertFalse(soundRequest(SoundKind.FX, "door", SoundOptions(musicFormat = "mp3")).containsKey("output_format"))
        assertFalse(soundRequest(SoundKind.MUSIC, "slow brass", SoundOptions(musicFormat = "flac")).containsKey("output_format"))
        assertTrue(songFormatOffered("ace-step") && songFormatOffered(ACE_STEP_15) && !songFormatOffered("minimax-music3-int8"))

        val sidecar = GxJson.decodeFromString(AudioJobDto.serializer(), fx("audio_job_done_mp3.json"))
        assertEquals("done", sidecar.status)
        assertEquals("saving", sidecar.progress!!.stage)
        assertEquals(41, audioDocumentId(sidecar.result))
        assertEquals("mp3", audioFileFormat(sidecar.result))
        val music3 = GxJson.decodeFromString(AudioJobDto.serializer(), fx("audio_job_music3_done.json"))
        assertEquals(42, audioDocumentId(music3.result))
        assertEquals("flac", audioFileFormat(music3.result))
        val failed = GxJson.decodeFromString(AudioJobDto.serializer(), fx("audio_job_music3_failed.json"))
        assertEquals("error", failed.status)
        assertEquals("comfyui_down", failed.errorKind)
        assertNull(audioFileFormat(failed.result))
    }
}
