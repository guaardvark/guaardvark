package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.QueryMap

/**
 * The File Generation page (pages/FileGenerationPage.jsx; api/bulkGenerationService.js
 * generateStructuredCSV and generateBulkXML, filegenService.generateFileFromChat, taskService
 * createTask) against backend/api/bulk_generation_api.py, generation_api.py and tasks_api.py, with
 * the lists its pickers read.
 */
interface FileGenApi {
    /** One page of rules; the page asks for the active ones. */
    @GET("api/rules")
    suspend fun rules(@QueryMap query: Map<String, String>): Response<List<RuleDto>>

    @GET("api/projects")
    suspend fun projects(): Response<List<FileGenProjectDto>>

    @GET("api/clients")
    suspend fun clients(): Response<List<FileGenClientDto>>

    @GET("api/websites")
    suspend fun websites(): Response<List<FileGenWebsiteDto>>

    /** The active chat model, the default the page names. */
    @GET("api/model/")
    suspend fun currentModel(): Response<CurrentModelEnvelope>

    /** start_bulk_csv_job: starts the job and answers with its ids. */
    @POST("api/bulk-generate/csv")
    suspend fun csv(@Body body: JsonObject): Response<JsonObject>

    /** generate_bulk_xml: answers when the file is written (the web UI waits up to 10 minutes). */
    @POST("api/bulk-generate/xml")
    suspend fun xml(@Body body: JsonObject): Response<JsonObject>

    /** direct_generate_and_save_file_route: the model writes and runs code that writes the file. */
    @POST("api/generate/direct_generate_and_save")
    suspend fun single(@Body body: JsonObject): Response<JsonObject>

    @POST("api/tasks")
    suspend fun createTask(@Body body: JsonObject): Response<JsonElement>
}

@Serializable
data class CurrentModelEnvelope(val data: CurrentModelDto? = null)

@Serializable
data class FileGenProjectDto(val id: Int, val name: String = "", val notes: String? = null)

@Serializable
data class FileGenClientDto(
    val id: Int,
    val name: String = "",
    val notes: String? = null,
    @SerialName("competitor_urls") val competitorUrls: List<String> = emptyList(),
)

@Serializable
data class FileGenWebsiteDto(
    val id: Int,
    val url: String = "",
    val client: FileGenRefDto? = null,
    val project: FileGenRefDto? = null,
)

@Serializable
data class FileGenRefDto(val id: Int, val name: String? = null)

/** The batch card's form, as the page keeps it. */
data class BatchForm(
    val format: String = "csv",
    val filename: String = "",
    val items: String = "",
    val ruleId: Int? = null,
    val project: FileGenProjectDto? = null,
    val websiteId: Int? = null,
    val clientWebsite: String = "",
    val targetWebsite: String = "",
    val useClientCompetitors: Boolean = true,
    val pageCount: Int = 10,
    val client: FileGenClientDto? = null,
    val model: String = "",
    val insertContent: String = "",
    val insertPosition: String = "none",
    val enhanced: Boolean = false,
) {
    private val topics get() = items.split('\n').filter { it.isNotBlank() }
    private val projectName get() = project?.name
    private val insert get() = if (insertPosition != "none") JsonPrimitive(insertContent) else JsonNull
    private val insertAt get() = if (insertPosition != "none") JsonPrimitive(insertPosition) else JsonNull

    val ready: Boolean get() = filename.isNotBlank() && ruleId != null && (items.isNotBlank() || pageCount > 0)

    /**
     * What generateStructuredCSV sends for the page's CSV path: only the fields that function
     * passes on (it leaves out the prompt rule and the insert, as the web page's request does).
     * The model goes only when one is picked; otherwise the machine uses its own default, which
     * is what the web page's request amounts to.
     */
    fun csvBody(): JsonObject = buildJsonObject {
        put("output_filename", filename)
        put("client", client?.name ?: "Professional Services")
        put("project", projectName ?: "Content Generation")
        put("website", clientWebsite.ifEmpty { "client-website.com" })
        put("topics", JsonArray(topics.map(::JsonPrimitive)))
        put("num_items", if (pageCount > 0) pageCount else 10)
        put("target_word_count", 500)
        put("concurrent_workers", 5)
        put("batch_size", 25)
        put("context_mode", if (enhanced) "enhanced" else "basic")
        put("use_entity_context", enhanced)
        put("use_competitor_analysis", enhanced && (targetWebsite.isNotEmpty() || useClientCompetitors))
        put("use_document_intelligence", enhanced)
        targetWebsite.takeIf { it.isNotEmpty() }?.let { put("competitor_url", it) }
        client?.notes?.takeIf { it.isNotEmpty() }?.let { put("client_notes", it) }
        client?.id?.let { put("client_id", it) }
        model.takeIf { it.isNotEmpty() }?.let { put("model_name", it) }
    }

    /** handleBatchXMLGeneration's params. */
    fun xmlBody(): JsonObject = buildJsonObject {
        put("output_filename", filename)
        put("client", client?.name ?: "Professional Services")
        put("project", projectName ?: "Content Generation")
        put("website", clientWebsite.ifEmpty { "website.com" })
        put("client_notes", client?.notes?.let(::JsonPrimitive) ?: JsonNull)
        put("competitor_url", targetWebsite.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
        put("project_notes", project?.notes?.let(::JsonPrimitive) ?: JsonNull)
        put("topics", JsonArray(topics.map(::JsonPrimitive)))
        put("num_items", pageCount)
        put("target_word_count", 500)
        put("concurrent_workers", 5)
        put("batch_size", 25)
        put("model_name", model.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
        put("prompt_rule_id", ruleId?.let(::JsonPrimitive) ?: JsonNull)
        put("insert_content", insert)
        put("insert_position", insertAt)
    }

    /** handleSaveAsTask's task, with its workflow_config as a JSON string. */
    fun taskBody(ruleName: String, website: FileGenWebsiteDto?): JsonObject {
        val config = buildJsonObject {
            put("page_count", pageCount)
            put("items", JsonArray(topics.map(::JsonPrimitive)))
            put("prompt_rule_id", ruleId?.let(::JsonPrimitive) ?: JsonNull)
            put("client_id", (client?.id ?: website?.client?.id)?.let(::JsonPrimitive) ?: JsonNull)
            put("client_website", clientWebsite.ifEmpty { website?.url.orEmpty() }.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
            put("target_website", targetWebsite.ifEmpty { null }?.let(::JsonPrimitive) ?: JsonNull)
            put("website_id", website?.id?.let(::JsonPrimitive) ?: JsonNull)
            put("insert_content", insert)
            put("insert_position", insertAt)
            put("context_mode", if (enhanced) "enhanced" else "basic")
            put("use_entity_context", enhanced)
            put("use_competitor_analysis", enhanced && (targetWebsite.isNotEmpty() || useClientCompetitors))
            put("use_document_intelligence", enhanced)
        }
        return buildJsonObject {
            put("name", "CSV Generation: $filename")
            put("description", "Generate $pageCount CSV rows using rule: $ruleName" + (website?.client?.name?.let { " for $it" } ?: ""))
            put("type", "file_generation")
            put("priority", 2)
            put("project_id", (project?.id ?: website?.project?.id)?.let(::JsonPrimitive) ?: JsonNull)
            put("client_name", client?.name ?: website?.client?.name ?: "")
            put("target_website", clientWebsite.ifEmpty { website?.url.orEmpty() })
            put("prompt_text", "Generate $pageCount CSV rows for: $items")
            put("output_filename", filename)
            put("model_name", model)
            put("prompt_rule_id", ruleId?.let(::JsonPrimitive) ?: JsonNull)
            put("page_count", pageCount)
            put("workflow_config", config.toString())
        }
    }

    companion object {
        /** generateNextFilename: the site's domain with _001 and the format's extension. */
        fun filenameFor(url: String, format: String): String {
            val domain = url.replace(Regex("https?://(www\\.)?"), "").removeSuffix("/").removePrefix("www.")
            return "${domain}_001." + if (format == "xml") "xml" else "csv"
        }

        /** handleDuplicate: the name with _copy_ and the time. */
        fun copyName(filename: String, stamp: String) = "${filename.replace(".csv", "")}_copy_$stamp.csv"
    }
}

object FileGen {
    /** The rule types the batch picker offers. */
    val BATCH_TYPES = setOf("COMMAND_RULE", "PROMPT_TEMPLATE")

    /** The code-generation picker: command rules whose command or name speaks of code. */
    fun isCodeRule(r: RuleDto) = r.type == "COMMAND_RULE" &&
        (r.commandLabel?.contains("codegen") == true || r.commandLabel?.contains("createfile") == true || r.name?.lowercase()?.contains("code") == true)

    /** handleGenerateSingleFile's request. */
    fun singleBody(filename: String, instructions: String, ruleId: Int?): JsonObject = buildJsonObject {
        put("outputfile", filename)
        put("prompt_text", instructions)
        put("project_id", JsonNull)
        put("tags", JsonNull)
        put("rule_id", ruleId?.let(::JsonPrimitive) ?: JsonNull)
    }

    fun str(o: JsonObject, k: String): String? = (o[k] as? JsonPrimitive)?.contentOrNull
}
