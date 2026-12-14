package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import retrofit2.Response
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * The Plugins page's routes (frontend/src/api/pluginsService.js, backend/api/plugins_api.py).
 * None is in auth_guard's lists. Start and stop answer once the service has settled (a minute
 * for ComfyUI), so the client reads them without a call timeout; they go out once.
 */
interface PluginsApi {
    /** plugins_api.py:list_plugins: {success, data: {plugins, count}} */
    @GET("api/plugins")
    suspend fun list(): Response<Envelope<PluginsDto>>

    /** plugins_api.py:start_plugin. 200 with data.gated for a cooldown or GPU exclusivity, 400 PLUGIN_START_ERROR. */
    @POST("api/plugins/{id}/start")
    suspend fun start(@Path("id") id: String): Response<Envelope<PluginActionDto>>

    /** plugins_api.py:stop_plugin. 409 PLUGIN_STOP_BLOCKED while something on the machine needs it. */
    @POST("api/plugins/{id}/stop")
    suspend fun stop(@Path("id") id: String): Response<Envelope<PluginActionDto>>

    /** plugins_api.py:enable_plugin */
    @POST("api/plugins/{id}/enable")
    suspend fun enable(@Path("id") id: String): Response<Envelope<PluginActionDto>>

    /** plugins_api.py:disable_plugin: stops it first; 409 PLUGIN_DISABLE_BLOCKED. */
    @POST("api/plugins/{id}/disable")
    suspend fun disable(@Path("id") id: String): Response<Envelope<PluginActionDto>>
}

/** Also the payload of the plugins:status event (services/plugin_status_emitter.py:build_plugins_snapshot). */
@Serializable
data class PluginsDto(val plugins: List<PluginDto> = emptyList(), val count: Int = 0)

/** backend/plugins/plugin_registry.py:list_plugins plus plugin_manager.py:list_plugins. */
@Serializable
data class PluginDto(
    val id: String,
    val name: String? = null,
    val version: String? = null,
    val description: String? = null,
    val type: String? = null,
    val category: String? = null,
    val enabled: Boolean = false,
    val port: Int? = null,
    @SerialName("vram_estimate_mb") val vramEstimateMb: Double = 0.0,
    val status: String = "unknown",
    val running: Boolean = false,
    @SerialName("status_message") val statusMessage: String? = null,
    @SerialName("cooldown_remaining") val cooldownRemaining: Double = 0.0,
    @SerialName("gpu_exclusive") val gpuExclusive: Boolean = false,
) {
    val label: String get() = name ?: id
}

/** The manager's result dict: success, message, or gated with error and cooldown_remaining. */
@Serializable
data class PluginActionDto(
    val success: Boolean = false,
    val gated: Boolean = false,
    val error: String? = null,
    val message: String? = null,
    @SerialName("cooldown_remaining") val cooldownRemaining: Double? = null,
)

/** What the VRAM budget bar draws (PluginsPage.jsx:VramBudgetBar), from the GPU query alone. */
data class VramBudget(val totalMb: Double?, val usedMb: Double, val freeMb: Double?, val usedPercent: Double, val active: List<PluginDto>) {
    val known: Boolean get() = totalMb != null
    val nearCapacity: Boolean get() = usedPercent > 90

    companion object {
        fun of(vram: VramDto?, plugins: List<PluginDto>): VramBudget {
            val total = vram?.totalMb?.takeIf { it > 0 }
            val used = vram?.usedMb ?: 0.0
            return VramBudget(
                totalMb = total,
                usedMb = used,
                freeMb = total?.let { vram.freeMb ?: (it - used) },
                usedPercent = if (total != null) used / total * 100 else 0.0,
                active = plugins.filter { it.status == "running" && it.vramEstimateMb > 0 },
            )
        }
    }
}

/** A running GPU-heavy plugin the requested one contends with (PluginsPage.jsx:findGpuConflict). */
fun gpuConflict(plugins: List<PluginDto>, id: String): PluginDto? {
    val requested = plugins.firstOrNull { it.id == id } ?: return null
    if (!requested.gpuExclusive) return null
    return plugins.firstOrNull { it.id != id && it.gpuExclusive && it.status == "running" }
}
