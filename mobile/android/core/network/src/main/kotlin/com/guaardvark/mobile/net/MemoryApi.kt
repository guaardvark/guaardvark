package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.HTTP
import retrofit2.http.PATCH
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.QueryMap

/**
 * The Agent Memory page (components/settings/MemoryManagementSection.jsx and
 * modals/LessonSummaryModal.jsx) against backend/api/memory_api.py. Reads are open; every write is
 * mutation-protected (auth_guard), so a machine with a key refuses them without it.
 */
interface MemoryApi {
    /** list_memories: search, type, source, status ("all" for every status), sort ("rank" or newest), limit. */
    @GET("api/memory")
    suspend fun list(@QueryMap query: Map<String, String>): Response<MemoryListDto>

    /** save_memory: 201 with the new memory, or 200 with already_saved and the memory that holds the text. */
    @POST("api/memory")
    suspend fun add(@Body body: JsonObject): Response<MemorySavedDto>

    /** update_memory: content, status, and the other fields the page does not send. */
    @PATCH("api/memory/{id}")
    suspend fun update(@Path("id") id: String, @Body body: JsonObject): Response<MemorySavedDto>

    @DELETE("api/memory/{id}")
    suspend fun delete(@Path("id") id: String): Response<JsonObject>

    /** clear_memories: the body must say {"confirmation": "CLEAR_MEMORIES"}. */
    @HTTP(method = "DELETE", path = "api/memory/clear", hasBody = true)
    suspend fun clear(@Body body: JsonObject = buildJsonObject { put("confirmation", "CLEAR_MEMORIES") }): Response<JsonObject>
}

@Serializable
data class MemoryListDto(
    val success: Boolean = true,
    val memories: List<MemoryDto> = emptyList(),
    val total: Int? = null,
    val error: String? = null,
)

@Serializable
data class MemorySavedDto(
    val success: Boolean = true,
    @SerialName("already_saved") val alreadySaved: Boolean = false,
    val memory: MemoryDto? = null,
    val error: String? = null,
)

/** backend/models.py:AgentMemory.to_dict; ids are short hex strings. */
@Serializable
data class MemoryDto(
    val id: String,
    val content: String = "",
    val type: String? = null,
    val source: String? = null,
    val status: String? = null,
    val tags: List<String> = emptyList(),
    @SerialName("rank_score") val rankScore: Double? = null,
    @SerialName("rank_reason") val rankReason: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

/** A lesson's {title, steps, parameters} JSON, as LessonSummaryModal edits it. */
data class Lesson(val title: String, val steps: List<String>, val parameters: List<LessonParam>)

data class LessonParam(val name: String, val description: String = "", val example: String = "")

object Memories {
    /** The page's rows per request. */
    const val PAGE_SIZE = 100

    /** MemoryManagementSection's filter choices, in its order; "" is "all". */
    val TYPES = listOf("fact", "preference", "note", "lesson", "belief_update", "snippet")
    val SOURCES = listOf("manual", "chat", "cli", "agent", "lesson_summary", "learned_from_feedback", "candidate_recipe")
    val STATUSES = listOf("all", "active", "archived", "wrong")
    /** The types Add offers. */
    val ADD_TYPES = listOf("fact", "preference", "note")

    /** memoryUrl: only the filters that are set, and the page's whole range from the top. */
    fun query(search: String, type: String, source: String, status: String, sort: String, rows: Int): Map<String, String> = buildMap {
        if (search.isNotEmpty()) put("search", search)
        if (type.isNotEmpty()) put("type", type)
        if (source.isNotEmpty()) put("source", source)
        if (status.isNotEmpty()) put("status", status)
        if (sort.isNotEmpty()) put("sort", sort)
        put("limit", maxOf(PAGE_SIZE, (rows + PAGE_SIZE - 1) / PAGE_SIZE * PAGE_SIZE).toString())
    }

    private fun parse(text: String): JsonObject? = runCatching { GxJson.parseToJsonElement(text).jsonObject }.getOrNull()

    private fun JsonObject.str(k: String): String? = (this[k] as? JsonPrimitive)?.contentOrNull

    /**
     * parseLesson: a lesson_summary memory, or a type "lesson" row whose content is the same JSON with
     * a steps list. Null when it is not one or its JSON does not read, so it shows as plain text.
     */
    fun lesson(m: MemoryDto): Lesson? {
        val summary = m.source == "lesson_summary"
        if (!summary && m.type != "lesson") return null
        val o = parse(m.content) ?: return null
        val steps = runCatching { o["steps"]?.jsonArray }.getOrNull()
        if (!summary && steps == null) return null
        return Lesson(
            title = o.str("title").orEmpty(),
            steps = steps.orEmpty().map { s -> (s as? JsonObject)?.str("text") ?: (s as? JsonPrimitive)?.contentOrNull.orEmpty() },
            parameters = runCatching { o["parameters"]?.jsonArray }.getOrNull().orEmpty().mapNotNull { p ->
                (p as? JsonObject)?.let { LessonParam(it.str("name").orEmpty().trim(), it.str("description").orEmpty(), it.str("example").orEmpty()) }
            },
        )
    }

    /** True when the structured step editor opens: a lesson_summary whose content reads as JSON. */
    fun editsAsLesson(m: MemoryDto): Boolean = m.source == "lesson_summary" && parse(m.content) != null

    /** handleSave's cleaning: blank steps dropped, names snake_case, blank names dropped; null when no step is left. */
    fun lessonContent(title: String, steps: List<String>, params: List<LessonParam>): String? {
        val kept = steps.map { it.trim() }.filter { it.isNotEmpty() }
        if (kept.isEmpty()) return null
        val cleanParams = params.map { p ->
            LessonParam(
                p.name.trim().lowercase().replace(Regex("[^a-z0-9_]+"), "_").trim('_'),
                p.description.trim(), p.example.trim(),
            )
        }.filter { it.name.isNotEmpty() }
        val o = buildJsonObject {
            put("title", title.trim().ifEmpty { "Lesson" })
            put("steps", buildJsonArray { kept.forEachIndexed { i, s -> add(buildJsonObject { put("order", i + 1); put("text", s) }) } })
            put("parameters", JsonArray(cleanParams.map { p -> buildJsonObject { put("name", p.name); put("description", p.description); put("example", p.example) } }))
        }
        return o.toString()
    }

    private val COMMON = setOf(
        "the", "and", "for", "with", "that", "this", "are", "was", "were", "has", "have", "had",
        "not", "but", "you", "your", "user", "users", "from", "into", "when", "then", "than",
        "its", "his", "her", "their", "they", "them", "our", "use", "uses", "used", "should",
    )

    private fun words(text: String): Set<String> =
        Regex("[a-z0-9]+").findAll(text.lowercase()).map { it.value }.filter { it.length > 2 && it !in COMMON }.toSet()

    /** similarMemories: loaded memories that read like [m], the ones Merge Duplicate offers. Never a lesson. */
    fun similar(m: MemoryDto, all: List<MemoryDto>): List<MemoryDto> {
        val mine = words(m.content)
        if (mine.isEmpty()) return emptyList()
        return all.filter { o ->
            if (o.id == m.id || o.source == "lesson_summary" || lesson(o) != null) return@filter false
            val other = words(o.content)
            val smaller = minOf(mine.size, other.size)
            if (smaller == 0) return@filter false
            val shared = mine.count { it in other }
            (shared == mine.size && shared == other.size) || (shared >= 2 && shared.toDouble() / smaller >= 0.75)
        }
    }

    /** confirmMerge: the target keeps its text with this one appended. */
    fun mergedContent(target: MemoryDto, sourceId: String, sourceText: String) =
        "${target.content}\n\nMerged duplicate $sourceId: ${sourceText.trim()}"
}
