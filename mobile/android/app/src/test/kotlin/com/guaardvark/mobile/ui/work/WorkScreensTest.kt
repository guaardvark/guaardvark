package com.guaardvark.mobile.ui.work

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.Envelope
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.SwarmsDto
import com.guaardvark.mobile.net.TrainingJobDto
import kotlinx.serialization.builtins.ListSerializer
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class WorkScreensTest {
    @get:Rule val rule = createComposeRule()

    /** backend/api/swarm_api.py:all_status wrapping plugins/swarm/service/orchestrator.py:get_status. */
    private val swarms = GxJson.decodeFromString(Envelope.serializer(SwarmsDto.serializer()), """
        {"success":true,"timestamp":"2026-10-30T10:00:00","status_code":200,"message":"Status retrieved","data":{"swarms":[
          {"swarm_id":"sw-1a2b","status":"running","flight_mode":false,"tasks":[
            {"id":"t1","title":"Add tests","description":"","file_scope":[],"dependencies":[],"preferred_backend":null,"tags":[],"status":"done","branch_name":"swarm/t1","worktree_path":null,"backend_name":"claude","started_at":1.0,"completed_at":2.0,"elapsed":"1m","token_count":0,"estimated_cost_usd":0,"error":null},
            {"id":"t2","title":"Refactor","description":"","file_scope":[],"dependencies":[],"preferred_backend":null,"tags":[],"status":"needs_review","branch_name":"swarm/t2","worktree_path":null,"backend_name":"claude","started_at":1.0,"completed_at":null,"elapsed":"3m","token_count":0,"estimated_cost_usd":0,"error":null}],
           "tasks_by_status":{"done":1,"needs_review":1},"running_count":1,"total_cost_usd":0,"total_tokens":0,"elapsed_seconds":200,"disk_usage_mb":3}],"count":1}}
    """.trimIndent()).data!!.swarms

    @Test fun swarmProgressAndCancel() {
        var cancelled: String? = null
        rule.setContent { WithWebStrings { SwarmContent(WorkUiState(swarms = swarms, loaded = true), WorkActions(cancelSwarm = { cancelled = it })) } }
        rule.onNodeWithText("1/2 tasks · 1 active").assertExists()
        rule.onNodeWithText("Refactor · Needs Review · 3m").assertExists()
        rule.onNodeWithTag("cancelSwarm").performClick()
        assertEquals("sw-1a2b", cancelled)
    }

    @Test fun trainingProgressAndCancel() {
        // backend/api/training/routes.py:list_jobs (TrainingJob.to_dict), one running job.
        val jobs = GxJson.decodeFromString(Envelope.serializer(ListSerializer(TrainingJobDto.serializer())), """
            {"success":true,"timestamp":"2026-10-30T10:00:00","status_code":200,"message":"ok","data":[
             {"id":4,"job_id":"u-4","name":"Support bot","base_model":"qwen3:4b","output_model_name":null,"dataset_id":2,"config":{},"device_profile_id":null,
              "pipeline_stage":"training","status":"running","progress":42,"current_step":420,"total_steps":1000,"error_message":null,"metrics":{},"lora_path":null}]}
        """.trimIndent()).data!!
        var cancelled = -1
        rule.setContent { WithWebStrings { TrainingContent(WorkUiState(training = jobs, loaded = true), WorkActions(cancelTraining = { cancelled = it })) } }
        rule.onNodeWithText("42% - training").assertExists()
        rule.onNodeWithTag("cancelTraining").performClick()
        assertEquals(4, cancelled)
    }
}
