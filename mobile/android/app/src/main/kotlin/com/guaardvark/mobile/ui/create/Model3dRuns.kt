package com.guaardvark.mobile.ui.create

import android.content.Context
import com.guaardvark.mobile.net.CastSampleRef
import com.guaardvark.mobile.net.ToolJobDto
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import org.json.JSONObject
import javax.inject.Inject
import javax.inject.Singleton

/** The run was sent and no answer came back: the machine may be making the model all the same. */
class OutcomeUnknown(cause: Throwable) : Exception(cause)

/**
 * The 3D runs this phone sent, one per machine. They belong to the app and not to the page: leaving
 * the page while a picture is being sent, or closing the app while the machine works, keeps the run
 * and its picture. Main thread only.
 */
@Singleton
class Model3dRuns @Inject constructor(@ApplicationContext context: Context) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val prefs = context.getSharedPreferences("image_to_3d", Context.MODE_PRIVATE)
    private val sending = mutableMapOf<String, Deferred<ToolJobDto>>()

    /** [newest]: the newest model when the run began, which tells a run that finished unseen from one that was lost. */
    data class Kept(val jobId: String, val picture: Picture3d?, val newest: String?)

    fun kept(machine: String): Kept? = prefs.getString("run:$machine", null)?.let { text ->
        runCatching {
            val j = JSONObject(text)
            Kept(j.getString("job"), j.optJSONObject("picture")?.let(::picture), j.optString("newest").ifEmpty { null })
        }.getOrNull()
    }

    fun forget(machine: String) = prefs.edit().remove("run:$machine").apply()

    /** The jobs giving figures moves, by the figure's stem. */
    fun keptMoves(machine: String): Map<String, String> =
        prefs.getStringSet("moves:$machine", null).orEmpty().mapNotNull { it.split(' ').takeIf { p -> p.size == 2 }?.let { p -> p[0] to p[1] } }.toMap()

    fun keepMoves(machine: String, stem: String, job: String) = putMoves(machine, keptMoves(machine) + (stem to job))

    fun forgetMoves(machine: String, stem: String) = putMoves(machine, keptMoves(machine) - stem)

    private fun putMoves(machine: String, jobs: Map<String, String>) =
        prefs.edit().putStringSet("moves:$machine", jobs.map { "${it.key} ${it.value}" }.toSet()).apply()

    /** A picture still on its way to [machine], sent before this page was opened. */
    fun inFlight(machine: String): Deferred<ToolJobDto>? = sending[machine]?.takeIf { it.isActive }

    /** Runs [post] to its end whoever is watching. [picture] is asked afterwards, when it knows where the machine stored a photo. */
    fun send(machine: String, newest: String?, picture: () -> Picture3d, post: suspend () -> ToolJobDto): Deferred<ToolJobDto> =
        scope.async {
            post().also { job ->
                val j = JSONObject().put("job", job.jobId).put("picture", json(picture()))
                newest?.let { j.put("newest", it) }
                prefs.edit().putString("run:$machine", j.toString()).apply()
            }
        }.also { sending[machine] = it }

    private fun json(p: Picture3d) = JSONObject().put("name", p.name).apply {
        p.documentId?.let { put("document", it) }
        p.storedAt?.let { put("storedAt", it) }
        p.cast?.let { put("subject", it.subjectId); put("sample", it.sampleId) }
    }

    private fun picture(j: JSONObject) = Picture3d(
        j.optString("name"),
        documentId = if (j.has("document")) j.getInt("document") else null,
        storedAt = j.optString("storedAt").ifEmpty { null },
        cast = if (j.has("subject")) CastSampleRef(j.getInt("subject"), j.getInt("sample")) else null,
    )
}
