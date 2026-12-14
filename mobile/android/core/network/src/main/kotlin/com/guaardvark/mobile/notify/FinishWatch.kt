package com.guaardvark.mobile.notify

import com.guaardvark.mobile.jobs.JobKinds
import com.guaardvark.mobile.jobs.notifiesOnFinish
import com.guaardvark.mobile.net.JobDto

/**
 * Decides which job:event is a finish to notify while the app is open. The machine sends a
 * job's whole state on every save, so a batch that finished minutes ago can send "completed"
 * again (a rename, a result edit, a late registration). Only a change this watch saw happen
 * counts: the same job id was open when last known and is completed or failed now.
 *
 * What is known comes from the events heard and from the machine's list read at each
 * (re)connect ([beginSeed], [seed]), so a job that ended while the app was away or the
 * socket was down is recorded as ended instead of being taken for open. The background
 * poll reports those.
 */
class FinishWatch {
    private val known = HashMap<String, String>()
    private val heardWhileSeeding = HashSet<String>()

    @Synchronized fun reset() {
        known.clear()
        heardWhileSeeding.clear()
    }

    /** Call before reading the machine's list; events heard until [seed] are newer than that list. */
    @Synchronized fun beginSeed() = heardWhileSeeding.clear()

    /** Records the machine's list as the known state, except for jobs an event updated meanwhile. */
    @Synchronized fun seed(rows: List<JobDto>) {
        for (j in rows) if (j.id !in heardWhileSeeding) known[j.id] = j.status
        heardWhileSeeding.clear()
    }

    /** Records [job]'s status; true when this is the finish of a job last known open. */
    @Synchronized fun onEvent(job: JobDto): Boolean {
        heardWhileSeeding += job.id
        val before = known.put(job.id, job.status)
        return before != null && before !in JobKinds.TERMINAL &&
            (job.status == "completed" || job.status == "failed") && notifiesOnFinish(job)
    }
}
