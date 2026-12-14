package com.guaardvark.mobile.data

import javax.inject.Inject
import javax.inject.Singleton

/**
 * Everything the phone keeps about one machine, removed together when the
 * person forgets it: the key, the client and its cookie, the last probe, saved
 * chats, saved lists, queued generations, dismissed jobs, and cached pictures,
 * clips and downloads.
 */
@Singleton
class MachineData @Inject constructor(
    private val secrets: SecretStore,
    private val connections: Connections,
    private val statusDao: MachineStatusDao,
    private val chats: ChatRepository,
    private val lists: SavedLists,
    private val queue: QueueDao,
    private val caches: MediaCaches,
    private val dismissed: DismissedJobs,
) {
    suspend fun forget(machineId: String) {
        secrets.removeApiKey(machineId)
        connections.forget(machineId)
        statusDao.delete(machineId)
        chats.forgetMachine(machineId)
        lists.forget(machineId)
        queue.forget(machineId)
        caches.forget(machineId)
        dismissed.forget(machineId)
    }
}
