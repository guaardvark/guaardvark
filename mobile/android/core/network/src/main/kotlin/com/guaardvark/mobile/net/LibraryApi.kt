package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The library routes the web UI's Files page (components/documents/FileDesktop.jsx),
 * Media page (pages/ImagesPage.jsx, the same desktop with media_only), Projects page
 * and ProjectDetail page call. Every /api/files write is protected by auth_guard
 * (`/api/files/` non-GET); /api/docs, /api/index and /api/projects are open.
 */
interface LibraryApi {
    /**
     * backend/api/files_api.py:browse_folder. fields=media adds media_row's fields;
     * recursive lists every file below [path] and no folders; media_only keeps media.
     */
    @GET("api/files/browse")
    suspend fun browse(
        @Query("path") path: String = "/",
        @Query("fields") fields: String = "media",
        @Query("recursive") recursive: String? = null,
        @Query("media_only") mediaOnly: String? = null,
        @Query("kinds") kinds: String? = null,
        @Query("q") query: String? = null,
        @Query("sort_by") sortBy: String? = null,
        @Query("sort_dir") sortDir: String? = null,
        @Query("offset") offset: Int? = null,
        @Query("limit") limit: Int? = null,
    ): Response<Envelope<BrowseDto>>

    /** backend/api/files_api.py:get_document (Document.to_dict, with error_message). */
    @GET("api/files/document/{id}")
    suspend fun document(@Path("id") id: Int): Response<Envelope<FileDto>>

    /**
     * backend/api/media_recipe_api.py:document_recipe: {success, recipe}. The recipe's `prompt` is whole;
     * a listing row's is cut to 200 characters.
     */
    @GET("api/media/recipe/{id}")
    suspend fun recipe(@Path("id") id: Int): Response<JsonObject>

    /** backend/api/files_api.py:delete_document */
    @DELETE("api/files/document/{id}")
    suspend fun deleteDocument(@Path("id") id: Int): Response<Envelope<JsonObject>>

    /** backend/api/files_api.py:delete_folder */
    @DELETE("api/files/folder/{id}")
    suspend fun deleteFolder(@Path("id") id: Int): Response<Envelope<JsonObject>>

    /** backend/api/files_api.py:bulk_delete; FileDesktop's delete tries this first. */
    @POST("api/files/bulk-delete")
    suspend fun bulkDelete(@Body body: BulkDeleteBody): Response<Envelope<BulkDeleteDto>>

    /** backend/api/indexing_api.py:trigger_document_indexing (202 {message, job_id}). */
    @POST("api/index/{id}")
    suspend fun index(@Path("id") id: Int, @Body body: JsonObject = JsonObject(emptyMap())): Response<IndexStartDto>

    /** backend/api/indexing_api.py:trigger_bulk_indexing (202 {total_documents, skipped}; 423 while paused). */
    @POST("api/index/bulk")
    suspend fun indexBulk(@Body body: IndexBulkBody): Response<IndexStartDto>

    /** backend/api/docs_api.py:list_documents, as ProjectDetailPage lists a project's documents. */
    @GET("api/docs/")
    suspend fun docs(
        @Query("project_id") projectId: Int? = null,
        @Query("page") page: Int = 1,
        @Query("per_page") perPage: Int = 100,
    ): Response<DocsPageDto>

    /** backend/api/docs_api.py:manage_document (DELETE), ProjectDetailPage's delete. */
    @DELETE("api/docs/{id}")
    suspend fun deleteDoc(@Path("id") id: Int): Response<JsonObject>

    /** backend/api/projects_api.py:get_projects_route (a bare list). */
    @GET("api/projects")
    suspend fun projects(): Response<List<ProjectDto>>

    /** backend/api/projects_api.py:get_project_route */
    @GET("api/projects/{id}")
    suspend fun project(@Path("id") id: Int): Response<ProjectDto>

    /** backend/api/projects_api.py:create_project_route; client_id is required. */
    @POST("api/projects/")
    suspend fun createProject(@Body body: ProjectBody): Response<ProjectDto>

    /** backend/api/projects_api.py:update_project_route */
    @PUT("api/projects/{id}")
    suspend fun updateProject(@Path("id") id: Int, @Body body: ProjectBody): Response<ProjectDto>

    /** backend/api/projects_api.py:delete_project_route ({message}) */
    @DELETE("api/projects/{id}")
    suspend fun deleteProject(@Path("id") id: Int): Response<JsonObject>

    /** backend/api/clients_api.py:get_clients (a bare list). */
    @GET("api/clients")
    suspend fun clients(): Response<List<ClientDto>>

    /** backend/api/clients_api.py:create_client */
    @POST("api/clients/")
    suspend fun createClient(@Body body: ClientBody): Response<ClientDto>
}

@Serializable
data class BrowseDto(
    val path: String = "/",
    val folders: List<FolderDto> = emptyList(),
    val documents: List<FileDto> = emptyList(),
    val breadcrumbs: List<CrumbDto> = emptyList(),
    @SerialName("total_folders") val totalFolders: Int = 0,
    @SerialName("total_documents") val totalDocuments: Int = 0,
    val offset: Int = 0,
    val limit: Int = 0,
    @SerialName("has_more") val hasMore: Boolean = false,
    @SerialName("folder_id") val folderId: Int? = null,
)

@Serializable
data class CrumbDto(val name: String, val path: String)

/**
 * Folder.to_dict_light plus the counts browse adds. The live repository mount
 * (files_api.py:_live_repo_mount_folder) has a string id ("repo:.") and
 * source_type "live_repo"; it is read-only and its ids are not integers.
 */
@Serializable
data class FolderDto(
    val id: JsonElement,
    val name: String,
    val path: String,
    @SerialName("source_type") val sourceType: String? = null,
    @SerialName("is_repository") val isRepository: Boolean = false,
    @SerialName("subfolder_count") val subfolderCount: Int = 0,
    @SerialName("document_count") val documentCount: Int = 0,
    @SerialName("indexed_document_count") val indexedDocumentCount: Int = 0,
    @SerialName("updated_at") val updatedAt: String? = null,
) {
    val intId: Int? get() = (id as? JsonPrimitive)?.intOrNull
    val liveRepo: Boolean get() = sourceType == "live_repo" || intId == null
}

/**
 * Document.to_dict_light, media_row's fields (fields=media) and, from
 * /api/files/document/<id> or an upload, Document.to_dict's error_message and
 * project. An upload's answer names the indexing job it queued as job_id;
 * Document.to_dict names a document's indexing job indexing_job_id. [jobId] is
 * whichever was sent.
 */
@Serializable
data class FileDto(
    val id: JsonElement,
    val filename: String = "",
    val path: String? = null,
    val type: String? = null,
    val size: Long? = null,
    @SerialName("index_status") val indexStatus: String? = null,
    @SerialName("is_code_file") val isCodeFile: Boolean = false,
    @SerialName("folder_id") val folderId: Int? = null,
    @SerialName("project_id") val projectId: Int? = null,
    @SerialName("uploaded_at") val uploadedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("source_type") val sourceType: String? = null,
    val media: String? = null,
    val title: String? = null,
    val prompt: String? = null,
    val model: String? = null,
    @SerialName("duration_s") val durationS: Double? = null,
    val width: Int? = null,
    val height: Int? = null,
    @SerialName("job_id") val uploadJobId: String? = null,
    @SerialName("indexing_job_id") val indexingJobId: String? = null,
    /** What made the file, as the generator filed it (a song's arrangement, lyrics, length); sent by get_document. */
    val metadata: JsonObject? = null,
) {
    val intId: Int? get() = (id as? JsonPrimitive)?.intOrNull
    val liveRepo: Boolean get() = sourceType == "live_repo" || intId == null
    val jobId: String? get() = uploadJobId ?: indexingJobId
}

@Serializable
data class BulkDeleteItem(val type: String, val id: Int)

@Serializable
data class BulkDeleteBody(val items: List<BulkDeleteItem>)

@Serializable
data class BulkDeleteDto(
    @SerialName("deleted_folders") val deletedFolders: Int = 0,
    @SerialName("deleted_documents") val deletedDocuments: Int = 0,
    val errors: List<JsonObject> = emptyList(),
)

@Serializable
data class IndexBulkBody(
    @SerialName("folder_ids") val folderIds: List<Int> = emptyList(),
    @SerialName("document_ids") val documentIds: List<Int> = emptyList(),
)

@Serializable
data class IndexStartDto(
    val message: String? = null,
    @SerialName("job_id") val jobId: JsonElement? = null,
    @SerialName("total_documents") val totalDocuments: Int = 0,
    val skipped: Int = 0,
)

@Serializable
data class DocsPageDto(
    val documents: List<FileDto> = emptyList(),
    val total: Int = 0,
    val pages: Int = 0,
)

@Serializable
data class ProjectClientDto(val id: Int, val name: String = "")

@Serializable
data class ProjectDto(
    val id: Int,
    val name: String,
    val description: String? = null,
    @SerialName("client_id") val clientId: Int? = null,
    val client: ProjectClientDto? = null,
    @SerialName("document_count") val documentCount: Int = 0,
    @SerialName("website_count") val websiteCount: Int = 0,
    @SerialName("task_count") val taskCount: Int = 0,
    @SerialName("rule_count") val ruleCount: Int = 0,
    @SerialName("video_count") val videoCount: Int = 0,
    @SerialName("root_path") val rootPath: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
)

@Serializable
data class ProjectBody(
    val name: String,
    val description: String,
    @SerialName("client_id") val clientId: Int,
)

@Serializable
data class ClientDto(val id: Int, val name: String = "")

@Serializable
data class ClientBody(val name: String)

/** Index statuses as the backend writes them (Document.index_status). */
object IndexStatus {
    /** FileDesktop's INDEX_IN_PROGRESS: the orange dot, and what keeps it polling. */
    val IN_PROGRESS = setOf("INDEXING", "PENDING")
    const val INDEXED = "INDEXED"
    const val ERROR = "ERROR"
}

/** The kind a file is shown as (components/documents/desktopView.js:kindOf). */
fun kindOf(file: FileDto): String {
    file.media?.takeIf { it != "other" }?.let { return it }
    return when (file.filename.substringAfterLast('.', "").lowercase()) {
        "png", "jpg", "jpeg", "webp", "gif", "bmp" -> "image"
        "mp4", "webm", "mov", "mkv" -> "video"
        "wav", "mp3", "flac", "ogg", "m4a" -> "audio"
        else -> "other"
    }
}

/**
 * desktopView.js:thumbnailUrl: a WebP at most [size] px on its long side; the
 * modification stamp lets it be cached. Relative to the API base.
 */
fun thumbnailPath(file: FileDto, size: Int = 320): String {
    val stamp = java.net.URLEncoder.encode(file.updatedAt ?: file.uploadedAt ?: "", "UTF-8")
    return "api/files/thumbnail?document_id=${file.intId}&size=$size&v=$stamp"
}

/** The file itself (files_api.py:download_document; inline for media, Range-capable). */
fun downloadPath(documentId: Int): String = "api/files/document/$documentId/download"

/**
 * FileDesktop.jsx:indexingMessage: what a bulk index did, as the web UI words it,
 * through [t] (the web UI's translation lookup).
 */
fun indexingMessage(queued: Int, skipped: Int, folderCount: Int, t: (String, Map<String, Any?>) -> String): String {
    if (queued == 0) {
        if (skipped == 0) return t("documents.indexing.nothing", emptyMap())
        return if (skipped == 1) t("documents.indexing.alreadyIndexedOne", emptyMap())
        else t("documents.indexing.alreadyIndexedAll", mapOf("count" to skipped))
    }
    val documents = t("documents.indexing.documentCount", mapOf("count" to queued))
    val folders = t("documents.indexing.folderCount", mapOf("count" to folderCount))
    return if (folderCount > 0) {
        if (skipped > 0) t("documents.indexing.startedFromFoldersSkipped", mapOf("documents" to documents, "folders" to folders, "skipped" to skipped))
        else t("documents.indexing.startedFromFolders", mapOf("documents" to documents, "folders" to folders))
    } else {
        if (skipped > 0) t("documents.indexing.startedSkipped", mapOf("documents" to documents, "skipped" to skipped))
        else t("documents.indexing.started", mapOf("documents" to documents))
    }
}

/** JSON text of a field, for the few routes whose ids arrive as numbers or strings. */
fun JsonElement?.idText(): String? = (this as? JsonPrimitive)?.contentOrNull
