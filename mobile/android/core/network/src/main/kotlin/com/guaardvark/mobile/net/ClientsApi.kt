package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.MultipartBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Part
import retrofit2.http.Path

/**
 * The Clients page (pages/ClientPage.jsx, components/modals/ClientActionModal.jsx and
 * LinkingModal.jsx, api/clientService.js) against backend/api/clients_api.py, plus the
 * project updates its project linking makes (projects_api.py:update_project_route).
 */
interface ClientsApi {
    /** get_clients: a bare list, each with project_count. */
    @GET("api/clients")
    suspend fun list(): Response<List<ClientFullDto>>

    /** create_client (the route has the trailing slash). */
    @POST("api/clients/")
    suspend fun create(@Body body: JsonObject): Response<ClientFullDto>

    /** update_client */
    @PUT("api/clients/{id}")
    suspend fun update(@Path("id") id: Int, @Body body: JsonObject): Response<ClientFullDto>

    /** delete_client: 409 with its own words while projects still belong to the client. */
    @DELETE("api/clients/{id}")
    suspend fun delete(@Path("id") id: Int): Response<JsonObject>

    /** upload_client_logo: multipart "file"; answers {logo_path}. */
    @Multipart
    @POST("api/clients/{id}/logo")
    suspend fun uploadLogo(@Path("id") id: Int, @Part file: MultipartBody.Part): Response<JsonObject>

    /** get_projects_for_client */
    @GET("api/clients/{id}/projects")
    suspend fun projectsOf(@Path("id") id: Int): Response<List<LinkProjectDto>>

    /** All projects, for the linking sheet (LinkingModal's list). */
    @GET("api/projects")
    suspend fun allProjects(): Response<List<LinkProjectDto>>

    /** create_project_route, for a project typed into a Work page's form that does not exist yet. */
    @POST("api/projects/")
    suspend fun createProject(@Body body: JsonObject): Response<LinkProjectDto>

    /** update_project_route with only client_id: the client's id to link, null to unlink. */
    @PUT("api/projects/{id}")
    suspend fun setProjectClient(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>
}

/** clients_api.py:serialize_client. The list fields are JSON arrays of strings. */
@Serializable
data class ClientFullDto(
    val id: Int,
    val name: String = "",
    val email: String? = null,
    val phone: String? = null,
    val location: String? = null,
    val notes: String? = null,
    @SerialName("logo_path") val logoPath: String? = null,
    @SerialName("project_count") val projectCount: Int? = null,
    val industry: JsonElement? = null,
    @SerialName("target_audience") val targetAudience: JsonElement? = null,
    @SerialName("unique_selling_points") val uniqueSellingPoints: JsonElement? = null,
    @SerialName("competitor_urls") val competitorUrls: JsonElement? = null,
    @SerialName("brand_voice_examples") val brandVoiceExamples: String? = null,
    val keywords: JsonElement? = null,
    @SerialName("content_goals") val contentGoals: JsonElement? = null,
    @SerialName("regulatory_constraints") val regulatoryConstraints: String? = null,
    @SerialName("geographic_coverage") val geographicCoverage: JsonElement? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
) {
    /** The logo as the web UI loads it (config/logoConfig.js:getLogoUrl). */
    val logoUrl: String? get() = logoPath?.takeIf { it.isNotBlank() }?.let { "/api/uploads/$it" }
}

/**
 * ClientActionModal's ensureArray: an array as it is, a string holding a JSON array parsed,
 * any other string split on commas.
 */
fun JsonElement?.asStringList(): List<String> = when (this) {
    null -> emptyList()
    is JsonArray -> mapNotNull { (it as? JsonPrimitive)?.contentOrNull?.takeIf { s -> s.isNotBlank() } }
    is JsonPrimitive -> {
        val s = contentOrNull.orEmpty()
        if (s.isBlank()) emptyList()
        else runCatching { GxJson.parseToJsonElement(s) as? JsonArray }.getOrNull()?.asStringList()
            ?: s.split(',').map { it.trim() }.filter { it.isNotEmpty() }
    }
    else -> emptyList()
}

@Serializable
data class LinkProjectDto(
    val id: Int,
    val name: String = "",
    @SerialName("client_id") val clientId: Int? = null,
)
