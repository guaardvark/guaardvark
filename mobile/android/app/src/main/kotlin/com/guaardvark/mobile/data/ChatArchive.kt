package com.guaardvark.mobile.data

import android.content.Context
import androidx.core.content.edit
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import javax.inject.Inject
import javax.inject.Singleton

/**
 * The chats this phone has archived, per machine. The machine has no archive of its own, so an
 * archived chat is only out of this phone's main list: it stays on the machine, in the web UI and
 * in this phone's Archived list, and comes back with Unarchive.
 */
@Singleton
class ChatArchive @Inject constructor(@ApplicationContext context: Context) {
    private val prefs = context.getSharedPreferences("chat_archive", Context.MODE_PRIVATE)
    private val changed = MutableStateFlow(0)

    fun archived(machineId: String): Flow<Set<String>> = changed.map { read(machineId) }

    fun set(machineId: String, sessionIds: Collection<String>, archived: Boolean) {
        val now = read(machineId)
        prefs.edit { putStringSet(machineId, if (archived) now + sessionIds else now - sessionIds.toSet()) }
        changed.update { it + 1 }
    }

    /** A chat deleted on the machine leaves the archive too. */
    fun forget(machineId: String, sessionIds: Collection<String>) = set(machineId, sessionIds, archived = false)

    private fun read(machineId: String): Set<String> = prefs.getStringSet(machineId, emptySet()).orEmpty().toSet()
}
