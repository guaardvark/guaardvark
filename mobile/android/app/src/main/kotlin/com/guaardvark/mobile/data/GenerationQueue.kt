package com.guaardvark.mobile.data

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.guaardvark.mobile.net.Delivery
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.RefusalParser
import com.guaardvark.mobile.net.deliveryOf
import dagger.hilt.EntryPoint
import dagger.hilt.InstallIn
import dagger.hilt.android.EntryPointAccessors
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.inject.Inject
import javax.inject.Singleton

/** The kinds that may wait for the machine: generation only. */
enum class QueuedKind { IMAGE, VIDEO, SONG }

/**
 * The only routes the queue sends to, and the kind each belongs to. They start a
 * generation and nothing else: no approval, no code, no kill switch, no voice
 * cloning (speech is not queued), so nothing here passes a gate the web UI asks
 * the person to answer.
 */
val QUEUEABLE_ROUTES: Map<String, QueuedKind> = mapOf(
    "/api/batch-image/generate/prompts" to QueuedKind.IMAGE,
    "/api/batch-video/generate/text" to QueuedKind.VIDEO,
    "/api/batch-video/generate/image" to QueuedKind.VIDEO,
    "/api/audio-foundry/generate/music" to QueuedKind.SONG,
)

/** How one send ended, for the row and for the worker. */
sealed interface SendResult {
    data class Sent(val id: String?) : SendResult
    /** The machine did not answer and nothing was sent; the row waits again. */
    data object StillAway : SendResult
    data class Unknown(val reason: String) : SendResult
    data class Failed(val reason: String) : SendResult
    /** Another sender holds the row, or it was cancelled. */
    data object Skipped : SendResult
}

/**
 * Image, Video and Song requests made while the machine is away, saved in Room
 * and sent by [QueueWorker] when the machine answers.
 *
 * Never sent twice: a row is claimed QUEUED to SENDING atomically before the
 * request goes out; a send whose outcome is unknown (the connection was made
 * but no answer came, or the app died mid-send and left the row SENDING)
 * becomes UNKNOWN and waits for the person to choose Send again or Discard.
 * The sending client does not retry on its own (retryOnConnectionFailure off).
 */
@Singleton
class GenerationQueue @Inject constructor(
    @ApplicationContext private val context: Context,
    private val dao: QueueDao,
    private val clientFor: QueueClients,
) {
    fun observe(machineId: String): Flow<List<QueuedGenerationEntity>> = dao.observe(machineId)

    suspend fun enqueue(machineId: String, route: String, body: JsonObject, summary: String, now: Long = System.currentTimeMillis()): QueuedGenerationEntity {
        val kind = QUEUEABLE_ROUTES[route] ?: throw IllegalArgumentException("$route is not a generation route")
        val row = QueuedGenerationEntity(
            id = UUID.randomUUID().toString(), machineId = machineId, kind = kind.name, route = route,
            body = body.toString(), summary = summary.take(SUMMARY_MAX), state = QueueState.QUEUED.name,
            createdAt = now, updatedAt = now, detail = null,
        )
        dao.upsert(row)
        schedule()
        return row
    }

    /** Cancel: only a row still waiting. A row being sent cannot be called back. */
    suspend fun cancel(id: String): Boolean {
        val ok = dao.transition(id, QueueState.QUEUED.name, QueueState.CANCELLED.name, System.currentTimeMillis(), null) == 1
        if (ok) dao.delete(id)
        return ok
    }

    /** The person's choice for an UNKNOWN row: send it again (it may run twice on the machine). */
    suspend fun sendAgain(id: String): Boolean {
        val ok = dao.transition(id, QueueState.UNKNOWN.name, QueueState.QUEUED.name, System.currentTimeMillis(), null) == 1
        if (ok) schedule()
        return ok
    }

    /** Discard an UNKNOWN, FAILED or SENT row from the list. */
    suspend fun dismiss(id: String) {
        val row = dao.get(id) ?: return
        if (row.queueState != QueueState.QUEUED && row.queueState != QueueState.SENDING) dao.delete(id)
    }

    /**
     * A row left SENDING belongs to a send that never finished (the app or the
     * worker died): its outcome is unknown. Called at the start of each worker run,
     * which is the only sender ([QueueWorker] is unique work).
     */
    suspend fun markInterrupted() {
        dao.all().filter { it.queueState == QueueState.SENDING }.forEach {
            dao.transition(it.id, QueueState.SENDING.name, QueueState.UNKNOWN.name, System.currentTimeMillis(), INTERRUPTED)
        }
    }

    /** Sends every waiting row whose machine answers; returns true when some still wait. */
    suspend fun sendWaiting(): Boolean {
        markInterrupted()
        var waiting = false
        val reachable = mutableMapOf<String, Boolean>()
        for (row in dao.all().filter { it.queueState == QueueState.QUEUED }) {
            val client = clientFor.client(row.machineId)
            if (client == null) {
                // The machine was forgotten; its rows go with it.
                dao.delete(row.id)
                continue
            }
            val up = reachable.getOrPut(row.machineId) { answers(client) }
            if (!up) {
                waiting = true
                continue
            }
            if (send(row, client) == SendResult.StillAway) {
                waiting = true
                reachable[row.machineId] = false
            }
        }
        return waiting
    }

    /** GET /api/version first, so a send is only tried when the machine is there. */
    private suspend fun answers(client: GxClient): Boolean = try {
        client.call("/api/version") { version() }
        true
    } catch (e: CancellationException) {
        throw e
    } catch (e: GxError) {
        false
    }

    /** Claims [row] and posts it once. */
    suspend fun send(row: QueuedGenerationEntity, client: GxClient): SendResult {
        val now = System.currentTimeMillis()
        if (dao.transition(row.id, QueueState.QUEUED.name, QueueState.SENDING.name, now, null) != 1) return SendResult.Skipped
        val result = post(client, row.route, row.body)
        val (state, detail) = when (result) {
            is SendResult.Sent -> QueueState.SENT to result.id
            SendResult.StillAway -> QueueState.QUEUED to null
            is SendResult.Unknown -> QueueState.UNKNOWN to result.reason
            is SendResult.Failed -> QueueState.FAILED to result.reason
            SendResult.Skipped -> QueueState.QUEUED to null
        }
        dao.transition(row.id, QueueState.SENDING.name, state.name, System.currentTimeMillis(), detail)
        return result
    }

    private suspend fun post(client: GxClient, route: String, body: String): SendResult = withContext(Dispatchers.IO) {
        val url = client.address.apiBase.resolve(route.removePrefix("/")) ?: return@withContext SendResult.Failed("bad route")
        val http = client.http.newBuilder().retryOnConnectionFailure(false).build()
        val req = Request.Builder().url(url).post(body.toRequestBody("application/json".toMediaType())).build()
        try {
            http.newCall(req).execute().use { r ->
                val text = r.body.string()
                if (r.isSuccessful) SendResult.Sent(startedId(text))
                else SendResult.Failed(RefusalParser.parse(r.code, text, route).message ?: "${r.code}")
            }
        } catch (e: CancellationException) {
            throw e
        } catch (t: Throwable) {
            when (deliveryOf(t)) {
                Delivery.NOT_SENT -> SendResult.StillAway
                Delivery.UNKNOWN -> SendResult.Unknown(t.message ?: t.javaClass.simpleName)
            }
        }
    }

    fun schedule() = QueueWorker.schedule(context)

    companion object {
        const val SUMMARY_MAX = 120
        const val INTERRUPTED = "interrupted"

        /** batch_id (batch image and video, inside "data") or job_id (audio foundry). */
        fun startedId(body: String): String? = runCatching {
            val o = com.guaardvark.mobile.net.GxJson.parseToJsonElement(body).jsonObject
            val data = o["data"] as? JsonObject
            listOf(data?.get("batch_id"), o["batch_id"], o["job_id"]).firstNotNullOfOrNull { (it as? JsonPrimitive)?.contentOrNull }
        }.getOrNull()
    }
}

/** The client for a saved machine, or null when it is no longer saved. */
fun interface QueueClients {
    suspend fun client(machineId: String): GxClient?
}

@Singleton
class SavedMachineClients @Inject constructor(private val store: MachineStore, private val connections: Connections) : QueueClients {
    override suspend fun client(machineId: String): GxClient? = store.get(machineId)?.let { connections.client(it) }
}

@EntryPoint
@InstallIn(SingletonComponent::class)
interface QueueEntryPoint {
    fun queue(): GenerationQueue
}

/**
 * Sends the queue when the phone has a network. A run that finds a machine away
 * retries with backoff, quietly: no notification, no error.
 */
class QueueWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val queue = EntryPointAccessors.fromApplication(applicationContext, QueueEntryPoint::class.java).queue()
        return if (queue.sendWaiting()) Result.retry() else Result.success()
    }

    companion object {
        const val NAME = "gx-generation-queue"

        fun schedule(context: Context) {
            val req = OneTimeWorkRequestBuilder<QueueWorker>()
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES)
                .build()
            // Unique and appended: runs follow one another, so there is only ever one sender.
            runCatching { WorkManager.getInstance(context).enqueueUniqueWork(NAME, ExistingWorkPolicy.APPEND_OR_REPLACE, req) }
        }
    }
}
