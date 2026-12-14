package com.guaardvark.mobile.net

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.Request
import okhttp3.RequestBody
import okio.BufferedSink
import okio.source
import java.io.InputStream
import java.io.OutputStream

/** Bytes moved so far and the total, when known. */
fun interface TransferProgress {
    fun update(done: Long, total: Long?)
}

/** The backend's request limit (backend/app.py, MAX_CONTENT_LENGTH = 100 MB); larger uploads answer 413. */
const val MACHINE_UPLOAD_LIMIT_BYTES = 100L * 1024 * 1024

/**
 * A request body read from [open] as it is sent, so a large file never sits in
 * memory, reporting progress as it goes. [open] may be called again when OkHttp
 * retries the request.
 */
class StreamingBody(
    private val contentType: MediaType?,
    private val length: Long?,
    private val progress: TransferProgress?,
    private val open: () -> InputStream,
) : RequestBody() {
    override fun contentType(): MediaType? = contentType
    override fun contentLength(): Long = length ?: -1L

    override fun writeTo(sink: BufferedSink) {
        open().source().use { src ->
            val buffer = okio.Buffer()
            var done = 0L
            progress?.update(0, length)
            while (true) {
                val n = src.read(buffer, SEGMENT)
                if (n == -1L) break
                sink.write(buffer, n)
                done += n
                progress?.update(done, length)
            }
        }
    }

    private companion object {
        const val SEGMENT = 64L * 1024
    }
}

/** Where an upload lands: a library folder (FileDesktop's import) and/or a project. */
data class UploadTarget(val folderPath: String? = null, val projectId: Int? = null)

/**
 * POST /api/files/upload (files_api.py:upload_file), as FileDesktop imports a
 * file: multipart "file" plus folder_path, and project_id where one is chosen.
 * The backend indexes it on its own (auto_index defaults to true). Returns
 * Document.to_dict with job_id.
 */
suspend fun GxClient.uploadFile(
    name: String,
    mime: String?,
    length: Long?,
    target: UploadTarget,
    progress: TransferProgress? = null,
    /** False for render inputs (a video's start frame), as the Video page uploads them: no index pass. */
    autoIndex: Boolean = true,
    /** More form fields, as the Bulk Import page adds import_rules, relative_path and its links. */
    extraFields: Map<String, String> = emptyMap(),
    open: () -> InputStream,
): FileDto = withContext(Dispatchers.IO) {
    if (length != null && length > MACHINE_UPLOAD_LIMIT_BYTES) {
        throw GxError.Server(413, "$name is ${length / 1048576} MB; the machine accepts files up to ${MACHINE_UPLOAD_LIMIT_BYTES / 1048576} MB.", "TOO_LARGE")
    }
    val body = MultipartBody.Builder().setType(MultipartBody.FORM)
        .addFormDataPart("file", name, StreamingBody((mime ?: "application/octet-stream").toMediaTypeOrNull(), length, progress, open))
        .apply {
            target.folderPath?.let { addFormDataPart("folder_path", it) }
            target.projectId?.let { addFormDataPart("project_id", it.toString()) }
            extraFields.forEach { (k, v) -> addFormDataPart(k, v) }
        }
        .addFormDataPart("metadata", "{}")
        .apply { if (!autoIndex) addFormDataPart("auto_index", "false") }
        .build()
    val url = address.apiBase.resolve(UPLOAD_PATH.trimStart('/')) ?: error("bad base")
    try {
        http.newCall(Request.Builder().url(url).post(body).build()).execute().use { r ->
            val answer = r.body.string()
            if (!r.isSuccessful) throw RefusalParser.parse(r.code, answer, UPLOAD_PATH)
            GxJson.decodeFromString(Envelope.serializer(FileDto.serializer()), answer).data
                ?: throw GxError.Malformed(IllegalStateException("upload answered without data"))
        }
    } catch (e: GxError) {
        throw e
    } catch (t: Throwable) {
        throw GxError.from(t)
    }
}

/**
 * Streams [pathOrUrl] (a path the backend handed out, or relative to the API
 * base) into [out] through this client, so the key header, the cookie and the
 * home-network checks apply. Returns the byte count.
 */
suspend fun GxClient.download(pathOrUrl: String, out: OutputStream, progress: TransferProgress? = null): Long = withContext(Dispatchers.IO) {
    val url = address.apiBase.resolve(pathOrUrl.trimStart('/')) ?: error("bad url")
    try {
        http.newCall(Request.Builder().url(url).get().build()).execute().use { r ->
            if (!r.isSuccessful) throw RefusalParser.parse(r.code, r.body.string(), url.encodedPath)
            val total = r.body.contentLength().takeIf { it >= 0 }
            var done = 0L
            val sink = okio.Buffer()
            val src = r.body.source()
            progress?.update(0, total)
            while (true) {
                currentCoroutineContext().ensureActive()
                val n = src.read(sink, 64L * 1024)
                if (n == -1L) break
                out.write(sink.readByteArray())
                done += n
                progress?.update(done, total)
            }
            out.flush()
            done
        }
    } catch (e: GxError) {
        throw e
    } catch (e: kotlinx.coroutines.CancellationException) {
        throw e
    } catch (t: Throwable) {
        throw GxError.from(t)
    }
}

const val UPLOAD_PATH = "/api/files/upload"

/** An InputStream over bytes, for callers that already hold the content (shared text). */
fun bytesSource(bytes: ByteArray): () -> InputStream = { bytes.inputStream() }
