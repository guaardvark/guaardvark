package com.guaardvark.mobile.notify

import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.notifiesOnFinish
import com.guaardvark.mobile.net.AgentResultDto
import com.guaardvark.mobile.net.JobDto
import kotlinx.serialization.Serializable
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId

/** What the background poll remembers about one machine between runs. No secrets, no content. */
@Serializable
data class MachineWatch(
    /** Last status seen per job id; terminal jobs are kept until they age out. */
    val jobs: Map<String, String> = emptyMap(),
    val approvalsWaiting: Int? = null,
    /** Ids of the voice team's approvals already told about. */
    val voiceApprovals: Set<String> = emptySet(),
    val agentRunKey: String? = null,
    val lastReachableAt: Long? = null,
    val unreachableSince: Long? = null,
    /** Polling stopped because the machine was unreachable for [STOP_AFTER_MS]; a successful contact resumes it. */
    val paused: Boolean = false,
)

/** One poll's findings. Null lists mean "could not read" (refused or failed), not "empty". */
data class Observation(
    val now: Long,
    val onHomeNetwork: Boolean,
    val reachable: Boolean,
    val jobs: List<JobDto>? = null,
    val approvalsWaiting: Int? = null,
    val agent: AgentResultDto? = null,
    /** The voice team's waiting approvals: id to the milliseconds each still has. */
    val voiceApprovals: Map<String, Long>? = null,
)

sealed interface NotificationRequest {
    data class JobDone(val job: JobDto) : NotificationRequest
    data class JobFailed(val job: JobDto) : NotificationRequest
    data class ApprovalsWaiting(val count: Int, val added: Int) : NotificationRequest
    /** An assistant on the voice team waits for a fingerprint; the last of its requests lapses in [timeLeftMs]. */
    data class VoiceTeamWaiting(val timeLeftMs: Long) : NotificationRequest
    data class AgentProblem(val reason: String?) : NotificationRequest
    /** Sent once when polling stops for a machine that stopped answering. */
    data class StoppedChecking(val unreachableSinceMs: Long) : NotificationRequest
}

/** A machine unreachable this long while the phone is on a home network stops being polled. */
const val STOP_AFTER_MS = 6L * 60 * 60 * 1000
private const val MAX_TRACKED_JOBS = 300

/**
 * Decides what to notify from one poll. Away from a home network nothing changes and
 * nothing is sent (the machine cannot be reached from there). The first contact only
 * records what it saw, so installing or resuming does not flood the shade.
 */
fun plan(prev: MachineWatch, obs: Observation): Pair<MachineWatch, List<NotificationRequest>> {
    if (!obs.onHomeNetwork) return prev to emptyList()
    if (!obs.reachable) {
        val since = prev.unreachableSince ?: obs.now
        if (!prev.paused && obs.now - since >= STOP_AFTER_MS) {
            return prev.copy(unreachableSince = since, paused = true) to listOf(NotificationRequest.StoppedChecking(since))
        }
        return prev.copy(unreachableSince = since) to emptyList()
    }
    val out = mutableListOf<NotificationRequest>()
    val firstContact = prev.lastReachableAt == null
    var jobs = prev.jobs
    obs.jobs?.let { list ->
        val next = prev.jobs.toMutableMap()
        for (j in list) {
            val before = prev.jobs[j.id]
            val terminal = j.status in JobKinds.TERMINAL
            val wasOpen = before != null && before !in JobKinds.TERMINAL
            val finishedSinceLastLook = before == null && !firstContact && terminal &&
                (machineTimeMs(j.finishedAt) ?: 0L) > (prev.lastReachableAt ?: Long.MAX_VALUE)
            if (terminal && notifiesOnFinish(j) && (wasOpen || finishedSinceLastLook)) {
                when (j.status) {
                    "completed" -> out += NotificationRequest.JobDone(j)
                    "failed" -> out += NotificationRequest.JobFailed(j)
                }
            }
            next[j.id] = j.status
        }
        jobs = if (next.size > MAX_TRACKED_JOBS) {
            val open = next.filterValues { it !in JobKinds.TERMINAL }
            val keepTerminal = next.filterValues { it in JobKinds.TERMINAL }.entries.toList()
                .takeLast((MAX_TRACKED_JOBS - open.size).coerceAtLeast(0))
            open + keepTerminal.associate { it.key to it.value }
        } else next
    }
    var approvals = prev.approvalsWaiting
    obs.approvalsWaiting?.let { count ->
        val before = prev.approvalsWaiting
        if (before != null && count > before) out += NotificationRequest.ApprovalsWaiting(count, count - before)
        approvals = count
    }
    // A request lapses within minutes, so one seen on the first contact is news too.
    var voice = prev.voiceApprovals
    obs.voiceApprovals?.let { seen ->
        val open = seen.filterValues { it > 0 }
        if (open.keys.any { it !in prev.voiceApprovals }) out += NotificationRequest.VoiceTeamWaiting(open.values.max())
        voice = seen.keys
    }
    var agentKey = prev.agentRunKey
    obs.agent?.let { r ->
        val key = r.runId ?: "${r.reason}|${r.steps}|${r.time}"
        if (prev.agentRunKey != null && key != prev.agentRunKey && !r.success) out += NotificationRequest.AgentProblem(r.reason)
        agentKey = key
    }
    return MachineWatch(jobs, approvals, voice, agentKey, obs.now, null, false) to out
}

/**
 * A machine timestamp as epoch milliseconds. Current machines send ISO 8601 with an offset
 * ("…-05:00", "…+00:00", "…Z"); older ones send naive wall-clock time from the machine's
 * datetime.now(), which is read in [zone] (the phone's own zone: the machine is on the same
 * home network, so normally in the same zone). Null when the text cannot be read.
 */
fun machineTimeMs(iso: String?, zone: ZoneId = ZoneId.systemDefault()): Long? {
    if (iso.isNullOrBlank()) return null
    // Python's str(datetime) puts a space where isoformat() puts the T.
    val text = iso.trim().let { if (it.length > 10 && it[10] == ' ') it.replaceRange(10, 11, "T") else it }
    return runCatching { OffsetDateTime.parse(text).toInstant().toEpochMilli() }.getOrNull()
        ?: runCatching { LocalDateTime.parse(text).atZone(zone).toInstant().toEpochMilli() }.getOrNull()
}
