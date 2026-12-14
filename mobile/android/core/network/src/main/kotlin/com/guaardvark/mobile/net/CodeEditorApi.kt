package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.ResponseBody
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query

/**
 * The Code Editor page (pages/CodeEditorPage.jsx with components/codeeditor; api/documentService.js,
 * fileOperationsService.js, codeExecutionService.js). Library documents save by id through
 * /api/docs; repo files through /api/files/write, which refuses while the codebase is locked and
 * for protected files; the live checkout (/api/self-code) is read-only. Running code needs the key
 * on a machine that asks for one.
 */
interface CodeEditorApi {
    /** A library document's text. */
    @GET("api/docs/{id}/content/raw")
    suspend fun documentText(@Path("id") id: Int): Response<ResponseBody>

    /** Saves a library document's text: {content}. */
    @PUT("api/docs/{id}")
    suspend fun saveDocument(@Path("id") id: Int, @Body body: JsonObject): Response<JsonObject>

    /** The running checkout, one folder at a time, read-only. */
    @GET("api/self-code/browse")
    suspend fun repoBrowse(@Query("path") path: String): Response<Envelope<RepoBrowseDto>>

    /** One file of the running checkout: {content, …}. */
    @GET("api/self-code/file")
    suspend fun repoFile(@Query("path") path: String): Response<Envelope<RepoFileDto>>

    /** A repo file by its repo-relative path: {filePath, content}; 423 CODEBASE_LOCKED, 403 PROTECTED_FILE. */
    @POST("api/files/write")
    suspend fun writeRepoFile(@Body body: JsonObject): Response<JsonObject>

    /** {code, timeout, input, environment}: {output, error, exitCode, executionTime}. */
    @POST("api/code-execution/python")
    suspend fun runPython(@Body body: JsonObject): Response<RunResultDto>

    @POST("api/code-execution/javascript")
    suspend fun runJavaScript(@Body body: JsonObject): Response<RunResultDto>

    /** {code, language, options}: {formattedCode}. */
    @POST("api/code-execution/format")
    suspend fun format(@Body body: JsonObject): Response<FormatResultDto>

    /** {code, language, options}: {errors, warnings, score, tool, note}. */
    @POST("api/code-execution/lint")
    suspend fun lint(@Body body: JsonObject): Response<LintResultDto>

    /** The editor's saved session: open tabs with their text, and the other cards' state. */
    @GET("api/state/code-editor/session")
    suspend fun session(): Response<JsonObject>

    @POST("api/state/code-editor/session")
    suspend fun saveSession(@Body body: JsonObject): Response<JsonObject>
}

@Serializable
data class RepoBrowseDto(
    val folders: List<FolderDto> = emptyList(),
    val documents: List<FileDto> = emptyList(),
    @SerialName("relative_path") val relativePath: String = "",
    @SerialName("has_more") val hasMore: Boolean = false,
)

@Serializable
data class RepoFileDto(val content: String? = null, val path: String? = null, @SerialName("relative_path") val relativePath: String? = null)

@Serializable
data class RunResultDto(
    val output: String? = null,
    val error: String? = null,
    val stdout: String? = null,
    val stderr: String? = null,
    val exitCode: Int? = null,
    val executionTime: Double? = null,
)

@Serializable
data class FormatResultDto(val formattedCode: String? = null, val language: String? = null)

@Serializable
data class LintIssueDto(val line: Int? = null, val column: Int? = null, val code: String? = null, val message: String? = null)

@Serializable
data class LintResultDto(
    val errors: List<LintIssueDto> = emptyList(),
    val warnings: List<LintIssueDto> = emptyList(),
    val score: JsonElement? = null,
    val tool: String? = null,
    val note: String? = null,
)

/** The session's tabs, as written by the web page (tabOrigin.js fields). */
fun sessionTabs(session: JsonObject): List<JsonObject> = (session["openTabs"] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()
