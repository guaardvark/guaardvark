package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The MCP Servers page (components/settings/MCPServersSection.jsx, api/mcpService.js) against
 * backend/api/automation_api.py. Every route is a tool endpoint; saving, removing, connecting and
 * reloading run code (auth_guard), so a machine refuses them without the key or off the machine.
 */
interface McpApi {
    @GET("api/automation/mcp/status")
    suspend fun status(): Response<McpStatusDto>

    @GET("api/automation/mcp/servers")
    suspend fun servers(): Response<McpServerListDto>

    /** One server with its tools, last error, stderr and its editable definition (secrets as "***"). */
    @GET("api/automation/mcp/servers/{name}")
    suspend fun server(@Path("name") name: String): Response<McpServerOneDto>

    /** upsert: the definition in the dialog's camelCase keys. */
    @PUT("api/automation/mcp/servers/{name}")
    suspend fun save(@Path("name") name: String, @Body definition: JsonObject): Response<JsonObject>

    @DELETE("api/automation/mcp/servers/{name}")
    suspend fun delete(@Path("name") name: String): Response<JsonObject>

    @POST("api/automation/mcp/connect")
    suspend fun connect(@Body body: JsonObject): Response<JsonObject>

    @POST("api/automation/mcp/disconnect")
    suspend fun disconnect(@Body body: JsonObject): Response<JsonObject>

    @POST("api/automation/mcp/reload-config")
    suspend fun reload(@Body body: JsonObject = JsonObject(emptyMap())): Response<JsonObject>

    @GET("api/automation/mcp/audit-log")
    suspend fun audit(@Query("limit") limit: Int = 25): Response<McpAuditDto>
}

@Serializable
data class McpStatusDto(
    @SerialName("mcp_enabled") val mcpEnabled: Boolean = true,
    @SerialName("sdk_available") val sdkAvailable: Boolean = true,
    @SerialName("servers_configured") val serversConfigured: Int = 0,
    @SerialName("servers_connected") val serversConnected: Int = 0,
    @SerialName("total_tools_available") val totalTools: Int = 0,
    @SerialName("total_calls") val totalCalls: Int = 0,
)

@Serializable
data class McpServerListDto(
    val servers: List<McpServerDto> = emptyList(),
    @SerialName("config_errors") val configErrors: List<String> = emptyList(),
)

@Serializable
data class McpServerDto(
    val name: String,
    val command: String? = null,
    val status: String = "disconnected",
    val connected: Boolean = false,
    val disabled: Boolean = false,
    @SerialName("auto_connect") val autoConnect: Boolean = false,
    @SerialName("tool_count") val toolCount: Int = 0,
    @SerialName("last_error") val lastError: String? = null,
)

@Serializable
data class McpServerOneDto(val server: McpServerDetailDto? = null)

@Serializable
data class McpServerDetailDto(
    val name: String = "",
    val connected: Boolean = false,
    @SerialName("last_error") val lastError: String? = null,
    @SerialName("stderr_tail") val stderrTail: String? = null,
    val tools: List<McpToolDto> = emptyList(),
    val definition: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class McpToolDto(
    val name: String,
    val description: String? = null,
    val policy: String? = null,
    val policyReason: String? = null,
)

@Serializable
data class McpAuditDto(val entries: List<McpAuditEntryDto> = emptyList())

@Serializable
data class McpAuditEntryDto(
    val ts: String? = null,
    val server: String? = null,
    val tool: String? = null,
    val caller: String? = null,
    val success: Boolean = false,
    val decision: String? = null,
    val error: String? = null,
    val args: JsonElement? = null,
)

/** ServerDialog's form, every field as the text the dialog shows. */
data class McpForm(
    val name: String = "",
    val command: String = "",
    val args: String = "",
    val env: String = "",
    val fixedArgs: String = "",
    val autoConnect: Boolean = false,
    val description: String = "",
    val keywords: String = "",
    val allowTools: String = "",
    val denyTools: String = "",
    val confirmTools: String = "",
    val autoApproveTools: String = "",
    val timeout: String = "",
) {
    /** handleSave's definition. Secrets shown as KEY=*** go back as "***", which keeps the stored value. */
    fun definition(): JsonObject = buildJsonObject {
        put("command", command)
        put("args", JsonArray(args.split('\n').map { it.trim() }.filter { it.isNotEmpty() }.map(::JsonPrimitive)))
        put("env", pairs(env))
        put("fixedArgs", pairs(fixedArgs))
        put("autoConnect", autoConnect)
        put("description", description)
        put("keywords", list(keywords))
        put("allowTools", list(allowTools))
        put("denyTools", list(denyTools))
        put("confirmTools", list(confirmTools))
        put("autoApproveTools", list(autoApproveTools))
        timeout.trim().toDoubleOrNull()?.let { t -> if (t == Math.floor(t)) put("timeout", t.toLong()) else put("timeout", t) }
    }

    companion object {
        private fun list(text: String) = JsonArray(text.split('\n', ',').map { it.trim() }.filter { it.isNotEmpty() }.map(::JsonPrimitive))

        private fun pairs(text: String) = JsonObject(
            text.split('\n').map { it.trim() }.filter { it.isNotEmpty() }.mapNotNull { line ->
                val i = line.indexOf('=')
                if (i > 0) line.substring(0, i).trim() to JsonPrimitive(line.substring(i + 1)) else null
            }.toMap(),
        )

        private fun JsonObject.text(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
        private fun JsonObject.strings(k: String) = (this[k] as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.orEmpty()
        private fun JsonObject.lines(k: String) = (this[k] as? JsonObject)?.entries?.joinToString("\n") { (key, v) -> "$key=" + ((v as? JsonPrimitive)?.contentOrNull ?: v.toString()) }.orEmpty()

        /** toForm */
        fun of(name: String, d: JsonObject) = McpForm(
            name = name,
            command = d.text("command"),
            args = d.strings("args").joinToString("\n"),
            env = d.lines("env"),
            fixedArgs = d.lines("fixedArgs"),
            autoConnect = (d["autoConnect"] as? JsonPrimitive)?.contentOrNull == "true",
            description = d.text("description"),
            keywords = d.strings("keywords").joinToString(", "),
            allowTools = d.strings("allowTools").joinToString(", "),
            denyTools = d.strings("denyTools").joinToString(", "),
            confirmTools = d.strings("confirmTools").joinToString(", "),
            autoApproveTools = d.strings("autoApproveTools").joinToString(", "),
            timeout = d.text("timeout"),
        )
    }
}
