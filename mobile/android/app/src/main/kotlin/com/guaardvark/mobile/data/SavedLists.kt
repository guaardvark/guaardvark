package com.guaardvark.mobile.data

import androidx.room.Dao
import androidx.room.Entity
import androidx.room.Query
import androidx.room.Transaction
import androidx.room.Upsert
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import com.guaardvark.mobile.net.GxError
import com.guaardvark.mobile.net.GxJson
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import javax.inject.Inject
import javax.inject.Singleton

/**
 * One row of a saved list: the Home feed, a jobs list, the Media grid, a Files
 * folder, the projects. [json] is the item as the server sent it, encoded with
 * the DTO's own serializer, so the saved copy reads back through the same model
 * the live screen uses. Every row belongs to one machine; nothing is shared.
 */
@Entity(tableName = "saved_list_row", primaryKeys = ["machineId", "list", "position"])
data class SavedListRowEntity(
    val machineId: String,
    val list: String,
    val position: Int,
    val json: String,
)

/** When a list was last saved from the server. A list with no meta row was never saved. */
@Entity(tableName = "saved_list_meta", primaryKeys = ["machineId", "list"])
data class SavedListMetaEntity(
    val machineId: String,
    val list: String,
    val savedAt: Long,
)

@Dao
interface SavedListDao {
    @Query("SELECT * FROM saved_list_meta WHERE machineId = :machineId AND list = :list")
    suspend fun meta(machineId: String, list: String): SavedListMetaEntity?

    @Query("SELECT * FROM saved_list_row WHERE machineId = :machineId AND list = :list ORDER BY position")
    suspend fun rows(machineId: String, list: String): List<SavedListRowEntity>

    @Query("DELETE FROM saved_list_row WHERE machineId = :machineId AND list = :list")
    suspend fun clearRows(machineId: String, list: String)

    @Upsert
    suspend fun upsertRows(rows: List<SavedListRowEntity>)

    @Upsert
    suspend fun upsertMeta(meta: SavedListMetaEntity)

    @Transaction
    suspend fun replace(machineId: String, list: String, rows: List<SavedListRowEntity>, savedAt: Long) {
        clearRows(machineId, list)
        if (rows.isNotEmpty()) upsertRows(rows)
        upsertMeta(SavedListMetaEntity(machineId, list, savedAt))
    }

    @Query("DELETE FROM saved_list_row WHERE machineId = :machineId")
    suspend fun forgetRows(machineId: String)

    @Query("DELETE FROM saved_list_meta WHERE machineId = :machineId")
    suspend fun forgetMeta(machineId: String)

    @Query("DELETE FROM saved_list_row")
    suspend fun clearAllRows()

    @Query("DELETE FROM saved_list_meta")
    suspend fun clearAllMeta()

    @Query("SELECT COALESCE(SUM(LENGTH(json)), 0) FROM saved_list_row")
    suspend fun bytes(): Long
}

/** A saved list as read back: its items and when the server sent them. */
data class Saved<T>(val items: List<T>, val savedAt: Long)

/** Names of the saved lists. Each one is per machine (the machine id is the other half of the key). */
object Lists {
    const val HOME_FILES = "home:files"
    const val HOME_JOBS = "home:jobs"
    const val PROJECTS = "projects"
    const val CLIENTS = "clients"
    fun jobs(scope: String, history: Boolean) = "jobs:$scope:${if (history) "history" else "active"}"
    /** The Media grid's first page for a kind filter; searches are not saved. */
    fun media(kinds: Set<String>) = "media:" + kinds.sorted().joinToString(",")
    fun folder(path: String) = "folder:$path"
    fun projectDocs(id: Int) = "project-docs:$id"
}

/**
 * Saved lists: what a screen showed last time, per machine, shown at once on
 * the next open while the network refreshes it behind the screen.
 */
@Singleton
class SavedLists @Inject constructor(private val dao: SavedListDao) {

    suspend fun <T> load(machineId: String, list: String, serializer: KSerializer<T>): Saved<T>? {
        val meta = dao.meta(machineId, list) ?: return null
        val items = dao.rows(machineId, list).mapNotNull { row ->
            // A row written by an older app version that no longer decodes is skipped, not fatal.
            runCatching { GxJson.decodeFromString(serializer, row.json) }.getOrNull()
        }
        return Saved(items, meta.savedAt)
    }

    suspend fun savedAt(machineId: String, list: String): Long? = dao.meta(machineId, list)?.savedAt

    suspend fun <T> save(machineId: String, list: String, items: List<T>, serializer: KSerializer<T>, now: Long = System.currentTimeMillis()) {
        val rows = items.mapIndexed { i, item -> SavedListRowEntity(machineId, list, i, GxJson.encodeToString(serializer, item)) }
        dao.replace(machineId, list, rows, now)
    }

    /**
     * Runs [fetch]; on success saves its answer and returns it. On failure the
     * saved copy is left as it was and the error is returned for the screen.
     */
    suspend fun <T> refresh(
        machineId: String,
        list: String,
        serializer: KSerializer<T>,
        fetch: suspend () -> List<T>,
    ): Result<List<T>> = try {
        val items = fetch()
        save(machineId, list, items, serializer)
        Result.success(items)
    } catch (e: CancellationException) {
        throw e
    } catch (e: GxError) {
        Result.failure(e)
    }

    suspend fun forget(machineId: String) {
        dao.forgetRows(machineId)
        dao.forgetMeta(machineId)
    }

    suspend fun clearAll() {
        dao.clearAllRows()
        dao.clearAllMeta()
    }

    suspend fun bytes(): Long = dao.bytes()
}

/**
 * True when a failed refresh means "the machine is not here" rather than "the
 * machine said no": nothing answered, or the phone is on another network where
 * the machine's name resolves outside the home network. With a saved copy on
 * screen, the screen then shows the quiet Saved copy state instead of an error.
 */
fun GxError.isAway(): Boolean = this is GxError.Unreachable || this is GxError.HomeNetworkOnly || this is GxError.Untrusted

/**
 * Version 2 to 3: the saved lists and the offline generation queue. The chat and
 * status tables are untouched, so saved chats survive the upgrade.
 * The SQL is Room's own for these entities (GxCacheDatabase_Impl.createAllTables).
 */
val MIGRATION_2_3 = object : Migration(2, 3) {
    override fun migrate(db: SupportSQLiteDatabase) {
        db.execSQL("CREATE TABLE IF NOT EXISTS `saved_list_row` (`machineId` TEXT NOT NULL, `list` TEXT NOT NULL, `position` INTEGER NOT NULL, `json` TEXT NOT NULL, PRIMARY KEY(`machineId`, `list`, `position`))")
        db.execSQL("CREATE TABLE IF NOT EXISTS `saved_list_meta` (`machineId` TEXT NOT NULL, `list` TEXT NOT NULL, `savedAt` INTEGER NOT NULL, PRIMARY KEY(`machineId`, `list`))")
        db.execSQL("CREATE TABLE IF NOT EXISTS `queued_generation` (`id` TEXT NOT NULL, `machineId` TEXT NOT NULL, `kind` TEXT NOT NULL, `route` TEXT NOT NULL, `body` TEXT NOT NULL, `summary` TEXT NOT NULL, `state` TEXT NOT NULL, `createdAt` INTEGER NOT NULL, `updatedAt` INTEGER NOT NULL, `detail` TEXT, PRIMARY KEY(`id`))")
    }
}
