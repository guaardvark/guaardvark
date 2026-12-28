package com.guaardvark.mobile.ui.create

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.unit.dp
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.ImageTo3dCapsDto
import com.guaardvark.mobile.net.Model3dDto
import com.guaardvark.mobile.net.Model3dListDto
import com.guaardvark.mobile.net.ToolJobDto
import com.guaardvark.mobile.ui.model3d.ModelViewerContent
import com.guaardvark.mobile.ui.model3d.RoomAsk
import com.guaardvark.mobile.ui.model3d.StageState
import com.guaardvark.mobile.ui.model3d.ViewerActions
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/** The 3D page from fixtures/studio (SOURCES.md names each route). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ImageTo3dScreenTest {
    @get:Rule val rule = createComposeRule()
    private val caps = decode<Envelope<ImageTo3dCapsDto>>("studio/image3d_capabilities.json").data!!
    private val models = decode<Envelope<Model3dListDto>>("studio/image3d_models.json").data!!.models
    private val ready = ImageTo3dState(caps = caps, models = models, modelsRead = true)
    private val picked = ready.copy(source = Picture3d("roadster.png", documentId = 7))

    private fun show(state: ImageTo3dState, common: CreateCommon = CreateCommon(), actions: ImageTo3dActions = ImageTo3dActions()) =
        rule.setContent { WithWebStrings { ImageTo3dContent(common, state, CreateNav(), actions) } }

    @Test fun makeWaitsForAPicture() {
        show(ready)
        rule.onNodeWithTag("model3dMake").assertIsNotEnabled()
    }

    @Test fun aPictureThenMake() {
        var made = 0
        show(picked, actions = ImageTo3dActions(make = { made++ }))
        rule.onNodeWithTag("model3dMake").assertIsEnabled().performClick()
        assertEquals(1, made)
    }

    @Test fun aRunShowsWhatItIsDoingAndHoldsMake() {
        show(picked.copy(run = Run3d("tooljob_a", ToolJobDto("tooljob_a", status = "queued"))))
        rule.onNodeWithText("Waiting for the GPU").assertExists()
        rule.onNodeWithTag("model3dMake").assertIsNotEnabled()
        rule.onNodeWithTag("model3dCamera").assertDoesNotExist()
    }

    @Test fun withoutTheModelPackInstallIsOffered() {
        var installs = 0
        show(picked.copy(caps = caps.copy(available = false, installed = false, install = caps.install!!.copy(downloadGb = 8.9))), actions = ImageTo3dActions(install = { installs++ }))
        rule.onNodeWithTag("model3dMake").assertIsNotEnabled()
        rule.onNodeWithText("TRELLIS.2 image-to-3D · 8.9 GB").assertExists()
        rule.onNodeWithTag("model3dInstallButton").performScrollTo().performClick()
        assertEquals(1, installs)
    }

    @Test fun aStoppedComfyUiIsStartedFromHere() {
        var started: String? = null
        show(
            picked.copy(caps = caps.copy(available = false, comfyuiUp = false, reason = "ComfyUI is not running. Start it from Plugins, then try again.")),
            actions = ImageTo3dActions(common = CommonActions(startPlugin = { started = it })),
        )
        rule.onNodeWithTag("startPlugin").performClick()
        assertEquals("comfyui", started)
    }

    @Test fun aFailedRunSaysWhy() {
        show(picked.copy(failed = "ComfyUI ran out of memory."))
        rule.onNodeWithText("ComfyUI ran out of memory.").assertExists()
        rule.onNodeWithTag("model3dMake").assertIsEnabled()
    }

    @Test fun aModelOpensAndDeletesOnlyAfterAsking() {
        var opened: Model3dDto? = null
        var deleted: Model3dDto? = null
        val m = models.first()
        show(ready, actions = ImageTo3dActions(open = { opened = it }, delete = { deleted = it }))
        rule.onNode(androidx.compose.ui.test.hasScrollToNodeAction()).performScrollToNode(hasTestTag("model-${m.stem}"))
        rule.onNodeWithTag("modelDelete-${m.stem}").performClick()
        assertEquals(null, deleted)
        rule.onNodeWithText("Delete this 3D model and its files?").assertExists()
        rule.onNodeWithText("Cancel").performClick()
        rule.onNodeWithTag("model-${m.stem}").performClick()
        assertEquals(m.stem, opened?.stem)
    }

    @Test fun theViewerTurnsSavesAndClears() {
        val asked = mutableListOf<StageState>()
        var saved = 0
        rule.setContent {
            WithWebStrings {
                ModelViewerContent(Open3d(models.first(), file = File("model.glb")), "Roadster", ViewerActions(save = { saved++ })) { _, s, onReady, _, onTap ->
                    asked += s
                    androidx.compose.runtime.LaunchedEffect(Unit) { onReady() }
                    Box(Modifier.size(200.dp).testTag("stage").clickable { onTap(false) })
                }
            }
        }
        rule.onNodeWithTag("modelBack").performClick()
        rule.waitForIdle()
        assertEquals(180f, asked.last().face)
        rule.onNodeWithTag("modelTurntable").performClick()
        rule.waitForIdle()
        assertTrue(asked.last().turntable)
        rule.onNodeWithTag("modelSave").performClick()
        assertEquals(1, saved)
        rule.onNodeWithTag("stage").performClick()
        rule.waitForIdle()
        rule.onNodeWithTag("modelSave").assertDoesNotExist()
        rule.onNodeWithTag("modelTurntable").assertDoesNotExist()
    }

    @Test fun theRoomTakesTheViewersPlaceAndGivesItBack() {
        var clay: Boolean? = null
        var leave = {}
        rule.setContent {
            WithWebStrings {
                ModelViewerContent(
                    Open3d(models.first(), file = File("model.glb")), "Roadster", ViewerActions(), roomOffered = true,
                    room = { ask, back -> clay = ask.clay; leave = back; Box(Modifier.size(200.dp).testTag("theRoom")) },
                ) { _, _, onReady, _, _ -> androidx.compose.runtime.LaunchedEffect(Unit) { onReady() }; Box(Modifier.size(200.dp).testTag("stage")) }
            }
        }
        rule.onNodeWithTag("modelClay").performClick()
        rule.onNodeWithTag("modelRoom").performClick()
        rule.waitForIdle()
        assertEquals("clay stays clay", true, clay)
        rule.onNodeWithTag("stage").assertDoesNotExist()
        rule.runOnIdle { leave() }
        rule.waitForIdle()
        rule.onNodeWithTag("theRoom").assertDoesNotExist()
        rule.onNodeWithTag("modelRoom").assertExists()
    }

    private val figure = decode<Envelope<Model3dListDto>>("studio/image3d_model_moves.json").data!!.models.single()

    private fun viewer(open: () -> Open3d, asked: MutableList<StageState> = mutableListOf(), actions: ViewerActions = ViewerActions(), room: (RoomAsk) -> Unit = {}) =
        rule.setContent {
            WithWebStrings {
                ModelViewerContent(open(), "Firefighter", actions, roomOffered = true, room = { ask, _ -> room(ask) }) { _, s, onReady, _, _ ->
                    asked += s
                    androidx.compose.runtime.LaunchedEffect(Unit) { onReady() }
                }
            }
        }

    @Test fun aFigureWithMovesStartsMovingAndDoesWhatIsPicked() {
        val asked = mutableListOf<StageState>()
        var ask: RoomAsk? = null
        viewer({ Open3d(figure, file = File("m.glb"), key = "glb_moves", play = "Idle") }, asked) { ask = it }
        rule.waitForIdle()
        assertEquals("Idle", asked.last().move)
        rule.onNodeWithTag("modelMove-CoverLeft").performScrollTo().performClick()
        rule.waitForIdle()
        assertEquals("CoverLeft", asked.last().move)
        rule.onNodeWithTag("modelAddMoves").assertDoesNotExist()
        rule.onNodeWithTag("modelRoom").performClick()
        rule.waitForIdle()
        assertEquals("the room goes on with the same move", "CoverLeft", ask!!.move)
        assertTrue(ask!!.moves.containsAll(com.guaardvark.mobile.ui.model3d.DoorwayTake.NEEDS))
        rule.runOnIdle { ask!!.pick(null) }
        rule.waitForIdle()
        assertEquals(null, ask!!.move)
    }

    @Test fun movesAreOfferedAndTheirProgressIsShown() {
        var pressed = 0
        val open = androidx.compose.runtime.mutableStateOf(Open3d(figure, file = File("m.glb"), offer = MovesOffer(1.05, null)))
        viewer({ open.value }, actions = ViewerActions(addMoves = { pressed++ }))
        rule.onNodeWithText("Install and add moves (1.05 GB)").performClick()
        assertEquals(1, pressed)
        open.value = open.value.copy(offer = MovesOffer(1.05, MovesRun(figure.stem, installed = 0.4f)))
        rule.onNodeWithText("Installing the skeleton model. The moves are added when it is done.").assertExists()
        rule.onNodeWithTag("modelAddMoves").assertDoesNotExist()
        open.value = open.value.copy(offer = MovesOffer(null, MovesRun(figure.stem, error = "This model is not a standing figure.")))
        rule.onNodeWithText("This model is not a standing figure.").assertExists()
        rule.onNodeWithText("Add moves").performClick()
        assertEquals(2, pressed)
    }

    @Test fun movesAreOnlyOfferedWhereTheyCanBePlayed() {
        val can = ready.copy(caps = decode<Envelope<ImageTo3dCapsDto>>("studio/image3d_capabilities_moves.json").data!!)
        assertEquals(MovesOffer(null, null), can.offer(Open3d(models.first(), key = "glb")))
        assertEquals("a small phone too", MovesOffer(null, null), can.offer(Open3d(models.first(), key = "glb_vertexcolor")))
        assertEquals("it has them", null, can.offer(Open3d(figure, key = "glb_moves")))
        assertEquals("an older machine cannot", null, ready.offer(Open3d(models.first(), key = "glb")))
        val missing = can.copy(caps = can.caps!!.copy(moves = ImageTo3dCapsDto.MovesDto(false, can.caps!!.moves!!.install!!.copy(downloadGb = 1.05))))
        assertEquals(1.05, missing.offer(Open3d(models.first(), key = "glb"))!!.installGb!!, 0.0)
    }

    @Test fun aPhoneThatCannotDoItIsNotOfferedTheRoom() {
        rule.setContent {
            WithWebStrings {
                ModelViewerContent(Open3d(models.first(), file = File("model.glb")), "Roadster", ViewerActions(), roomOffered = false) { _, _, onReady, _, _ ->
                    androidx.compose.runtime.LaunchedEffect(Unit) { onReady() }
                }
            }
        }
        rule.onNodeWithTag("modelClay").assertExists()
        rule.onNodeWithTag("modelRoom").assertDoesNotExist()
    }

    @Test fun aModelThatDidNotComeDownCanBeAskedForAgain() {
        var retries = 0
        rule.setContent {
            WithWebStrings {
                ModelViewerContent(Open3d(models.first(), error = GxError.Server(500, "The file could not be read.")), "Roadster", ViewerActions(retry = { retries++ })) { _, _, _, _, _ -> }
            }
        }
        rule.onNodeWithText("The file could not be read.").assertExists()
        rule.onNodeWithText("Retry").performClick()
        assertEquals(1, retries)
    }
}
