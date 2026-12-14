package com.guaardvark.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

/**
 * The CSV Gen page (pages/ContentLibraryPage.jsx, api/outputService.js): the tracking files of
 * bulk CSV generations (backend/api/output_api.py) and the retry of their failed rows
 * (backend/api/bulk_generation_api.py:retry_failed_rows). Downloads go through [csvPath] and
 * [xmlPath] with [GxClient.download].
 */
interface OutputsApi {
    /** output_api.py:list_outputs, newest first. The trailing slash is the route; without it Flask redirects. */
    @GET("api/outputs/")
    suspend fun list(): Response<OutputsDto>

    /** output_api.py:get_output_details: {success, data: the whole tracking file}. */
    @GET("api/outputs/{filename}")
    suspend fun details(@Path("filename") filename: String): Response<OutputDetailsDto>

    /** output_api.py:delete_output */
    @DELETE("api/outputs/{filename}")
    suspend fun delete(@Path("filename") filename: String): Response<JsonObject>

    /** Runs the retry to the end before it answers, so it goes out once and waits without a read timeout. */
    @POST("api/bulk-generate/retry")
    suspend fun retry(@Body body: RetryBody): Response<RetryDto>
}

object Outputs {
    /** outputService.js:downloadOutputCSV: the merged CSV, with retry results, active rows only. */
    fun csvPath(filename: String) = "api/outputs/$filename/merged-csv"
    fun xmlPath(filename: String) = "api/outputs/$filename/xml"

    /** The names output_api.py gives the downloads (its Content-Disposition). */
    fun csvName(filename: String) = filename.replace("_tracking_", "_merged_").replace(".json", ".csv")
    fun xmlName(filename: String) = filename.replace("_tracking_", "_content_").replace(".json", ".xml")

    /** ContentLibraryPage.jsx:handleRetryOutput and OutputModal's quick retry: every inactive row, the original model, rule 19. */
    fun quickRetry(output: OutputDto) = RetryBody(trackingFile = output.filename, outputFilename = "retry_${output.jobId}.csv")
}

@Serializable
data class OutputsDto(
    val success: Boolean = true,
    val outputs: List<OutputDto> = emptyList(),
    val total: Int = 0,
    val error: String? = null,
)

/** output_api.py:get_tracking_files, one entry. */
@Serializable
data class OutputDto(
    val filename: String,
    @SerialName("job_id") val jobId: String = "unknown",
    @SerialName("export_timestamp") val exportTimestamp: String? = null,
    @SerialName("target_row_count") val targetRowCount: Int = 0,
    @SerialName("total_rows") val totalRows: Int = 0,
    @SerialName("active_rows") val activeRows: Int = 0,
    @SerialName("inactive_rows") val inactiveRows: Int = 0,
    @SerialName("replaced_rows") val replacedRows: Int = 0,
    @SerialName("failed_rows") val failedRows: Int = 0,
    @SerialName("success_rate") val successRate: Double = 0.0,
    @SerialName("file_size") val fileSize: Long = 0,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("modified_at") val modifiedAt: String? = null,
    @SerialName("has_retries") val hasRetries: Boolean = false,
    @SerialName("model_name") val modelName: String? = null,
    val client: String? = null,
    val project: String? = null,
) {
    /** OutputCard.jsx:getStatusConfig */
    val status: OutputStatus get() = when {
        failedRows > 0 -> OutputStatus.FAILED
        replacedRows > 0 -> OutputStatus.REPLACED
        else -> OutputStatus.COMPLETE
    }
}

enum class OutputStatus { FAILED, REPLACED, COMPLETE }

@Serializable
data class OutputDetailsDto(val success: Boolean = true, val data: TrackingDto? = null, val error: String? = null)

@Serializable
data class TrackingDto(@SerialName("row_records") val rowRecords: List<RowRecordDto> = emptyList())

/** One row of a tracking file (backend/utils/bulk_csv_generator.py), the fields the page shows and the row's text. */
@Serializable
data class RowRecordDto(
    @SerialName("unique_id") val uniqueId: String? = null,
    @SerialName("original_topic") val originalTopic: String? = null,
    val status: String? = null,
    @SerialName("replacement_count") val replacementCount: Double = 0.0,
    @SerialName("final_word_count") val finalWordCount: Double = 0.0,
    @SerialName("is_active") val isActive: Boolean = false,
    @SerialName("current_row_data") val currentRowData: JsonObject? = null,
) {
    /** The row's columns as text, in the file's order: what the CSV row holds. */
    val columns: List<Pair<String, String>>
        get() = currentRowData.orEmpty().map { (k, v) -> k to ((v as? JsonPrimitive)?.contentOrNull ?: v.toString()) }
}

@Serializable
data class RetryBody(
    @SerialName("tracking_file") val trackingFile: String,
    @SerialName("retry_mode") val retryMode: String = "all_inactive",
    @SerialName("output_filename") val outputFilename: String = "retry_output.csv",
    @SerialName("model_name") val modelName: String = "",
    @SerialName("prompt_rule_id") val promptRuleId: Int = 19,
    @SerialName("max_retries") val maxRetries: Int = 5,
    @SerialName("concurrent_workers") val concurrentWorkers: Int = 10,
    @SerialName("batch_size") val batchSize: Int = 50,
)

@Serializable
data class RetryDto(
    val success: Boolean = true,
    val message: String? = null,
    @SerialName("retry_job_id") val retryJobId: String? = null,
    val error: String? = null,
)
