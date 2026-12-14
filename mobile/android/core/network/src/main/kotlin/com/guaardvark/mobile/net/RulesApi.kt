package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.put
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.QueryMap

/**
 * The Rules & Prompts page (pages/RulesPage.jsx, modals/RuleActionModal.jsx and LinkingModal.jsx,
 * api/ruleService.js, utilService entity links) against backend/api/rules_api.py and
 * entity_links_api.py. auth_guard leaves these open.
 */
interface RulesApi {
    /** One page (at most 100) with the real count in X-Total-Count. */
    @GET("api/rules")
    suspend fun list(@QueryMap query: Map<String, String>): Response<List<JsonObject>>

    @POST("api/rules")
    suspend fun create(@Body body: JsonObject): Response<JsonObject>

    @PUT("api/rules/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    @DELETE("api/rules/{id}")
    suspend fun delete(@Path("id") id: Int): Response<JsonElement>

    /** {links: {projects: [...]}} */
    @GET("api/entity-links/rule/{id}/links")
    suspend fun links(@Path("id") id: Int): Response<EntityLinksDto>

    /** {linked_ids: [...]} replaces the rule's project links. */
    @PUT("api/entity-links/rule/{id}/links/projects")
    suspend fun setProjects(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class EntityLinksDto(val success: Boolean = true, val links: Map<String, List<LinkedItemDto>> = emptyMap(), val error: String? = null)

@Serializable
data class LinkedItemDto(val id: Int, val name: String? = null)

/** backend/models.py:Rule.to_dict, the parts the page shows. */
@Serializable
data class RuleDto(
    val id: Int,
    val name: String? = null,
    val description: String? = null,
    @SerialName("rule_text") val ruleText: String? = null,
    @SerialName("command_label") val commandLabel: String? = null,
    @SerialName("target_models") val targetModels: List<String> = emptyList(),
    @SerialName("is_active") val isActive: Boolean = false,
    val level: String? = null,
    val type: String? = null,
    @SerialName("project_id") val projectId: Int? = null,
    @SerialName("client_id") val clientId: Int? = null,
    @SerialName("reference_id") val referenceId: String? = null,
) {
    /** normalizeRule: no targets means every model. */
    val targets: List<String> get() = targetModels.ifEmpty { listOf(Rules.ALL_MODELS) }
}

/** A rule as the list holds it: what the page shows, and the row as sent, for duplicate and toggle. */
data class RuleItem(val rule: RuleDto, val raw: JsonObject)

data class RulesPage(val items: List<RuleItem>, val total: Int)

/** RuleActionModal's form. */
data class RuleForm(
    val name: String = "",
    val description: String = "",
    val ruleText: String = "",
    val commandLabel: String = "",
    val targets: List<String> = listOf(Rules.ALL_MODELS),
    val active: Boolean = true,
) {
    companion object {
        fun of(r: RuleDto?) = RuleForm(
            r?.name.orEmpty(), r?.description.orEmpty(), r?.ruleText.orEmpty(), r?.commandLabel.orEmpty(),
            r?.targets ?: listOf(Rules.ALL_MODELS), r?.isActive != false,
        )
    }
}

object Rules {
    const val ALL_MODELS = "__ALL__"
    const val PAGE_SIZE = 100

    /** Rules the engine finds by name: the name of an existing one is read-only. */
    val LOOKED_UP_NAMES = listOf("global_default_chat_system_prompt", "enhanced_chat", "qa_default")

    /** effectiveTypeAndLevel: an existing rule keeps what it was stored with; a new one is derived from the form. */
    fun typeAndLevel(form: RuleForm, existing: RuleDto?): Pair<String?, String> {
        if (existing?.level != null) return existing.type to existing.level
        val name = form.name.trim().lowercase()
        return when {
            form.commandLabel.isNotBlank() -> "COMMAND_RULE" to "USER_GLOBAL"
            name == "qa_default" -> "QA_TEMPLATE" to "SYSTEM"
            name in LOOKED_UP_NAMES -> "PROMPT_TEMPLATE" to "SYSTEM"
            else -> "PROMPT_TEMPLATE" to "USER_GLOBAL"
        }
    }

    /** displayKind: COMMAND, SYSTEM, LEARNED or PROMPT. */
    fun kind(type: String?, level: String?) = when {
        type == "COMMAND_RULE" -> "COMMAND"
        level == "SYSTEM" -> "SYSTEM"
        level == "LEARNED" -> "LEARNED"
        else -> "PROMPT"
    }

    /** The list's Type column: the command, SYSTEM for the two system prompt names, else PROMPT. */
    fun column(r: RuleDto): String = when {
        r.type == "COMMAND_RULE" -> r.commandLabel?.takeIf { it.isNotBlank() } ?: "/cmd"
        r.name == "qa_default" || r.name == "global_default_chat_system_prompt" -> "SYSTEM"
        else -> "PROMPT"
    }

    /** handleSave's body. */
    fun body(form: RuleForm, existing: RuleDto?): JsonObject {
        val (type, level) = typeAndLevel(form, existing)
        return buildJsonObject {
            existing?.let { put("id", it.id) }
            put("name", form.name)
            put("description", form.description)
            put("rule_text", form.ruleText)
            put("command_label", form.commandLabel)
            put("target_models", JsonArray(form.targets.ifEmpty { listOf(ALL_MODELS) }.map(::JsonPrimitive)))
            put("is_active", form.active)
            put("project_id", existing?.projectId?.let(::JsonPrimitive) ?: JsonNull)
            put("client_id", existing?.clientId?.let(::JsonPrimitive) ?: JsonNull)
            put("level", level)
            if (type != null) put("type", type)
        }
    }

    /** handleDuplicateRule: every field but id and times, inactive, "(Copy)", a fresh command label. */
    fun duplicate(raw: JsonObject, r: RuleDto, random: Int): JsonObject {
        val fields = raw - setOf("id", "created_at", "updated_at")
        val label = r.commandLabel?.takeIf { it.isNotEmpty() }?.let { "${it}_copy_$random" } ?: ""
        return JsonObject(fields + mapOf("is_active" to JsonPrimitive(false), "name" to JsonPrimitive("${r.name} (Copy)"), "command_label" to JsonPrimitive(label)))
    }

    /** handleToggleActive: the row as sent, with is_active flipped. */
    fun toggled(raw: JsonObject, on: Boolean): JsonObject = JsonObject(raw + ("is_active" to JsonPrimitive(on)))
}

/** getRulesPage: one page and the X-Total-Count header (the page's length on an older backend). */
suspend fun GxClient.rulesPage(learnedOnly: Boolean, page: Int): RulesPage {
    val q = buildMap {
        if (learnedOnly) put("level", "LEARNED")
        put("page", page.toString())
        put("per_page", Rules.PAGE_SIZE.toString())
    }
    val r = try {
        rules.list(q)
    } catch (t: Throwable) {
        if (t is kotlinx.coroutines.CancellationException) throw t
        throw GxError.from(t)
    }
    if (!r.isSuccessful) throw RefusalParser.parse(r.code(), withContext(Dispatchers.IO) { r.errorBody()?.string() }, "/api/rules")
    val rows = r.body().orEmpty()
    val items = rows.mapNotNull { o -> runCatching { RuleItem(GxJson.decodeFromJsonElement<RuleDto>(o), o) }.getOrNull() }
    return RulesPage(items, r.headers()["X-Total-Count"]?.toIntOrNull() ?: items.size)
}
