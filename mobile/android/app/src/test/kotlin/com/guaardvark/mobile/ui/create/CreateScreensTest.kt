package com.guaardvark.mobile.ui.create

import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performTextInput
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.AudioModelsDto
import com.guaardvark.mobile.net.CreateFailure
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.ImageModelsDto
import com.guaardvark.mobile.net.ImageOptions
import com.guaardvark.mobile.net.ImagePresetsDto
import com.guaardvark.mobile.net.SoundKind
import com.guaardvark.mobile.net.VideoModelsDto
import com.guaardvark.mobile.net.VideoOptions
import com.guaardvark.mobile.decode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** The create screens from fixtures/create (SOURCES.md names each route). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class CreateScreensTest {
    @get:Rule val rule = createComposeRule()
    private val imageModels = decode<Envelope<ImageModelsDto>>("create/image_models.json").data!!
    private val presets = decode<Envelope<ImagePresetsDto>>("create/image_presets.json").data!!
    private val videoModels = decode<Envelope<VideoModelsDto>>("create/video_models.json").data!!
    private val audio = decode<AudioModelsDto>("create/audio_models.json")

    private val imageState = ImageCreateState(
        models = imageModels.models, unavailable = imageModels.unavailable, autoModel = imageModels.autoModel,
        styles = presets.styles, presets = presets.presets.values.toList(),
    )

    @Test fun imagePromptThenGenerate() {
        var prompt = ""
        var generated = 0
        rule.setContent {
            WithWebStrings {
                ImageCreateContent(CreateCommon(prompt = "a red roadster at dusk"), imageState,
                    CommonActions(prompt = { prompt = it }, generate = { generated++ }), {}, {}, CreateNav())
            }
        }
        rule.onNodeWithTag("createPrompt").performTextInput("!")
        assertTrue(prompt.contains("!") && prompt.contains("red roadster"))
        rule.onNodeWithTag("createGenerate").assertIsEnabled().performClick()
        assertEquals(1, generated)
        rule.onNodeWithTag("createOptions").performClick()
        rule.onNodeWithText("Auto renders with Z-Image Turbo").assertExists()
        rule.onNodeWithText("Gated on Hugging Face and this machine has no access.").assertExists()
        rule.onNodeWithText("Realistic").assertExists()
    }

    @Test fun imageModelNotInstalledHoldsGenerate() {
        val s = imageState.copy(options = ImageOptions(model = "sdxl"))
        assertEquals("sdxl", s.needsInstall!!.id)
        rule.setContent { WithWebStrings { ImageCreateContent(CreateCommon(prompt = "x"), s, CommonActions(), {}, {}, CreateNav()) } }
        rule.onNodeWithTag("createGenerate").assertIsNotEnabled()
        rule.onNodeWithText("Open Manage models").assertExists()
    }

    @Test fun videoShowsPhotosForAnImageModelAndTheQueue() {
        val s = VideoCreateState(models = videoModels.models, activeT2v = videoModels.activeT2v, activeI2v = videoModels.activeI2v)
        assertTrue(s.takesImage)
        assertNull(s.notReady)
        assertEquals(listOf("wan22-ti2v-5b", "ltx2"), s.choices.map { it.id })
        assertEquals(listOf("wan22-ti2v-5b"), s.copy(startImages = listOf(StartImage("a.jpg", 1, false))).choices.map { it.id })
        assertEquals("ltx2", s.copy(options = VideoOptions(model = "ltx2")).notReady!!.id)
        assertFalse(s.copy(options = VideoOptions(model = "ltx2")).takesImage)
        var cameraTaps = 0
        var generated = 0
        rule.setContent {
            WithWebStrings {
                VideoCreateContent(CreateCommon(prompt = "waves at dusk"), s, CommonActions(generate = { generated++ }), {}, { cameraTaps++ }, {}, {}, CreateNav())
            }
        }
        rule.onNodeWithTag("camera").performClick()
        rule.onNodeWithTag("photos").assertExists()
        rule.onNodeWithTag("createGenerate").performClick()
        assertEquals(1, cameraTaps)
        assertEquals(1, generated)
    }

    @Test fun aChosenPhotoSaysThatItsXRemovesIt() {
        val photo = StartImage("roadster.jpg", 1, false)
        val s = VideoCreateState(models = videoModels.models, activeT2v = videoModels.activeT2v, activeI2v = videoModels.activeI2v, startImages = listOf(photo))
        val removed = mutableListOf<StartImage>()
        rule.setContent { WithWebStrings { VideoCreateContent(CreateCommon(prompt = "x"), s, CommonActions(), {}, {}, {}, { removed += it }, CreateNav()) } }
        rule.onNode(hasText("roadster.jpg") and hasContentDescription("Remove")).performClick()
        assertEquals(listOf(photo), removed)
    }

    @Test fun refusalOffersStartAndShowsTheBackendText() {
        var started: String? = null
        val f = CreateFailure("ComfyUI is not running.", label = "ComfyUI not running", action = "Start the ComfyUI plugin.", startPlugin = "comfyui")
        rule.setContent {
            WithWebStrings {
                VideoCreateContent(CreateCommon(prompt = "x", failure = f), VideoCreateState(models = videoModels.models), CommonActions(startPlugin = { started = it }),
                    {}, {}, {}, {}, CreateNav())
            }
        }
        rule.onNodeWithText("ComfyUI is not running.").assertExists()
        rule.onNodeWithTag("startPlugin").performClick()
        assertEquals("comfyui", started)
    }

    @Test fun aMachineWithoutComfyuiOffersTheInstallAndThenSendsTheRequest() {
        var installs = 0
        var sent = 0
        val f = CreateFailure("ComfyUI is not installed yet.", label = "ComfyUI not installed", kind = "comfyui_down", installComfyui = true)
        rule.setContent {
            WithWebStrings {
                VideoCreateContent(CreateCommon(prompt = "x", failure = f), VideoCreateState(models = videoModels.models),
                    CommonActions(generate = { sent++ }, installComfyui = { then -> installs++; then() }), {}, {}, {}, {}, CreateNav())
            }
        }
        rule.onNodeWithText("ComfyUI is not installed yet.").assertExists()
        rule.onNodeWithTag("startPlugin").assertDoesNotExist()
        rule.onNodeWithText("Install ComfyUI").assertExists()
        rule.onNodeWithTag("installComfyui").performClick()
        assertEquals(1, installs)
        assertEquals(1, sent)
    }

    @Test fun anInstallUnderWayShowsItsProgressAndCannotBePressedAgain() {
        var installs = 0
        val f = CreateFailure("ComfyUI is not installed yet.", installComfyui = true)
        rule.setContent {
            WithWebStrings {
                VideoCreateContent(CreateCommon(prompt = "x", failure = f, installingComfyui = "Downloading the new ComfyUI 40%"), VideoCreateState(models = videoModels.models),
                    CommonActions(installComfyui = { installs++ }), {}, {}, {}, {}, CreateNav())
            }
        }
        rule.onNodeWithText("Installing ComfyUI… Downloading the new ComfyUI 40%").assertExists()
        rule.onNodeWithTag("installComfyui").assertIsNotEnabled()
        assertEquals(0, installs)
    }

    @Test fun aMachineThatWouldNotTakeTheInstallShowsItsSentenceOnly() {
        val f = CreateFailure("Open the ComfyUI card on the Plugins page and press the Repair or Restore button it shows.", kind = "comfyui_down")
        rule.setContent {
            WithWebStrings {
                VideoCreateContent(CreateCommon(prompt = "x", failure = f), VideoCreateState(models = videoModels.models), CommonActions(), {}, {}, {}, {}, CreateNav())
            }
        }
        rule.onNodeWithText("Open the ComfyUI card on the Plugins page and press the Repair or Restore button it shows.").assertExists()
        rule.onNodeWithTag("installComfyui").assertDoesNotExist()
        rule.onNodeWithTag("startPlugin").assertDoesNotExist()
    }

    @Test fun songKindsLyricsAndArrangeStep() {
        var kind: SoundKind? = null
        var arranged = 0
        val base = SoundCreateState(plugin = audio.plugin, models = audio.models)
        rule.setContent {
            WithWebStrings {
                SoundCreateContent(CreateCommon(prompt = "lofi beat"), base.copy(options = base.options.copy(instrumental = false)),
                    CommonActions(), SoundActions(kind = { kind = it }, arrange = { arranged++ }), CreateNav())
            }
        }
        rule.onNodeWithTag("lyrics").assertExists()
        rule.onNodeWithTag("startAudio").assertExists()
        rule.onNodeWithTag("sound-FX").performClick()
        assertEquals(SoundKind.FX, kind)
        // ACE-Step 1.5 plans first; Generate reads "Arrange" until the plan is shown.
        val ace15 = base.copy(options = base.options.copy(musicModel = "ace-step-1.5"))
        assertTrue(ace15.ace15)
        assertEquals("ace-step-1.5", ace15.missing!!.id)
        assertNull(base.missing)
        assertTrue(base.copy(options = base.options.copy(musicModel = "minimax-music3-int8")).let { !it.needsService })
    }

    @Test fun upscaleSourceAndRun() {
        var ran = 0
        rule.setContent {
            WithWebStrings {
                UpscaleContent(CreateCommon(), UpscaleState(source = UpscaleSource("photo.jpg", documentId = 4), models = listOf("RealESRGAN_x4plus"), modelsLoaded = true, model = "RealESRGAN_x4plus"),
                    CreateNav(), UpscaleActions(run = { ran++ }))
            }
        }
        rule.onNodeWithText("Upscale photo.jpg").assertExists()
        rule.onNodeWithTag("upscaleRun").performClick()
        assertEquals(1, ran)
        assertTrue(UpscaleSource("clip.mov").video)
    }

    @Test fun aFinishedBatchShowsWhatItMadeAndOpensIt() {
        val made = listOf(
            com.guaardvark.mobile.net.FileDto(kotlinx.serialization.json.JsonPrimitive(125), "ImageGen_001.png", media = "image"),
            com.guaardvark.mobile.net.FileDto(kotlinx.serialization.json.JsonPrimitive(126), "ImageGen_002.png", media = "image"),
        )
        val done = Tracked("ImageBatch_1", "a harbor at dusk", status = "completed", results = made, resultsTotal = 5)
        var media = 0
        rule.setContent {
            WithWebStrings { ImageCreateContent(CreateCommon(tracked = listOf(done)), imageState, CommonActions(), {}, {}, CreateNav(openMedia = { media++ })) }
        }
        rule.onNodeWithTag("trackedResults").assertExists()
        rule.onNodeWithTag("openMedia").assertExists()
        rule.onNodeWithText("Activity").assertDoesNotExist()
        // The batch made 5; the card shows 2 and says how many more, which opens Media.
        rule.onNodeWithTag("mediaStripMore").performClick()
        assertEquals(1, media)
        // A still opens full screen over the create screen, at that file, and the card stays.
        rule.onNodeWithTag("mediaStripItem-1").performClick()
        rule.onNodeWithTag("fullScreenPager").assertExists()
        rule.onNodeWithText("2 of 2").assertExists()
    }

    @Test fun aRunningBatchStillLeadsToActivity() {
        val running = Tracked("ImageBatch_2", "a harbor at dusk", status = "running", percent = 40)
        rule.setContent { WithWebStrings { ImageCreateContent(CreateCommon(tracked = listOf(running)), imageState, CommonActions(), {}, {}, CreateNav()) } }
        rule.onNodeWithTag("trackedResults").assertDoesNotExist()
        rule.onNodeWithTag("openMedia").assertDoesNotExist()
    }

    @Test fun aFailedCardOffersTryAgainWithItsPrompt() {
        val failed = Tracked("ImageBatch_3", "a harbor at dusk", status = "failed", failure = CreateFailure("ComfyUI was not running"), again = "a harbor at dusk\nthe same harbor at night")
        var retried: Tracked? = null
        rule.setContent { WithWebStrings { ImageCreateContent(CreateCommon(tracked = listOf(failed)), imageState, CommonActions(retry = { retried = it }), {}, {}, CreateNav()) } }
        rule.onNodeWithTag("trackedRetry").performClick()
        assertEquals("a harbor at dusk\nthe same harbor at night", retried?.again)
        rule.onNodeWithText("Activity").assertExists()
    }

    @Test fun aCardThatCannotBeRepeatedOrWasCancelledHasNoTryAgain() {
        val fromPhoto = Tracked("VideoBatch_1", "IMG_0042.jpg", status = "failed", failure = CreateFailure("Out of memory"))
        val cancelled = Tracked("ImageBatch_4", "a harbor at dusk", status = "cancelled", again = "a harbor at dusk")
        rule.setContent { WithWebStrings { ImageCreateContent(CreateCommon(tracked = listOf(fromPhoto, cancelled)), imageState, CommonActions(), {}, {}, CreateNav()) } }
        rule.onNodeWithTag("trackedRetry").assertDoesNotExist()
        // Only the failed one leads to Activity; a cancelled job has nothing more there.
        rule.onNodeWithText("Activity").assertExists()
    }
}
