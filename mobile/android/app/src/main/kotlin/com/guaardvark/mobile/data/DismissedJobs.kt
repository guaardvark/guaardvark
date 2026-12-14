package com.guaardvark.mobile.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.guaardvark.mobile.net.GxJson
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import javax.inject.Inject
import javax.inject.Singleton

private val Context.dismissedStore: DataStore<Preferences> by preferencesDataStore(name = "gx_dismissed_jobs")

/**
 * Jobs the person dismissed from the jobs list, per machine. The machine has no route that
 * hides one job (DELETE /api/jobs/history clears a whole kind's history, and the Recent list
 * is not read from that table), so a dismissed job is hidden on this phone only; the web UI
 * still lists it.
 */
@Singleton
class DismissedJobs @Inject constructor(@ApplicationContext private val context: Context) {
    private val serializer = ListSerializer(String.serializer())
    private fun key(machineId: String) = stringPreferencesKey("dismissed_$machineId")

    fun ids(machineId: String): Flow<Set<String>> = context.dismissedStore.data.map { p -> read(p, machineId).toSet() }

    suspend fun dismiss(machineId: String, ids: Collection<String>) = change(machineId) { it.filterNot { id -> id in ids } + ids }

    suspend fun restore(machineId: String, ids: Collection<String>) = change(machineId) { it.filterNot { id -> id in ids } }

    suspend fun forget(machineId: String) {
        context.dismissedStore.edit { it.remove(key(machineId)) }
    }

    private suspend fun change(machineId: String, transform: (List<String>) -> List<String>) {
        context.dismissedStore.edit { p ->
            // The lists show the newest few hundred jobs, so ids older than the newest MAX are long out of view.
            p[key(machineId)] = GxJson.encodeToString(serializer, transform(read(p, machineId)).takeLast(MAX))
        }
    }

    private fun read(p: Preferences, machineId: String): List<String> =
        p[key(machineId)]?.let { runCatching { GxJson.decodeFromString(serializer, it) }.getOrNull() } ?: emptyList()

    private companion object {
        const val MAX = 2000
    }
}
