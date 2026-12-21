package com.guaardvark.mobile.ui.status

import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.decode
import com.guaardvark.mobile.net.KillResultDto
import com.guaardvark.mobile.net.MetricsDto
import com.guaardvark.mobile.net.SystemStatusEnvelope
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class StatusScreenTest {
    @get:Rule val rule = createComposeRule()

    @Test fun telemetryAndHealth() {
        val m = decode<MetricsDto>("metrics.json")
        rule.setContent {
            WithWebStrings {
                StatusContent(StatusUiState(metrics = m, gpuHistory = listOf(MetricPoint(3.0, 37.0), MetricPoint(5.0, 38.0)),
                    health = listOf(ServiceHealth("backend", "ok"), ServiceHealth("celery", "unhealthy", "no workers"))), StatusActions())
            }
        }
        rule.onNodeWithText("GPU TELEMETRY").assertExists()
        rule.onNodeWithText("8.9 / 24.0 GB").assertExists()
        rule.onNodeWithText("GPU HISTORY (30s)").assertExists()
        rule.onNodeWithText("○ celery: unhealthy · no workers").assertExists()
    }

    @Test fun noGpuTool() {
        rule.setContent { WithWebStrings { StatusContent(StatusUiState(metrics = decode("metrics_no_gpu.json")), StatusActions()) } }
        rule.onNodeWithTag("noGpuTool").assertExists()
        rule.onNodeWithText("NO GPU METRICS TOOL DETECTED").assertExists()
    }

    @Test fun killAllNeedsTheConfirmation() {
        var killed = 0
        val status = decode<SystemStatusEnvelope>("system_status.json").systemStatus
        val result = decode<KillResultDto>("kill_result.json")
        rule.setContent {
            WithWebStrings {
                StatusContent(StatusUiState(killOpen = true, systemStatus = status, killResult = result), StatusActions(killAll = { killed++ }))
            }
        }
        rule.onNodeWithText("Chat replies in progress: 2", substring = true).assertExists()
        rule.onNodeWithTag("killResult").assertExists()
        rule.onNodeWithText("Successfully killed 1 processes").assertExists()
        rule.onNodeWithText("The running agent task was stopped.", substring = true).assertExists()
        rule.onNodeWithTag("killAll").performScrollTo().performClick()
        assertEquals("not before the confirmation", 0, killed)
        rule.onNodeWithText("Kill all LLM processes").assertExists()
        rule.onNodeWithText("Not touched: documents, chats, media and settings.").assertExists()
        rule.onNodeWithTag("killConfirm").performClick()
        assertTrue(killed == 1)
    }

    @Test fun killResultCountsChatsAndModels() {
        val status = decode<SystemStatusEnvelope>("system_status.json").systemStatus
        val result = decode<KillResultDto>("kill_result_model_work.json")
        rule.setContent { WithWebStrings { StatusContent(StatusUiState(killOpen = true, systemStatus = status, killResult = result), StatusActions()) } }
        rule.onNodeWithText("Chat replies stopped: 2. Models unloaded: 1. (gemma4:12b)").assertExists()
    }
}
