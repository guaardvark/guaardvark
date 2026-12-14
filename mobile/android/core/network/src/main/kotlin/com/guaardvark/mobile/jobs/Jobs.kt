package com.guaardvark.mobile.jobs

import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.JobDto
import com.guaardvark.mobile.net.ProgressEventDto
import com.guaardvark.mobile.net.asText
import com.guaardvark.mobile.notify.machineTimeMs
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull

/** Job kinds and how the web UI groups them (frontend/src/api/jobsService.js). */
object JobKinds {
    /** JOB_KINDS_FOR_JOBS_PAGE: the Jobs page (/tasks). */
    val JOBS_PAGE = listOf("task", "batch_csv", "video_gen", "music_video", "video_render", "image_batch")

    /** JOB_KINDS_FOR_ACTIVITY_PAGE: the Activity page (/activity). */
    val ACTIVITY_PAGE = listOf("training", "self_improvement", "experiment", "demo", "outreach", "website", "unified", "publish", "production", "lora_train")

    /** JOB_STATUSES */
    val STATUSES = listOf("pending", "running", "paused", "completed", "failed", "cancelled")

    val TERMINAL = setOf("completed", "failed", "cancelled")
}

/** Newest first by when the job finished or started; a job with neither has only just been queued, so it leads. */
fun sortJobsNewestFirst(rows: List<JobDto>): List<JobDto> =
    rows.sortedByDescending { machineTimeMs(it.finishedAt ?: it.startedAt) ?: Long.MAX_VALUE }

/**
 * Folds a job:event into a list as JobsList.jsx does: replace by id, newest first. An event for
 * an open job that carries no progress keeps the progress already shown; nothing is made up.
 */
fun upsertJob(rows: List<JobDto>, job: JobDto): List<JobDto> {
    val old = rows.firstOrNull { it.id == job.id }
    val merged = if (job.progress == null && old?.progress != null && job.status !in JobKinds.TERMINAL) job.copy(progress = old.progress) else job
    return sortJobsNewestFirst(rows.filterNot { it.id == job.id } + merged)
}

/**
 * Whether a job's end is news of its own. A sub-job (parent_id set, or a video_render carrying
 * one clip's render for a video_gen batch) ends while its parent goes on; the parent's end is
 * the one to report.
 */
fun notifiesOnFinish(job: JobDto): Boolean = job.parentId == null && job.kind != "video_render" && !isGpuClaimStandIn(job)

/**
 * A stand-in row a GPU claim opens so the work holding the card is never invisible
 * (backend/services/footer_jobs.py ensure(fallback=True)). A video_render carries the mark
 * as metadata.fallback; a claim for other work (an image, an upscale, training) becomes a
 * "unified" job, whose mark is in metadata.additional_data.fallback
 * (backend/services/job_registry.py). It reports no progress, and its end is the claim's
 * release, not the end of a job.
 */
fun isGpuClaimStandIn(job: JobDto): Boolean {
    val meta = job.metadata ?: return false
    val nested = (meta["additional_data"] as? kotlinx.serialization.json.JsonObject)?.get("fallback")
    return listOf(meta["fallback"], nested).any { (it as? JsonPrimitive)?.booleanOrNull == true }
}

/** progressFooterModel.js WORK_KINDS: kinds that name the same work. A batch reports as video_gen, its GPU claim's stand-in as video_render. */
private fun workKind(kind: String): String = when (kind) {
    "video_gen", "video_render" -> "video"
    else -> kind
}

/**
 * The rows to show, as progressFooterModel.js buildFooterEntries decides for its entries: an open
 * stand-in shows only while no other open row reports the same kind of work (a video batch's own
 * video_gen beside the stand-in its GPU claim opened would be that work listed twice); beside
 * unrelated work it is the only sign of its job, so it stays. A finished stand-in never shows.
 */
fun hideGpuClaimStandIns(rows: List<JobDto>): List<JobDto> {
    if (rows.none(::isGpuClaimStandIn)) return rows
    val reported = rows.filter { it.status !in JobKinds.TERMINAL && !isGpuClaimStandIn(it) }.mapTo(HashSet()) { workKind(it.kind) }
    return rows.filterNot { isGpuClaimStandIn(it) && (it.status in JobKinds.TERMINAL || workKind(it.kind) in reported) }
}

/** Whether "Follow in the background" is offered: an open job that reports for itself. */
fun canFollow(job: JobDto): Boolean = job.status !in JobKinds.TERMINAL && !isGpuClaimStandIn(job)

/** Why a line waits for the card: another job holds it, or the machine gave some other reason. */
enum class GpuWait { HELD, WAITING }

/**
 * One line of the progress strip above the jobs list. [title] is a video batch's label when the
 * line is that batch's, or the name the work gave itself ("3D model"); without one the screen
 * names the line by its [type]. [count] is how many open jobs share this exact line.
 */
data class StripLine(
    val key: String,
    val type: String,
    val title: String?,
    val message: String?,
    val progress: Double?,
    val gpu: GpuWait? = null,
    val starting: Boolean = false,
    val count: Int = 1,
)

/** A progress message as a person reads it: the work's own name, and what it is doing without the machine's ids. */
data class PlainProgress(val title: String?, val message: String?, val gpu: GpuWait? = null, val starting: Boolean = false)

// unified_progress_system.create_process: "Starting <process_type>..." and the description in brackets.
private val STARTING = Regex("""^Starting [a-z_]+\.\.\.(?: \((.+)\))?$""", RegexOption.DOT_MATCHES_ALL)
// tool_jobs.note_gpu_wait: "<title>: waiting for the GPU. <reason>".
private val GPU_WAIT = Regex("""^(?:(.+?): )?waiting for the GPU\.?\s*(.*)$""", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL))
// job_operation_gate's GpuBusyError text names the holder by its slot: "GPU is held by video_render:image_to_3d_70cf6532".
private val GPU_HELD = Regex("""\b(?:held|locked) by\b""", RegexOption.IGNORE_CASE)
private val INTERNAL_ID = Regex("""\b[a-z][a-z0-9_]*:[A-Za-z0-9_\-]{4,}""")

/** A name the work gave itself, short enough to be one: "3D model", "Song"; a prompt or a sentence is not. */
private fun asTitle(text: String?): String? = text?.trim()?.takeIf { it.isNotEmpty() && it.length <= 40 && ':' !in it }

/**
 * Reads a job_progress message (or a unified job's label) as [PlainProgress]: the start line becomes
 * "starting" under the description it carries, a wait for the card becomes [GpuWait] without the
 * holder's id, and the work's own name moves to [PlainProgress.title]. [gpuWaitReason] is the
 * producer's additional_data.gpu_wait_reason, which the web footer reads the same way.
 */
fun plainProgress(message: String?, gpuWaitReason: String? = null): PlainProgress {
    val text = message?.trim().orEmpty()
    STARTING.matchEntire(text)?.let { m ->
        val desc = m.groupValues[1].trim().ifEmpty { null }
        val title = asTitle(desc)
        return PlainProgress(title, if (title == null) desc else null, gpuFrom(gpuWaitReason), starting = true)
    }
    GPU_WAIT.matchEntire(text)?.let { m ->
        val reason = m.groupValues[2].trim().ifEmpty { gpuWaitReason.orEmpty() }
        val gpu = if (GPU_HELD.containsMatchIn(reason)) GpuWait.HELD else GpuWait.WAITING
        return PlainProgress(asTitle(m.groupValues[1]), if (gpu == GpuWait.WAITING) plainReason(reason) else null, gpu)
    }
    if (GPU_HELD.containsMatchIn(text)) return PlainProgress(null, null, GpuWait.HELD)
    val gpu = gpuFrom(gpuWaitReason)
    val shown = when (gpu) {
        null -> text.ifEmpty { null }
        GpuWait.HELD -> null
        GpuWait.WAITING -> gpuWaitReason?.let(::plainReason)
    }
    return PlainProgress(null, shown, gpu)
}

private fun gpuFrom(reason: String?): GpuWait? = when {
    reason.isNullOrBlank() -> null
    reason.trim().startsWith("waiting for the system", ignoreCase = true) -> null
    GPU_HELD.containsMatchIn(reason) -> GpuWait.HELD
    else -> GpuWait.WAITING
}

/** A wait reason worth showing as it is; one that names a slot or job id says nothing a person can use. */
private fun plainReason(reason: String): String? = reason.trim().removeSuffix(".").takeIf { it.isNotEmpty() && !INTERNAL_ID.containsMatchIn(it) }

/**
 * The progress strip, as progressFooterModel.js buildFooterEntries builds the web footer: each open
 * video batch from [jobs] is one line under its own label, and a clip's video_render steps fold into
 * their batch (matched by batch_id, or by the batch's current_item as the process id), giving the
 * batch line the render's message and progress, spread over the batch's clips. A GPU claim's
 * stand-in shows only while no other line reports the same kind of work.
 */
fun progressStrip(running: Collection<ProgressEventDto>, jobs: List<JobDto>): List<StripLine> {
    fun metaText(j: JobDto, k: String) = (j.metadata?.get(k) as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull
    fun metaInt(j: JobDto, k: String) = (j.metadata?.get(k) as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull?.toInt() ?: 0
    data class Entry(var line: StripLine, val standIn: Boolean)
    val entries = mutableListOf<Entry>()
    val byBatch = HashMap<String, Int>()
    val byItem = HashMap<String, Int>()
    for (j in jobs) {
        if (j.kind != "video_gen" || j.status in JobKinds.TERMINAL) continue
        val i = entries.size
        entries += Entry(StripLine(j.id, "video_gen", j.title, null, j.progress), false)
        (metaText(j, "batch_id") ?: j.nativeId.asText())?.let { byBatch[it] = i }
        metaText(j, "current_item")?.let { byItem[it] = i }
    }
    for (p in running) {
        if (p.status in TERMINAL_PROCESS_STATUSES) continue
        val type = p.processType ?: "processing"
        val batchAt = if (type == "video_render" && !p.standIn) (p.batchKey?.let { byBatch[it] } ?: byItem[p.jobId]) else null
        if (batchAt != null) {
            val batch = jobs.first { it.id == entries[batchAt].line.key }
            val total = metaInt(batch, "total_videos")
            val done = metaInt(batch, "completed_videos") + metaInt(batch, "failed_videos")
            val step = p.progress?.coerceIn(0.0, 100.0)
            val progress = step?.let { if (total > 1) (done + it / 100) / total * 100 else it } ?: entries[batchAt].line.progress
            entries[batchAt].line = entries[batchAt].line.copy(message = p.message ?: entries[batchAt].line.message, progress = progress)
            continue
        }
        val plain = plainProgress(p.message, p.gpuWaitReason)
        // A start line or a wait has no progress yet; a 0% bar would read as stuck.
        val progress = if (p.standIn || plain.gpu != null || plain.starting) null else p.progress
        entries += Entry(StripLine(p.jobId, type, plain.title, plain.message, progress, plain.gpu, plain.starting), p.standIn)
    }
    val reported = entries.filterNot { it.standIn }.mapTo(HashSet()) { workKind(it.line.type) }
    val shown = entries.filterNot { it.standIn && workKind(it.line.type) in reported }.map { it.line }
    // Jobs saying exactly the same thing (three 3D models waiting for the card) are one line that counts them.
    val merged = shown.groupBy { it.copy(key = "") }.map { (_, same) -> same.first().copy(count = same.size) }
    // Work under way first, then what waits for the card, as the web footer orders them.
    return merged.sortedBy { it.gpu != null }
}

/** The metadata a person reads in a job's detail, from the keys each kind's adapter writes (backend/services/job_registry.py). */
data class JobFacts(
    val model: String? = null,
    val done: Int? = null,
    val total: Int? = null,
    val failed: Int? = null,
    val stage: String? = null,
    val queuePosition: Int? = null,
    val waitReason: String? = null,
)

fun jobFacts(job: JobDto): JobFacts {
    val m = job.metadata ?: return JobFacts()
    fun text(k: String) = (m[k] as? JsonPrimitive)?.takeIf { it.isString }?.contentOrNull?.takeIf { it.isNotBlank() }
    fun int(k: String) = (m[k] as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull?.toInt()
    fun flag(k: String) = (m[k] as? JsonPrimitive)?.booleanOrNull == true
    val total = int("total_videos") ?: int("total_images") ?: int("clip_count")
    val open = job.status !in JobKinds.TERMINAL
    return JobFacts(
        model = text("model"),
        done = int("completed_videos") ?: int("completed_images") ?: int("clips_done"),
        total = total?.takeIf { it > 0 },
        failed = (int("failed_videos") ?: int("failed_images"))?.takeIf { it > 0 },
        stage = (text("stage") ?: text("current_stage"))?.takeIf { open },
        // The batch keeps its last place in line after it starts; it only means something while it waits.
        queuePosition = int("queue_position")?.takeIf { job.status == "pending" && !flag("is_running") },
        waitReason = text("gpu_wait_reason")?.takeIf { open },
    )
}

/** The rows JobsList shows: status chips and the free-text search over label, kind and status. */
fun filterJobs(rows: List<JobDto>, statuses: Set<String>, search: String): List<JobDto> {
    val q = search.trim().lowercase()
    return rows.filter { j ->
        (statuses.isEmpty() || j.status in statuses) &&
            (q.isEmpty() || "${j.label} ${j.kind} ${j.status}".lowercase().contains(q))
    }
}

/** The web UI offers Retry for a video batch that ended in error or was cancelled (VideoGeneratorPage). */
fun canRetry(job: JobDto): Boolean = job.kind == "video_gen" && job.status in setOf("failed", "cancelled") && job.nativeId.asText() != null

/** Parses a job:event payload; null for a payload without an id (UnifiedProgressContext drops those). */
fun parseJobEvent(json: String): JobDto? = runCatching { GxJson.decodeFromString(JobDto.serializer(), json) }.getOrNull()

/** Parses a job_progress payload (the progress footer's legacy feed). */
fun parseProgressEvent(json: String): ProgressEventDto? = runCatching { GxJson.decodeFromString(ProgressEventDto.serializer(), json) }.getOrNull()

/** progressFooterModel.js TERMINAL_PROCESS_STATUSES */
val TERMINAL_PROCESS_STATUSES = setOf("complete", "end", "error", "cancelled")

/** The running processes the footer shows: the latest event per job, finished ones dropped. */
fun applyProgress(running: Map<String, ProgressEventDto>, e: ProgressEventDto): Map<String, ProgressEventDto> =
    if (e.status in TERMINAL_PROCESS_STATUSES) running - e.jobId else running + (e.jobId to e)
