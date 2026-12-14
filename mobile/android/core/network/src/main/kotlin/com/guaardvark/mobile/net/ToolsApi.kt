package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

/**
 * The Agent Tools page (pages/ToolsPage.jsx, api/toolsService.js) against backend/api/tools_api.py.
 * Reading the registry is open; /api/tools/execute runs code (auth_guard RUNS_CODE_PATHS), so a
 * machine refuses it without the key or off the machine itself, and says which.
 */
interface ToolsApi {
    @GET("api/tools")
    suspend fun list(): Response<ToolListDto>

    /** {category: [tool names]} */
    @GET("api/tools/categories")
    suspend fun categories(): Response<ToolCategoriesDto>

    /** format is "xml" or "json"; schemas is one text either way. */
    @GET("api/tools/schemas")
    suspend fun schemas(@Query("format") format: String): Response<ToolSchemasDto>

    /** Runs the tool for real, with no approval step: {tool_name, parameters}. */
    @POST("api/tools/execute")
    suspend fun execute(@Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class ToolListDto(val success: Boolean = true, val tools: List<ToolDto> = emptyList(), val error: String? = null)

@Serializable
data class ToolCategoriesDto(val success: Boolean = true, val categories: Map<String, List<String>> = emptyMap())

@Serializable
data class ToolSchemasDto(val success: Boolean = true, val schemas: String = "", val format: String? = null)

@Serializable
data class ToolDto(
    val name: String,
    val description: String = "",
    val parameters: Map<String, ToolParamDto> = emptyMap(),
    @SerialName("requires_approval") val requiresApproval: Boolean = false,
)

@Serializable
data class ToolParamDto(
    val type: String = "string",
    val description: String = "",
    val required: Boolean = false,
    val default: JsonElement? = null,
)

object ToolForm {
    private val INT = setOf("int", "integer")
    private val BOOL = setOf("bool", "boolean")
    private val STRUCT = setOf("list", "dict", "array", "object")

    fun isBool(p: ToolParamDto) = p.type in BOOL

    /** handleTestTool's starting values: the default, else 1 for a required int, false for a bool, else blank. */
    fun initial(t: ToolDto): Map<String, String> = t.parameters.mapValues { (_, p) ->
        val d = p.default
        when {
            d != null && d !is JsonNull -> (d as? JsonPrimitive)?.contentOrNull ?: d.toString()
            p.type in INT -> if (p.required) "1" else ""
            p.type in BOOL -> "false"
            else -> ""
        }
    }

    /** missingRequiredParams: a required field still blank. A false switch counts as a value. */
    fun missing(t: ToolDto, values: Map<String, String>): List<String> =
        t.parameters.filter { (n, p) -> p.required && !isBool(p) && values[n].isNullOrEmpty() }.keys.toList()

    /**
     * handleExecuteTest's conversion: ints as numbers, bools as true or false, a list or dict as its
     * JSON when it reads as JSON, anything else as typed; blank fields are left out.
     */
    fun body(t: ToolDto, values: Map<String, String>): JsonObject = JsonObject(buildMap {
        for ((n, p) in t.parameters) {
            val v = values[n].orEmpty()
            when {
                p.type in BOOL -> put(n, JsonPrimitive(v == "true"))
                v.isEmpty() -> Unit
                p.type in INT -> put(n, v.toLongOrNull()?.let { JsonPrimitive(it) } ?: JsonPrimitive(v))
                p.type in STRUCT -> put(n, runCatching { GxJson.parseToJsonElement(v) }.getOrNull()?.takeIf { it is JsonArray || it is JsonObject } ?: JsonPrimitive(v))
                else -> put(n, JsonPrimitive(v))
            }
        }
    })

    /** response.result.success */
    fun succeeded(r: JsonObject): Boolean = ((r["result"] as? JsonObject)?.get("success") as? JsonPrimitive)?.booleanOrNull == true

    fun error(r: JsonObject): String? = ((r["result"] as? JsonObject)?.get("error") as? JsonPrimitive)?.contentOrNull

    /** getToolCategory */
    fun category(name: String, categories: Map<String, List<String>>): String =
        categories.entries.firstOrNull { name in it.value }?.key ?: "other"
}
