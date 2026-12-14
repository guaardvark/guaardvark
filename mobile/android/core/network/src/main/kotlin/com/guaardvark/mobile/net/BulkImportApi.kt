package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query
import java.text.Normalizer

/**
 * The Bulk Import page (pages/BulkImportDocumentsPage.jsx, components/documents/bulkImport,
 * components/common/DirectoryPicker.jsx, api/bulkImportService.js) against
 * backend/api/files_api.py. browse-server is protected for every method; the start and
 * folder creation are protected as /api/files writes; the job status, /browse and the link
 * lists are open.
 */
interface BulkImportApi {
    /** files_api.py:browse_server_directory. A refusal is 403 {error, code: PATH_NOT_ALLOWED, roots, home}. */
    @GET("api/files/browse-server")
    suspend fun browseServer(@Query("path") path: String, @Query("include_files") includeFiles: Boolean = false): Response<ServerFolderDto>

    /** files_api.py:bulk_import_documents: 202 {job_id, status, message}, no envelope. */
    @POST("api/files/bulk-import")
    suspend fun start(@Body body: JsonObject): Response<BulkImportStartDto>

    /** The job record as the worker writes it; 404 {error: "Job not found"} once it has expired (an hour). */
    @GET("api/files/bulk-import/{id}/status")
    suspend fun status(@Path("id") id: String): Response<BulkImportJobDto>

    /** files_api.py:create_folder: 201 with the folder; 409 FOLDER_EXISTS. */
    @POST("api/files/folder")
    suspend fun createFolder(@Body body: JsonObject): Response<Envelope<FolderDto>>

    /** websites_api.py: a bare list. */
    @GET("api/websites")
    suspend fun websites(): Response<List<WebsiteRefDto>>
}

@Serializable
data class ServerDirDto(val name: String, @SerialName("item_count") val itemCount: Int = -1, val modified: Double? = null)

@Serializable
data class ServerFolderDto(
    val path: String = "",
    val directories: List<ServerDirDto> = emptyList(),
    @SerialName("parent_path") val parentPath: String? = null,
    val roots: List<String> = emptyList(),
    val home: String? = null,
)

@Serializable
data class BulkImportStartDto(@SerialName("job_id") val jobId: String? = null, val status: String? = null, val message: String? = null)

@Serializable
data class SkippedPrivateDto(
    @SerialName("hidden_dirs") val hiddenDirs: Int = 0,
    @SerialName("hidden_files") val hiddenFiles: Int = 0,
    @SerialName("sensitive_files") val sensitiveFiles: Int = 0,
    val symlinks: Int = 0,
    @SerialName("internal_dirs") val internalDirs: Int = 0,
) {
    /** hidden_dirs + internal_dirs, as skippedPhrase counts folders. */
    val folders: Int get() = hiddenDirs + internalDirs
    val files: Int get() = hiddenFiles + sensitiveFiles + symlinks
}

@Serializable
data class BulkImportStatsDto(
    @SerialName("total_files") val totalFiles: Int = 0,
    val imported: Int = 0,
    val skipped: Int = 0,
    val errors: Int = 0,
    @SerialName("queued_for_indexing") val queuedForIndexing: Int = 0,
    /** A dry run's base file names. */
    val files: List<String> = emptyList(),
    @SerialName("skipped_private") val skippedPrivate: SkippedPrivateDto? = null,
)

@Serializable
data class BulkImportJobDto(
    @SerialName("job_id") val jobId: String? = null,
    val status: String = "processing",
    val message: String? = null,
    val progress: Double? = null,
    val stats: BulkImportStatsDto? = null,
)

@Serializable
data class WebsiteRefDto(val id: Int, val url: String = "")

/**
 * The page's fixed import rules (utils/droppedFiles.js, the same list as
 * backend/utils/path_safety.py:SENSITIVE_PATTERNS): what a phone import leaves out before
 * anything is sent. The server checks the same rules again.
 */
object ImportRules {
    val SENSITIVE_PATTERNS = listOf(
        ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.kdbx",
        "*.ppk", "*.jks", "*.keystore",
        "id_rsa*", "id_dsa*", "id_ed25519*", "id_ecdsa*",
        ".netrc", ".pgpass", ".npmrc", ".pypirc",
        "credentials", "credentials.*", "mcp_servers.json", ".git-credentials",
        ".*secret*", "*.secret", "client_secret*.json",
    )

    /** The page's per-file cap: the machine's 100 MiB request limit less room for the form. */
    const val MAX_FILE_BYTES = 100L * 1024 * 1024 - 64 * 1024

    private val regexes = SENSITIVE_PATTERNS.map { glob ->
        Regex(glob.map { c -> if (c == '*') ".*" else Regex.escape(c.toString()) }.joinToString(""))
    }

    fun sensitive(name: String): Boolean = name.lowercase().let { n -> regexes.any { it.matches(n) } }

    enum class Skip { HIDDEN_DIR, HIDDEN_FILE, SENSITIVE }

    /** Why a file at [relativePath] ("Top/sub/a.pdf") is left out, or null when it goes. */
    fun refusal(relativePath: String): Skip? {
        val parts = relativePath.split('/').filter { it.isNotEmpty() }
        if (parts.dropLast(1).any { it.startsWith(".") }) return Skip.HIDDEN_DIR
        val name = parts.lastOrNull() ?: return Skip.HIDDEN_FILE
        if (name.startsWith(".")) return Skip.HIDDEN_FILE
        if (sensitive(name)) return Skip.SENSITIVE
        return null
    }

    /**
     * Werkzeug's secure_filename, which the backend applies to folder and file names: the
     * page matches names that way so a second import skips what the first brought in.
     */
    fun secureFilename(name: String): String {
        val ascii = Normalizer.normalize(name, Normalizer.Form.NFKD).filter { it.code < 128 }
        val joined = ascii.replace('/', ' ').replace('\\', ' ').trim().split(Regex("\\s+")).joinToString("_")
        return joined.replace(Regex("[^A-Za-z0-9_.-]"), "").trim('.', '_')
    }
}

/** Statuses the page treats as finished (importStatus.js). */
object ImportStatus {
    private val terminal = setOf("complete", "completed", "error", "failed", "cancelled", "stopped")
    fun terminal(status: String?): Boolean = status?.lowercase() in terminal
    fun success(status: String?): Boolean = status?.lowercase() in setOf("complete", "completed")
}
