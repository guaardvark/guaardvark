package com.guaardvark.mobile.data

import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.HistoryMessageDto
import com.guaardvark.mobile.net.SessionDto
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Chat sessions and history for a machine: read from the Room cache first,
 * then refreshed from the server, which always wins.
 */
@Singleton
class ChatRepository @Inject constructor(
    private val connections: Connections,
    private val cache: ChatCacheDao,
) {
    fun cachedSessions(machine: SavedMachine): Flow<List<ChatSessionEntity>> = cache.sessions(machine.id)

    suspend fun refreshSessions(machine: SavedMachine) {
        val c = connections.client(machine)
        val list = c.on(c.chat, "/api/enhanced-chat/sessions") { sessions(limit = 100) }.sessions
        cache.upsertSessions(list.map { it.toEntity(machine.id) })
        cache.pruneSessions(machine.id, list.map { it.sessionId }.ifEmpty { listOf("") })
    }

    suspend fun deleteSession(machine: SavedMachine, sessionId: String) {
        val c = connections.client(machine)
        c.on(c.chat, "/api/enhanced-chat/sessions/$sessionId") { deleteSession(sessionId) }
        cache.deleteSession(machine.id, sessionId)
        cache.clearMessages(machine.id, sessionId)
    }

    suspend fun cachedHistory(machine: SavedMachine, sessionId: String): List<HistoryMessageDto> =
        cache.messages(machine.id, sessionId).mapNotNull {
            runCatching { GxJson.decodeFromString(HistoryMessageDto.serializer(), it.json) }.getOrNull()
        }

    /** The last 100 messages from the server, cached for the next open. */
    suspend fun refreshHistory(machine: SavedMachine, sessionId: String): List<HistoryMessageDto> {
        val c = connections.client(machine)
        val messages = c.on(c.chat, "/api/enhanced-chat/$sessionId/history") { history(sessionId, 100) }.messages
        cache.clearMessages(machine.id, sessionId)
        cache.upsertMessages(messages.mapIndexed { i, m ->
            ChatMessageEntity(machine.id, sessionId, m.id, i, GxJson.encodeToString(HistoryMessageDto.serializer(), m))
        })
        return messages
    }

    fun client(machine: SavedMachine): GxClient = connections.client(machine)

    suspend fun forgetMachine(machineId: String) {
        cache.forgetMachineSessions(machineId)
        cache.forgetMachineMessages(machineId)
    }
}

private fun SessionDto.toEntity(machineId: String) = ChatSessionEntity(
    machineId, sessionId, preview, responsePreview, mode, messageCount, lastActivity, createdAt,
)

/** What indexing did to an uploaded chat document (utils/chatDocumentUpload.js:indexOutcome). */
enum class IndexOutcome { INDEXED, STORED, DEFERRED, FAILED, QUEUED }

/**
 * A document dropped into the chat, as utils/chatDocumentUpload.js handles it:
 * upload tagged with the session, wait up to 30 s for indexing, then the notice
 * text the chat sends on the person's behalf.
 */
object ChatDocuments {
    /** CHAT_DOCUMENT_TYPES in utils/chatDocumentUpload.js (images go as pictures). */
    val TYPES = mapOf(
        ".py" to "Python", ".js" to "JavaScript", ".jsx" to "React JSX", ".ts" to "TypeScript",
        ".tsx" to "TypeScript React", ".html" to "HTML", ".css" to "CSS", ".scss" to "SCSS", ".json" to "JSON",
        ".xml" to "XML", ".yaml" to "YAML", ".yml" to "YAML", ".toml" to "TOML", ".ini" to "INI Config",
        ".conf" to "Config", ".env" to "Environment", ".csv" to "CSV Data", ".xlsx" to "Excel", ".xls" to "Excel",
        ".pdf" to "PDF Document", ".docx" to "Word Document", ".txt" to "Text File", ".md" to "Markdown",
        ".rst" to "ReStructuredText", ".sql" to "SQL", ".sh" to "Shell Script", ".bat" to "Batch File",
        ".ps1" to "PowerShell", ".dockerfile" to "Dockerfile", ".gitignore" to "Git Ignore",
        ".gitattributes" to "Git Attributes",
    )
    const val MAX_BYTES = 100L * 1024 * 1024
    private val CODE = setOf(
        ".js", ".jsx", ".ts", ".tsx", ".py", ".java", ".cpp", ".c", ".h", ".hpp", ".cs", ".php", ".rb", ".go", ".rs",
        ".swift", ".kt", ".scala", ".sh", ".bash", ".sql", ".css", ".scss", ".sass", ".html", ".htm", ".xml", ".json",
        ".yaml", ".yml", ".vue", ".svelte", ".dart", ".r", ".lua",
    )

    fun extension(name: String) = "." + name.substringAfterLast('.', "").lowercase()

    /** The notice sent instead of an upload, or null when the file can go (chatDocumentRefusal). */
    fun refusal(name: String, size: Long, mime: String?): String? {
        if (size > MAX_BYTES) {
            return "**File Too Large**\n\n**File:** $name\n**Size:** ${"%.1f".format(size / 1024.0 / 1024.0)} MB\n**Limit:** 100 MB\n\n" +
                "Please select a smaller file or compress the file before uploading."
        }
        val ext = extension(name)
        if (TYPES[ext] == null && mime?.startsWith("text/") != true) {
            return "**Unsupported File Type**\n\n**File:** $name\n**Type:** $ext\n" +
                "**Supported Types:** ${TYPES.keys.joinToString(", ")}, images\n\nPlease select a supported file type."
        }
        return null
    }

    /** POST /api/docs/upload with the tags the web chat uses; returns the document id. */
    suspend fun upload(client: GxClient, sessionId: String, name: String, bytes: ByteArray, mime: String?): Int {
        val part = MultipartBody.Part.createFormData(
            "file", name, bytes.toRequestBody((mime ?: "application/octet-stream").toMediaTypeOrNull()),
        )
        val text = "text/plain".toMediaTypeOrNull()
        val res = client.on(client.chat, "/api/docs/upload") {
            upload(part, "chat-upload,file-upload,$sessionId".toRequestBody(text), "{}".toRequestBody(text))
        }
        return (res["document_id"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
            ?: throw GxError.Malformed(IllegalStateException("upload answered without document_id"))
    }

    /** [upload] streaming the file from [open] instead of holding it in memory; [progress] sees the bytes sent. */
    suspend fun uploadStream(client: GxClient, sessionId: String, name: String, mime: String?, length: Long?,
                             progress: com.guaardvark.mobile.net.TransferProgress?, open: () -> java.io.InputStream): Int {
        val part = MultipartBody.Part.createFormData(
            "file", name, com.guaardvark.mobile.net.StreamingBody((mime ?: "application/octet-stream").toMediaTypeOrNull(), length, progress, open),
        )
        val text = "text/plain".toMediaTypeOrNull()
        val res = client.on(client.chat, "/api/docs/upload") {
            upload(part, "chat-upload,file-upload,$sessionId".toRequestBody(text), "{}".toRequestBody(text))
        }
        return (res["document_id"] as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
            ?: throw GxError.Malformed(IllegalStateException("upload answered without document_id"))
    }

    /** Polls GET /api/docs/<id> once a second, 30 times, as waitForIndexing does. */
    suspend fun waitForIndexing(client: GxClient, id: Int): Pair<IndexOutcome, String?> {
        repeat(30) {
            runCatching { client.on(client.chat, "/api/docs/$id") { document(id) } }.getOrNull()?.let { doc ->
                val status = (doc["index_status"] as? JsonPrimitive)?.contentOrNull?.uppercase().orEmpty()
                val reason = (doc["error_message"] as? JsonPrimitive)?.contentOrNull
                when {
                    status == "INDEXED" -> return IndexOutcome.INDEXED to null
                    status == "STORED" || status == "STORED_TRUNCATED" -> return IndexOutcome.STORED to null
                    status == "ERROR" -> return IndexOutcome.FAILED to reason
                    status == "PENDING" && reason?.startsWith("Waiting for the vector store") == true -> return IndexOutcome.DEFERRED to reason
                }
            }
            delay(1_000)
        }
        return IndexOutcome.QUEUED to null
    }

    /** uploadNotice in utils/chatDocumentUpload.js (codegen mode is not offered in the app). */
    fun notice(name: String, size: Long, documentId: Int, outcome: IndexOutcome, reason: String?): String {
        val (status, now) = when (outcome) {
            IndexOutcome.INDEXED -> "Uploaded and indexed" to "It is available for search and context retrieval now."
            IndexOutcome.STORED -> "Uploaded; indexing queued" to "Its full text is available to this chat now; it becomes searchable once indexing finishes."
            IndexOutcome.DEFERRED -> "Uploaded; indexing queued${reason?.let { " ($it)" } ?: ""}" to "It becomes searchable once indexing runs."
            IndexOutcome.FAILED -> "Uploaded; indexing failed${reason?.let { " ($it)" } ?: ""}" to "It is not searchable until it is re-indexed from Files."
            IndexOutcome.QUEUED -> "Uploaded; indexing queued" to "It becomes searchable once indexing finishes."
        }
        val ext = name.substringAfterLast('.', "").lowercase()
        val kb = "%.1f".format(size / 1024.0)
        val readable = outcome == IndexOutcome.INDEXED || outcome == IndexOutcome.STORED
        return if (".$ext" in CODE) {
            "**Code File Uploaded Successfully**\n\n**File Details:**\n- **Name:** $name\n- **Type:** ${ext.uppercase()} (Code File)\n" +
                "- **Size:** $kb KB\n- **Document ID:** $documentId\n\n**Status:** $status\n$now\n\n" +
                if (readable) "You can ask questions about this code file and I'll analyze the complete content." else "Ask about the code once indexing has finished."
        } else {
            "**Document Uploaded Successfully**\n\n**File Details:**\n- **Name:** $name\n- **Type:** ${ext.uppercase()}\n" +
                "- **Size:** $kb KB\n- **Document ID:** $documentId\n\n**Status:** $status\n$now"
        }
    }
}
