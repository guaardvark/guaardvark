package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress

/** The create routes against fixtures copied from their route code (fixtures/create/SOURCES.md). */
class CreateApiTest {
    private val server = MockWebServer()
    private val routes = mutableMapOf<String, MockResponse>()
    private fun fx(n: String) = CreateApiTest::class.java.getResource("/fixtures/create/$n")!!.readText()
    private fun json(code: Int, n: String) = MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(fx(n))

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                routes["${request.method} ${request.requestUrl!!.encodedPath}"]
                    ?: MockResponse().setResponseCode(404).setBody("""{"error":"Not Found","message":"Resource not found"}""")
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = server.shutdown()
    private val c by lazy { GxClient(MachineAddress(server.hostName, server.port), { null }) }
    private fun body(r: RecordedRequest) = GxJson.parseToJsonElement(r.body.readUtf8()).jsonObject

    @Test fun adjustOnASongBringsBackItsWordsLengthAndPlan() = runTest {
        routes["GET /api/files/document/472"] = json(200, "song_document_ace15.json")
        val meta = c.on(c.library, "/api/files/document/472") { document(472) }.data!!.metadata!!
        val r = soundRemake(meta, SoundOptions())!!
        assertEquals(SoundKind.MUSIC, r.kind)
        assertEquals(ACE_STEP_15, r.options.musicModel)
        assertEquals(70, r.options.musicSeconds)
        assertFalse(r.options.instrumental)
        val plan = r.arrangement!!
        assertTrue(plan.caption.startsWith("An unplugged acoustic song"))
        assertTrue(plan.lyrics!!.contains("The reindeer are laughing"))
        assertEquals(68, plan.bpmInt)
        assertEquals("G major", plan.keyscale)
        assertEquals("2", plan.meter)
        // Generate sends the accepted plan with its words, not an instrumental.
        val sent = soundRequest(r.kind, r.prompt, r.options, plan)
        assertEquals("false", sent.getValue("instrumental_only").jsonPrimitive.content)
        assertTrue(sent.getValue("lyrics").jsonPrimitive.content.contains("quacking the blues"))
        assertEquals("70", sent.getValue("duration_s").jsonPrimitive.content)
        assertEquals("true", sent.getValue("arrangement_accepted").jsonPrimitive.content)
    }

    @Test fun adjustOnAnEffectOrAnOlderSongFillsItsOwnTab() {
        val fx = GxJson.parseToJsonElement("""{"backend":"stable_audio_3_medium","prompt":"one sleigh bell hit","duration_s":4.0}""").jsonObject
        val e = soundRemake(fx, SoundOptions())!!
        assertEquals(SoundKind.FX, e.kind)
        assertEquals("one sleigh bell hit", e.prompt)
        assertEquals(4, e.options.fxSeconds)
        val v1 = GxJson.parseToJsonElement("""{"backend":"ace_step","style_prompt":"slow brass","lyrics":"walking home","requested_duration_s":44}""").jsonObject
        val s = soundRemake(v1, SoundOptions(musicModel = ACE_STEP_15))!!
        assertEquals("ace-step", s.options.musicModel)
        assertEquals("walking home", s.options.lyrics)
        assertEquals(40, s.options.musicSeconds)
        assertNull(s.arrangement)
        assertNull(soundRemake(GxJson.parseToJsonElement("{}").jsonObject, SoundOptions()))
    }

    @Test fun anEmptyLyricsBoxIsAnInstrumentalAsOnTheWebPage() {
        val o = SoundOptions()
        assertFalse(o.instrumental)
        assertTrue(soundRequest(SoundKind.MUSIC, "slow brass", o).getValue("instrumental_only").jsonPrimitive.content.toBoolean())
        val sung = soundRequest(SoundKind.MUSIC, "slow brass", o.copy(lyrics = "walking home"))
        assertEquals("false", sung.getValue("instrumental_only").jsonPrimitive.content)
        assertEquals("walking home", sung.getValue("lyrics").jsonPrimitive.content)
        // ACE-Step 1.5 takes its words from the plan, so an empty box does not force an instrumental.
        assertFalse(sungInstrumental(o.copy(musicModel = ACE_STEP_15)))
        assertTrue(sungInstrumental(o.copy(musicModel = ACE_STEP_15, instrumental = true)))
    }

    @Test fun promptsFollowBuildFinalPrompts() {
        assertEquals(listOf("a cat\nsecond"), buildPrompts(" a cat\nsecond ", perLine = false, lookAndFeel = "", quantity = 1))
        assertEquals(listOf("a, film", "a, film", "b, film", "b, film"), buildPrompts("a\n\n b \n", perLine = true, lookAndFeel = " film ", quantity = 2))
        assertTrue(buildPrompts("   ", perLine = false, lookAndFeel = "x", quantity = 3).isEmpty())
        assertEquals(IMAGE_MAX_QUANTITY, buildPrompts("a", false, "", 500).size)
        assertEquals(1, buildPrompts("a", false, "", 0).size)
        assertEquals(42L, parseSeed(" 42 "))
        assertNull(parseSeed("-1"))
        assertNull(parseSeed("4294967296"))
    }

    @Test fun imageModelsPresetsValidateAndQueue() = runTest {
        routes["GET /api/batch-image/models"] = json(200, "image_models.json")
        routes["GET /api/batch-image/presets"] = json(200, "image_presets.json")
        routes["POST /api/batch-image/validate-settings"] = json(200, "image_validate.json")
        routes["POST /api/batch-image/generate/prompts"] = json(201, "image_queued_201.json")
        val m = c.on(c.create, "m") { imageModels() }.data!!
        assertEquals(listOf("zimage-turbo", "sdxl"), m.models.map { it.id })
        assertFalse(m.models[1].isDownloaded)
        assertEquals("Gated on Hugging Face and this machine has no access.", m.unavailable.single().reason)
        assertEquals("zimage-turbo", m.autoModel)
        val p = c.on(c.create, "p") { imagePresets() }.data!!
        assertEquals(listOf("realistic", "artistic", "cartoon"), p.styles)
        assertEquals("Portrait", p.presets["portrait"]!!.label)
        assertTrue(c.on(c.create, "v") { validateImageSettings(JsonObject(mapOf("model" to kotlinx.serialization.json.JsonPrimitive("auto")))) }.data!!.isValid)
        server.takeRequest(); server.takeRequest(); server.takeRequest()

        val q = c.on(c.create, "g") { generateImages(imageRequest(buildPrompts("a\nb", true, "", 1), ImageOptions(seed = "7"))) }.data!!
        assertEquals("batch_20261031_120000_ab12", q.batchId)
        val sent = body(server.takeRequest())
        assertEquals(2, (sent["prompts"] as JsonArray).size)
        assertEquals("auto", sent["model"]!!.jsonPrimitive.content)
        assertEquals(JsonNull, sent["content_preset"])
        assertEquals("7", sent["seed"]!!.jsonPrimitive.content)
        // Size, steps and guidance are the model family's, filled in by the backend.
        assertFalse(sent.containsKey("width") || sent.containsKey("steps") || sent.containsKey("guidance"))
    }

    @Test fun imageRefusalAndFailedBatchCarryTheBackendText() = runTest {
        routes["POST /api/batch-image/generate/prompts"] = json(400, "image_unknown_model_400.json")
        routes["GET /api/batch-image/status/b1"] = json(200, "image_status_failed.json")
        try { c.on(c.create, "g") { generateImages(imageRequest(listOf("a"), ImageOptions(model = "nope"))) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.IMAGE)!!
            assertTrue(f.message.startsWith("Unknown image model 'nope'"))
            assertNull(f.startPlugin)
        }
        val s = c.on(c.create, "s") { imageStatus("b1") }.data!!
        val f = CreateFailure.of(s.failure, s.error, CreateSurface.IMAGE)!!
        assertEquals("Out of GPU memory", f.label)
        assertEquals("Lower the size or steps.", f.action)
    }

    @Test fun videoModelsQueueAndStatus() = runTest {
        routes["GET /api/batch-video/models"] = json(200, "video_models.json")
        routes["POST /api/batch-video/generate/text"] = json(200, "video_queued.json")
        routes["POST /api/batch-video/generate/image"] = json(200, "video_queued.json")
        routes["GET /api/batch-video/status/VideoBatch_10-31-2026_001"] = json(200, "video_status_running.json")
        routes["GET /api/batch-video/queue"] = json(200, "video_queue.json")
        val m = c.on(c.create, "m") { videoModels() }.data!!
        assertEquals(listOf("wan22-ti2v-5b", "ltx2"), m.models.filter { it.generates }.map { it.id })
        assertTrue(m.models.first().capabilities.i2v)
        server.takeRequest()

        val q = c.on(c.create, "t") { generateVideoFromText(videoRequest("a\nb", emptyList(), VideoOptions(lookAndFeel = "noir"))) }.data!!
        assertTrue(q.gpu!!.busy)
        val sent = body(server.takeRequest())
        assertEquals(listOf("a, noir", "b, noir"), (sent["prompts"] as JsonArray).map { it.jsonPrimitive.content })
        assertFalse(sent.containsKey("model"))
        assertFalse(sent.containsKey("duration_frames") || sent.containsKey("width") || sent.containsKey("num_inference_steps"))

        c.on(c.create, "i") { generateVideoFromImages(videoRequest("slow pan", listOf("412"), VideoOptions(model = "wan22-ti2v-5b"))) }
        val img = body(server.takeRequest())
        assertEquals("412", (img["image_paths"] as JsonArray).single().jsonPrimitive.content)
        assertEquals("slow pan", img["prompt"]!!.jsonPrimitive.content)
        assertEquals("wan22-ti2v-5b", img["model"]!!.jsonPrimitive.content)

        val s = c.on(c.create, "s") { videoStatus("VideoBatch_10-31-2026_001") }.data!!
        assertEquals(42.5, s.percent!!, 0.01)
        assertEquals("rendering", s.stage)
        assertTrue(c.on(c.create, "q") { videoQueue() }.data!!.queue.single().running)
    }

    @Test fun videoRefusalsOfferTheWebUiAction() = runTest {
        routes["POST /api/batch-video/generate/text"] = json(400, "video_not_installed_400.json")
        try { c.on(c.create, "t") { generateVideoFromText(videoRequest("a", emptyList(), VideoOptions(model = "ltx2"))) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.VIDEO)!!
            assertEquals("/video", f.installAt)
            assertEquals("Open Manage Video Models and install it.", f.action)
            assertNull(f.startPlugin)
        }
        routes["POST /api/batch-video/generate/text"] = json(400, "video_comfyui_down_400.json")
        try { c.on(c.create, "t") { generateVideoFromText(videoRequest("a", emptyList(), VideoOptions())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.VIDEO)!!
            assertEquals("comfyui", f.startPlugin)
            assertEquals("ComfyUI not running", f.label)
        }
    }

    @Test fun aMachineWithoutComfyuiIsOfferedTheInstallNotAStart() = runTest {
        // The standard body, with the failure record under error.details.
        routes["POST /api/batch-video/generate/text"] = json(409, "video_comfyui_not_installed_409.json")
        try { c.on(c.create, "t") { generateVideoFromText(videoRequest("a", emptyList(), VideoOptions())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.VIDEO)!!
            assertNull(f.startPlugin)
            assertTrue(f.installComfyui)
            assertEquals("comfyui_down", f.kind)
            assertEquals("ComfyUI not installed", f.label)
            assertTrue(f.message.startsWith("ComfyUI is not installed yet."))
        }
        // The flat body (error_code beside the sentence).
        routes["POST /api/audio-foundry/generate/music"] = json(409, "audio_comfyui_not_installed_409.json")
        try { c.on(c.create, "g") { generateMusic(JsonObject(emptyMap())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.SOUND)!!
            assertNull(f.startPlugin)
            assertTrue(f.installComfyui)
            assertEquals("comfyui_down", f.kind)
        }
        // An install the machine would not take: its sentence, and no button that could only fail.
        routes["POST /api/audio-foundry/generate/music"] = json(409, "comfyui_not_installable_409.json")
        try { c.on(c.create, "g") { generateMusic(JsonObject(emptyMap())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.SOUND)!!
            assertNull(f.startPlugin)
            assertFalse(f.installComfyui)
            assertTrue(f.message.contains("Repair or Restore"))
        }
        // A job's own failure record carries the same code.
        val record = FailureDto(kind = "comfyui_down", label = "ComfyUI not installed", message = "ComfyUI is not installed yet.", code = "COMFYUI_NOT_INSTALLED", installable = true)
        val queued = CreateFailure.of(record, null, CreateSurface.IMAGE)!!
        assertNull(queued.startPlugin)
        assertTrue(queued.installComfyui)
        assertEquals("comfyui", CreateFailure.of(record.copy(code = null, installable = null), null, CreateSurface.IMAGE)!!.startPlugin)

        routes["POST /api/plugins/comfyui/install"] = json(202, "comfyui_install_202.json")
        routes["GET /api/plugins/comfyui/update/status"] = json(200, "comfyui_install_status_succeeded.json")
        val started = c.on(c.create, "i") { installComfyui() }.data!!
        assertTrue(started.running)
        assertEquals("Downloading the new ComfyUI", started.phaseLabel)
        val ended = c.on(c.create, "s") { comfyuiInstallStatus() }.data!!
        assertTrue(ended.succeeded && !ended.running)
    }

    @Test fun soundBodiesFollowTheAudioPage() {
        val fx = soundRequest(SoundKind.FX, "door slam", SoundOptions())
        assertEquals("10", fx["duration_s"]!!.jsonPrimitive.content)
        assertEquals("true", fx["async"]!!.jsonPrimitive.content)
        val v1 = soundRequest(SoundKind.MUSIC, "lofi", SoundOptions(instrumental = false, lyrics = " la la "))
        assertEquals("la la", v1["lyrics"]!!.jsonPrimitive.content)
        assertFalse(v1.containsKey("model"))
        assertFalse(soundRequest(SoundKind.MUSIC, "lofi", SoundOptions(instrumental = true, lyrics = "la")).containsKey("lyrics"))
        assertEquals("la", soundRequest(SoundKind.MUSIC, "lofi", SoundOptions(lyrics = "la"))["lyrics"]!!.jsonPrimitive.content)
        val arr = GxJson.decodeFromString(ArrangementDto.serializer(), GxJson.parseToJsonElement(fx("plan_music.json")).jsonObject["arrangement"].toString())
        val v15 = soundRequest(SoundKind.MUSIC, "lofi", SoundOptions(musicModel = ACE_STEP_15), arr)
        assertEquals("warm lo-fi hip hop, vinyl crackle, mellow keys", v15["style_prompt"]!!.jsonPrimitive.content)
        assertEquals("84", v15["bpm"]!!.jsonPrimitive.content)
        assertEquals("4", v15["timesignature"]!!.jsonPrimitive.content)
        assertEquals("true", v15["arrangement_accepted"]!!.jsonPrimitive.content)
        assertFalse(v15.containsKey("vocal_language"))
        val speech = soundRequest(SoundKind.SPEECH, "hello", SoundOptions())
        assertFalse(speech.containsKey("voice_id"))
        assertEquals("af_heart", soundRequest(SoundKind.SPEECH, "hi", SoundOptions(voiceId = "af_heart"))["voice_id"]!!.jsonPrimitive.content)
    }

    @Test fun kokoroVoicesFromTheCatalog() {
        val v = GxJson.parseToJsonElement(fx("audio_voices.json")).jsonObject
        assertEquals(listOf("af_heart" to "Heart", "am_adam" to "Adam"), kokoroVoices(v))
        assertTrue(kokoroVoices(null).isEmpty())
    }

    @Test fun audioModelsJobAndRefusals() = runTest {
        routes["GET /api/audio-foundry/models"] = json(200, "audio_models.json")
        routes["POST /api/audio-foundry/generate/music"] = json(202, "audio_job_202.json")
        routes["GET /api/audio-foundry/jobs/af-7f3a"] = json(200, "audio_job_done.json")
        routes["POST /api/plugins/audio_foundry/start"] = json(200, "plugin_start.json")
        val m = c.on(c.create, "m") { audioModels() }
        assertFalse(m.plugin.running)
        assertEquals(listOf("ace-step", "ace-step-1.5", "minimax-music3-int8"), m.models.filter { it.group == "music" }.map { it.id })
        val started = c.on(c.create, "g") { generateMusic(soundRequest(SoundKind.MUSIC, "lofi", SoundOptions())) }
        assertEquals("af-7f3a", started["job_id"]!!.jsonPrimitive.content)
        val job = c.on(c.create, "j") { audioJob("af-7f3a") }
        assertEquals("done", job.status)
        assertEquals(412, audioDocumentId(job.result))
        assertTrue(c.on(c.create, "p") { startPlugin("audio_foundry") }.success)

        routes["POST /api/audio-foundry/generate/music"] = json(503, "audio_not_running_503.json")
        try { c.on(c.create, "g") { generateMusic(JsonObject(emptyMap())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.SOUND)!!
            assertEquals("audio_foundry", f.startPlugin)
            assertTrue(f.message.contains("Start the Audio Foundry plugin"))
        }
        routes["POST /api/audio-foundry/generate/music"] = json(400, "audio_needs_install_400.json")
        try { c.on(c.create, "g") { generateMusic(JsonObject(emptyMap())) }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.SOUND)!!
            assertEquals("/audio", f.installAt)
            assertTrue(f.message.startsWith("ACE-Step 1.5 is not installed"))
        }
    }

    @Test fun upscaleSendsTheFileAndExplainsRefusals() = runTest {
        routes["POST /api/upscaling/upscale/image"] = json(200, "upscale_image_200.json")
        routes["GET /api/upscaling/models"] = json(200, "upscale_models.json")
        assertEquals(listOf("RealESRGAN_x4plus"), upscaleModelNames(c.on(c.create, "m") { upscaleModels() }.data))
        server.takeRequest()
        val done = c.upscale("photo.jpg", "image/jpeg", 3, model = "RealESRGAN_x4plus") { "abc".byteInputStream() }
        assertEquals("/api/upscaling/output/image/photo_1a2b3c4d_upscaled.png", done["url"]!!.jsonPrimitive.content)
        val sent = server.takeRequest().body.readUtf8()
        assertTrue(sent.contains("name=\"file\"; filename=\"photo.jpg\""))
        assertTrue(sent.contains("RealESRGAN_x4plus"))
        assertTrue(upscalable("clip.MP4") && !upscalable("song.wav"))

        routes["POST /api/upscaling/upload"] = json(503, "upscale_not_running_503.json")
        try { c.upscale("clip.mp4", "video/mp4", 3, null) { "abc".byteInputStream() }; fail() } catch (e: GxError) {
            assertEquals("upscaling", CreateFailure.from(e, CreateSurface.UPSCALE)!!.startPlugin)
        }
        routes["POST /api/upscaling/upscale/image"] = json(409, "upscale_gpu_busy_409.json")
        try { c.upscale("photo.jpg", "image/jpeg", 3, null) { "abc".byteInputStream() }; fail() } catch (e: GxError) {
            val f = CreateFailure.from(e, CreateSurface.UPSCALE)!!
            assertTrue(f.message.startsWith("The GPU is busy"))
            assertNull(f.startPlugin)
        }
    }
}
