package com.guaardvark.mobile.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.guaardvark.mobile.net.GxJson
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.notify.JobAlerts
import com.guaardvark.mobile.notify.QuietMode
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import java.util.UUID
import javax.inject.Inject
import javax.inject.Singleton

/**
 * A machine the user saved. [addresses] is a list tried in order; this version
 * stores one home-network address, and later routes are added to the same list.
 * No secret is stored here: the API key lives in [SecretStore].
 *
 * A [paired] machine was added by scanning its QR code. Its addresses are those of the
 * machine's Remote Access service (home network first, Tailscale last), and the key
 * saved for it is this phone's own token there, not the machine's API key.
 */
@Serializable
data class SavedMachine(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val addresses: List<MachineAddress>,
    val paired: Boolean = false,
    /** For a paired machine: fingerprint of the certificate its home-network addresses show. Not a secret. */
    val pin: String? = null,
) {
    /** The Tailscale address of a paired machine, when it has one. */
    val remote: MachineAddress? get() = if (paired) addresses.firstOrNull { PairingInvite.isTailnetName(it.host) } else null

    /**
     * True for a pairing made before home-network connections were encrypted: its addresses are
     * plain http, which the machine no longer answers. The way forward is a new scan; the pin is
     * only ever taken from the QR code on the machine's screen, never from the network.
     */
    val needsNewScan: Boolean get() = paired && addresses.any { !it.https || (pin == null && !PairingInvite.isTailnetName(it.host)) }

    val primary: MachineAddress get() = addresses.first()
}

enum class ThemeMode { DARK, LIGHT, SYSTEM }

@Serializable
data class AppSettings(
    val theme: ThemeMode = ThemeMode.DARK,
    val dynamicColor: Boolean = false,
    /** Notification channels the person keeps on (the system's channel settings also apply). */
    val notifyJobs: Boolean = true,
    val notifyApprovals: Boolean = true,
    val notifyAgent: Boolean = true,
    /** Which finished jobs are notified when [notifyJobs] is on. */
    val jobAlerts: JobAlerts = JobAlerts.FAILURES_AND_LONG,
    /** Quiet hours: from [quietStart] to [quietEnd], minutes after midnight on the phone's clock. */
    val quietHours: Boolean = false,
    val quietStart: Int = 22 * 60,
    val quietEnd: Int = 7 * 60,
    val quietMode: QuietMode = QuietMode.SILENT,
    /** Background poll interval; WorkManager's minimum is 15 minutes. */
    val pollMinutes: Int = 15,
    /** Ask for a biometric or the screen lock before the app shows (lock/AppLock). */
    val appLock: Boolean = false,
    /** How long the app may be away before it asks again; 0 is every time. */
    val lockAfterSeconds: Int = 60,
)

/** The intervals offered for the background poll. */
val POLL_CHOICES = listOf(15, 30, 60, 180, 360)

private val Context.store: DataStore<Preferences> by preferencesDataStore(name = "gx_machines")

/** Saved machines, the selected one, and app settings, in DataStore. */
@Singleton
class MachineStore @Inject constructor(@ApplicationContext private val context: Context) {
    private val machinesKey = stringPreferencesKey("machines")
    private val selectedKey = stringPreferencesKey("selected")
    private val settingsKey = stringPreferencesKey("settings")
    private val listSerializer = ListSerializer(SavedMachine.serializer())

    val machines: Flow<List<SavedMachine>> = context.store.data.map { p ->
        p[machinesKey]?.let { runCatching { GxJson.decodeFromString(listSerializer, it) }.getOrNull() } ?: emptyList()
    }

    val selectedId: Flow<String?> = context.store.data.map { it[selectedKey] }

    val settings: Flow<AppSettings> = context.store.data.map { p ->
        p[settingsKey]?.let { runCatching { GxJson.decodeFromString(AppSettings.serializer(), it) }.getOrNull() }
            ?: AppSettings()
    }

    suspend fun upsert(machine: SavedMachine) {
        context.store.edit { p ->
            val list = read(p).filterNot { it.id == machine.id } + machine
            p[machinesKey] = GxJson.encodeToString(listSerializer, list)
            if (p[selectedKey] == null) p[selectedKey] = machine.id
        }
    }

    suspend fun remove(id: String) {
        context.store.edit { p ->
            val list = read(p).filterNot { it.id == id }
            p[machinesKey] = GxJson.encodeToString(listSerializer, list)
            if (p[selectedKey] == id) {
                list.firstOrNull()?.let { p[selectedKey] = it.id } ?: p.remove(selectedKey)
            }
        }
    }

    suspend fun select(id: String) {
        context.store.edit { it[selectedKey] = id }
    }

    /** Selects [id] if a machine with that id is still saved; ignores an unknown or removed id. */
    suspend fun selectIfSaved(id: String): Boolean {
        var matched = false
        context.store.edit { p ->
            if (read(p).any { it.id == id }) {
                p[selectedKey] = id
                matched = true
            }
        }
        return matched
    }

    suspend fun updateSettings(transform: (AppSettings) -> AppSettings) {
        context.store.edit { p ->
            val cur = p[settingsKey]?.let { runCatching { GxJson.decodeFromString(AppSettings.serializer(), it) }.getOrNull() }
                ?: AppSettings()
            p[settingsKey] = GxJson.encodeToString(AppSettings.serializer(), transform(cur))
        }
    }

    suspend fun get(id: String): SavedMachine? = machines.first().firstOrNull { it.id == id }

    private fun read(p: Preferences): List<SavedMachine> =
        p[machinesKey]?.let { runCatching { GxJson.decodeFromString(listSerializer, it) }.getOrNull() } ?: emptyList()
}
