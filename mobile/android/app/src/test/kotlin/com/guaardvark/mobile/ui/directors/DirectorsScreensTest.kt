package com.guaardvark.mobile.ui.directors

import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.MusicVideoDto
import com.guaardvark.mobile.net.ProductionDto
import com.guaardvark.mobile.net.SubjectsDto
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class DirectorsScreensTest {
    @get:Rule val rule = createComposeRule()

    /** backend/api/production_api.py:get_production with _shot_to_dict shots, at the storyboard gate. */
    private val atStoryboard = GxJson.decodeFromString(ProductionDto.serializer(), """
        {"id":7,"name":"Rain on Neon","status":"awaiting_approval","current_stage":"awaiting_approval","project_id":null,
         "created_at":"2026-10-30T09:00:00","updated_at":"2026-10-30T09:20:00","script_text":"INT. ALLEY - NIGHT","settings_json":{},
         "error_blob":null,"final_video":null,"shots":[
          {"id":31,"scene_number":1,"shot_number":1,"description":"Wide alley","approved":true,"approved_by":"curator","curator_advice":{"verdict":"approve","reason":"matches"},"voice_record":null,"storyboard_image_path":null,"storyboard_image_url":null,"video_clip_path":null,"regen_count":0},
          {"id":32,"scene_number":1,"shot_number":2,"description":"Close on face","approved":false,"approved_by":null,"curator_advice":{"verdict":"flag","reason":"two faces"},"voice_record":null,"storyboard_image_path":null,"storyboard_image_url":null,"video_clip_path":null,"regen_count":0}
         ]}
    """.trimIndent())

    @Test fun storyboardGateAsksAboutFlaggedShotsBeforeRendering() {
        val approved = mutableListOf<Boolean>()
        val state = FilmCrewUiState(selected = 7, detail = atStoryboard)
        rule.setContent { WithWebStrings { FilmCrewContent(state, FilmCrewActions(approve = { approved += it }), DirectorNav()) } }
        rule.onNodeWithText("Curator: flagged — two faces").assertExists()
        rule.onNodeWithTag("approveStoryboard").performClick()
        // The view model turns a first press with flagged shots into the dialog; here it reports the press.
        assertEquals(listOf(false), approved)
    }

    @Test fun flaggedDialogSendsConfirmOnlyFromRenderAnyway() {
        val approved = mutableListOf<Boolean>()
        rule.setContent {
            WithWebStrings {
                FilmCrewContent(FilmCrewUiState(selected = 7, detail = atStoryboard, confirmFlagged = listOf("1/2")), FilmCrewActions(approve = { approved += it }), DirectorNav())
            }
        }
        rule.onNodeWithText("Render anyway?").assertExists()
        rule.onNodeWithText("1 shot was flagged by the curator:").assertExists()
        rule.onNodeWithTag("renderAnyway").performClick()
        assertEquals(listOf(true), approved)
    }

    @Test fun castingWaitsForEverySubject() {
        // production_api.py:get_production_subjects
        val subjects = GxJson.decodeFromString(SubjectsDto.serializer(), """
            {"subjects":[
             {"id":1,"name":"Sage","kind":"character","description":"","script_description":"","ref_image_paths":[],"lora_path":null,"training_status":"failed","cast_required":true},
             {"id":2,"name":"Microphone","kind":"prop","description":"","script_description":"","ref_image_paths":[],"lora_path":null,"training_status":null,"cast_required":false}
            ]}
        """.trimIndent()).subjects
        val casting = atStoryboard.copy(currentStage = "casting", status = "casting", shots = emptyList())
        rule.setContent { WithWebStrings { FilmCrewContent(FilmCrewUiState(selected = 7, detail = casting, subjects = subjects), FilmCrewActions(), DirectorNav()) } }
        rule.onNodeWithText("Pick a cast action for: Sage.").assertExists()
        rule.onNodeWithTag("confirmCasting").assertIsNotEnabled()
    }

    @Test fun musicVideoCostGateApproves() {
        // backend/api/music_video_api.py:_mv_dict at the approval gate.
        val mv = GxJson.decodeFromString(MusicVideoDto.serializer(), """
            {"id":3,"name":"Night Drive","status":"awaiting_approval","current_stage":"awaiting_approval","project_id":null,"project_name":null,
             "song_document_id":12,"style_prompt":"neon","cut_count":24,"clip_count":24,"clips_done":0,"clips_needing_review":0,
             "output_document_id":null,"error_blob":null,"created_at":"2026-10-30T08:00:00","cut_plan":[],"clips":[],
             "cuts_to_render":24,"estimate":{"clips_to_generate":24,"seconds_per_clip":90,"estimated_seconds":2160,"estimated_human":"~36m"},
             "progress":{"overall_pct":20,"stages":[]}}
        """.trimIndent())
        var approved = 0
        rule.setContent { WithWebStrings { MusicVideoContent(MusicVideoUiState(selected = 3, detail = mv), MusicVideoActions(approve = { approved++ }), DirectorNav()) } }
        rule.onNodeWithText("Estimated full video time after storyboards: ~36m.").assertExists()
        rule.onNodeWithTag("approveMv").performClick()
        assertEquals(1, approved)
    }
}
