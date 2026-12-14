package com.guaardvark.mobile.ui.plugins

import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.hasTestTag
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.PluginsDto
import com.guaardvark.mobile.net.VramDto
import com.guaardvark.mobile.net.VramBudget
import com.guaardvark.mobile.net.gpuConflict
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class PluginsScreenTest {
    @get:Rule val rule = createComposeRule()

    /**
     * The data of GET /api/plugins (backend/api/plugins_api.py:list_plugins): each entry is
     * backend/plugins/plugin_registry.py:list_plugins plus plugin_manager.py:list_plugins's
     * status, running, cooldown_remaining and gpu_exclusive.
     */
    private val plugins = GxJson.decodeFromString(PluginsDto.serializer(), """
        {"plugins":[
         {"id":"comfyui","name":"ComfyUI","version":"0.3.0","description":"Image and video generation","type":"service","category":"generation","enabled":true,"port":8188,"vram_estimate_mb":8192,"plugin_dir":"plugins/comfyui","status":"running","running":true,"cooldown_remaining":0.0,"gpu_exclusive":true},
         {"id":"ollama","name":"Ollama","version":"1.0","description":"Local language models","type":"service","category":"llm","enabled":true,"port":11434,"vram_estimate_mb":6144,"plugin_dir":"plugins/ollama","status":"stopped","running":false,"cooldown_remaining":0.0,"gpu_exclusive":true},
         {"id":"audio_foundry","name":"Audio Foundry","version":"1.0","description":null,"type":"service","category":"audio","enabled":false,"port":8205,"vram_estimate_mb":0,"plugin_dir":"plugins/audio_foundry","status":"disabled","running":false,"cooldown_remaining":4.2,"gpu_exclusive":false}
        ],"count":3}
    """.trimIndent()).plugins

    /** backend/api/gpu_orchestrator_api.py:gpu_status "vram". */
    private val vram = VramDto(totalMb = 16384.0, usedMb = 15000.0, freeMb = 1384.0, gpuName = "RTX 4080", utilizationPercent = 92.0, queried = true)

    @Test fun budgetCardsAndSwitch() {
        var toggled: String? = null
        rule.setContent { WithWebStrings { PluginsContent(PluginsUiState(plugins = plugins, vram = vram, loading = false), PluginsActions(toggle = { toggled = it.id })) } }
        rule.onNodeWithText("GPU VRAM — RTX 4080").assertExists()
        rule.onNodeWithText("14.6 / 16.0 GB").assertExists()
        rule.onNodeWithText("ComfyUI (~8.0GB est.)").assertExists()
        rule.onNodeWithText("VRAM usage is near capacity. Stop unused services from this page to free memory.").assertExists()
        rule.onNodeWithTag("toggle-comfyui").performClick()
        assertEquals("comfyui", toggled)
        rule.onNodeWithTag("plugins").performScrollToNode(hasTestTag("toggle-audio_foundry"))
        rule.onNodeWithText("Off (cooling 5s)").assertExists()
        rule.onNodeWithTag("toggle-audio_foundry").assertIsNotEnabled()
    }

    @Test fun unknownVramSaysSo() {
        rule.setContent { WithWebStrings { PluginsContent(PluginsUiState(plugins = plugins, vram = null, loading = false), PluginsActions()) } }
        rule.onNodeWithText("total unknown — no answer from the GPU query").assertExists()
        rule.onNodeWithText("free VRAM unknown").assertExists()
    }

    @Test fun conflictIsTheRunningGpuHeavyPlugin() {
        assertEquals("comfyui", gpuConflict(plugins, "ollama")?.id)
        assertNull(gpuConflict(plugins, "audio_foundry"))
        val b = VramBudget.of(vram, plugins)
        assertEquals(listOf("comfyui"), b.active.map { it.id })
        assertEquals(true, b.nearCapacity)
    }
}
