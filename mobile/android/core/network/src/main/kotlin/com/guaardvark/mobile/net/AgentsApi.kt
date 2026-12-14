package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * The Agents page (pages/AgentsPage.jsx, components/agents/AgentTile.jsx and AgentEditDialog.jsx,
 * api/agentsService.js, orchestratorService.createPlan) against backend/api/agents_api.py and
 * orchestrator_api.py. Every route is open in auth_guard.
 */
interface AgentsApi {
    @GET("api/agents")
    suspend fun list(): Response<AgentListDto>

    /** get_agent: the entry with tools_detail. */
    @GET("api/agents/{id}")
    suspend fun get(@Path("id") id: String): Response<AgentOneDto>

    /** update_agent: only the fields the agent lists as editable. */
    @PATCH("api/agents/{id}")
    suspend fun update(@Path("id") id: String, @Body body: JsonObject): Response<AgentOneDto>

    /** reset_agent with no fields: instructions, limit and model back to the default; on/off kept. */
    @POST("api/agents/{id}/reset")
    suspend fun reset(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<AgentOneDto>

    @POST("api/agents/{id}/toggle")
    suspend fun toggle(@Path("id") id: String, @Body body: JsonObject = JsonObject(emptyMap())): Response<AgentToggleDto>

    /** execute_agent: a real run of the agent with its tools, answered when it ends. */
    @POST("api/agents/execute")
    suspend fun execute(@Body body: JsonObject): Response<JsonObject>

    /** create_plan: what the orchestrator would do; nothing is run. */
    @POST("api/orchestrator/plan")
    suspend fun plan(@Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class AgentListDto(val success: Boolean = true, val agents: List<AgentDto> = emptyList(), val error: String? = null)

@Serializable
data class AgentOneDto(val success: Boolean = true, val agent: AgentDto? = null, val error: String? = null)

@Serializable
data class AgentToggleDto(val success: Boolean = true, val enabled: Boolean? = null, val agent: AgentDto? = null, val error: String? = null)

/** backend/services/agent_config.py's agent dict as agents_api.py serves it. */
@Serializable
data class AgentDto(
    val id: String,
    val name: String = "",
    val description: String = "",
    val summary: String? = null,
    val group: String? = null,
    @SerialName("agent_type") val agentType: String? = null,
    val enabled: Boolean = true,
    val model: String? = null,
    @SerialName("max_iterations") val maxIterations: Int? = null,
    @SerialName("system_prompt") val systemPrompt: String? = null,
    val tools: List<String> = emptyList(),
    @SerialName("tools_missing") val toolsMissing: List<String> = emptyList(),
    @SerialName("tools_detail") val toolsDetail: List<AgentToolDto>? = null,
    val editable: List<String> = emptyList(),
    val overridden: List<String> = emptyList(),
    @SerialName("unavailable_reason") val unavailableReason: String? = null,
    @SerialName("unavailable_detail") val unavailableDetail: String? = null,
) {
    val isOrchestrator: Boolean get() = agentType == "orchestrator"

    /** agentEdits: the fields changed from the built-in default, the on/off switch aside. */
    val edits: List<String> get() = overridden.filter { it != "enabled" }

    /** agentTone */
    val tone: String get() = when {
        !enabled -> "off"
        unavailableReason != null || toolsMissing.isNotEmpty() -> "warn"
        else -> "ok"
    }
}

@Serializable
data class AgentToolDto(
    val name: String,
    val description: String? = null,
    val installed: Boolean = true,
    @SerialName("requires_approval") val requiresApproval: Boolean = false,
)

object AgentGroups {
    /** AgentsPage.jsx agentGroups: each group's key and its agents' order. */
    val ORDER: List<Pair<String, List<String>>> = listOf(
        "create" to listOf("content_creator", "code_assistant", "data_analyst"),
        "web" to listOf("research_agent", "browser_automation"),
        "computer" to listOf("agent_vision_control", "desktop_automation", "media_control"),
        "routing" to listOf("general_assistant", "orchestrator_agent"),
    )

    /** groupAgents: the known groups in order, then "other"; empty groups left out. */
    fun group(agents: List<AgentDto>): List<Pair<String, List<AgentDto>>> {
        val known = ORDER.map { it.first }.toSet()
        val out = ORDER.map { (key, order) ->
            key to agents.filter { it.group == key }.sortedBy { a -> order.indexOf(a.id).let { if (it < 0) 99 else it } }
        }.toMutableList()
        val other = agents.filter { it.group !in known }
        if (other.isNotEmpty()) out += "other" to other
        return out.filter { it.second.isNotEmpty() }
    }

    /** AgentEditDialog's limit on max_iterations. */
    const val MAX_ITERATIONS = 50
}

/** What a test run came back with, as the Test dialog judges it. */
object AgentTest {
    private fun JsonObject.bool(k: String) = (this[k] as? JsonPrimitive)?.booleanOrNull
    private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull

    /** testOk: success, and for an agent also the result's own success. */
    fun ok(r: JsonObject, orchestrator: Boolean): Boolean =
        r.bool("success") == true && (orchestrator || (r["result"] as? JsonObject)?.bool("success") == true)

    fun iterations(r: JsonObject): Int = ((r["result"] as? JsonObject)?.get("iterations") as? JsonPrimitive)?.intOrNull ?: 0

    fun error(r: JsonObject): String? = r.str("error") ?: (r["result"] as? JsonObject)?.str("error")
}
