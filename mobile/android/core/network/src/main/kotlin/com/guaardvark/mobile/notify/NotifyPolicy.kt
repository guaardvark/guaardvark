package com.guaardvark.mobile.notify

import com.guaardvark.mobile.net.JobDto
import kotlinx.serialization.Serializable

/** Which finished jobs the phone is told about (App settings). */
@Serializable
enum class JobAlerts { ALL, FAILURES_AND_LONG, NONE }

/** What quiet hours do to a notification that falls inside them. */
@Serializable
enum class QuietMode {
    /** Posted without sound or vibration; it is in the shade afterwards. */
    SILENT,
    /** Not posted at all. */
    SUPPRESS,
}

/** A job that ran at least this long is one the person walked away from, so its end is news under [JobAlerts.FAILURES_AND_LONG]. */
const val LONG_JOB_SECONDS = 5 * 60

/** How long [job] ran, in seconds: the machine's duration when it sent one, else finished minus started. */
fun jobSeconds(job: JobDto): Double? = job.durationS ?: run {
    val start = machineTimeMs(job.startedAt) ?: return@run null
    val end = machineTimeMs(job.finishedAt) ?: return@run null
    ((end - start) / 1000.0).takeIf { it >= 0 }
}

/**
 * Whether the end of [job] is notified under [level]. A job the person chose to follow
 * ([followed]) is notified unless notifications for jobs are off altogether.
 */
fun shouldNotifyJob(job: JobDto, failed: Boolean, level: JobAlerts, followed: Boolean = false): Boolean = when (level) {
    JobAlerts.NONE -> false
    JobAlerts.ALL -> true
    JobAlerts.FAILURES_AND_LONG -> followed || failed || (jobSeconds(job) ?: 0.0) >= LONG_JOB_SECONDS
}

/**
 * Whether [minuteOfDay] (0..1439) falls in quiet hours from [start] to [end], minutes after
 * midnight. A window that crosses midnight (22:00 to 07:00) wraps; start equal to end is empty.
 */
fun inQuietHours(minuteOfDay: Int, start: Int, end: Int): Boolean = when {
    start == end -> false
    start < end -> minuteOfDay in start until end
    else -> minuteOfDay >= start || minuteOfDay < end
}

/** Why a job failed, read from its error text, for a card or a notification to say in one sentence. */
sealed interface FailureCause {
    /** ComfyUI did not answer: not running, refused the connection, or not reachable. */
    data object ComfyUiNotRunning : FailureCause
    /** ComfyUI answered a render request (/prompt) with 400: it refused the workflow. */
    data object RenderRequestRefused : FailureCause
    /** The GPU had too little free memory. */
    data object OutOfGpuMemory : FailureCause
    /** No known cause: the error's first sentence, without addresses or paths. */
    data class Sentence(val text: String) : FailureCause
}

private val COMFY = Regex("""comfy|\b8188\b""", RegexOption.IGNORE_CASE)
private val UNREACHABLE = Regex(
    """not reachable|not running|connection refused|refused the connection|failed to establish|max retries exceeded|connectionerror|cannot connect|could not connect|unreachable""",
    RegexOption.IGNORE_CASE,
)
private val PROMPT_400 = Regex("""\b400\b.*?/prompt\b|/prompt\b.*?\b400\b|bad request.*?/prompt\b""", RegexOption.IGNORE_CASE)
private val OOM = Regex("""out of memory|\bOOM\b|CUDA error: out of memory|only \d+\s?MB free""", RegexOption.IGNORE_CASE)
private val URL = Regex("""https?://\S+""")
/** ": /api/…", ": guaardvark://…", ": C:\…": what follows is an address or path, not words. */
private val TRAILING_PATH = Regex("""[:\s]+(?:/[^\s/]|[a-z]+://|[A-Za-z]:\\)\S*.*$""")

/** Reads [error] (a job's error_message) into a [FailureCause]; null when there is no text. */
fun failureCause(error: String?): FailureCause? {
    val text = error?.trim()?.takeIf { it.isNotEmpty() } ?: return null
    if (PROMPT_400.containsMatchIn(text)) return FailureCause.RenderRequestRefused
    if (COMFY.containsMatchIn(text) && UNREACHABLE.containsMatchIn(text)) return FailureCause.ComfyUiNotRunning
    if (OOM.containsMatchIn(text)) return FailureCause.OutOfGpuMemory
    return FailureCause.Sentence(firstSentence(text))
}

/** The first sentence of [text], addresses and paths taken out, at most [max] characters. */
fun firstSentence(text: String, max: Int = 120): String {
    val line = text.lineSequence().first { it.isNotBlank() }.trim()
    // A sentence ends at ". ", "! " or "? "; a dot inside a file name or a number does not end one.
    val end = Regex("""[.!?](\s|$)""").find(line)?.range?.first?.plus(1) ?: line.length
    var s = line.substring(0, end).trim()
    s = TRAILING_PATH.replace(s, "").let { if (s.endsWith('.') && !it.endsWith('.')) "$it." else it }
    s = URL.replace(s, "").replace(Regex("""\s{2,}"""), " ").replace(Regex("""\s+([.,;:])"""), "$1").trim()
    if (s.isEmpty()) s = line
    return if (s.length <= max) s else s.take(max - 1).trimEnd() + "…"
}
