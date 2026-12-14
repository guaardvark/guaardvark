package com.guaardvark.mobile.data

import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.RoomDatabase
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

/**
 * The last probe of each machine, so the list shows something before the
 * machines answer and while away from the home network. No secrets.
 */
@Entity(tableName = "machine_status")
data class MachineStatusEntity(
    @PrimaryKey val machineId: String,
    val reachable: Boolean,
    val latencyMs: Long?,
    val version: String?,
    val machineName: String?,
    val keyRequired: Boolean?,
    val keyOk: Boolean?,
    val canRunProtected: Boolean?,
    val networkAccess: Boolean?,
    val gpuName: String?,
    val vramUsedMb: Double?,
    val vramTotalMb: Double?,
    val errorText: String?,
    val needsUpdate: Boolean,
    val checkedAt: Long,
)

@Dao
interface MachineStatusDao {
    @Query("SELECT * FROM machine_status")
    fun observeAll(): Flow<List<MachineStatusEntity>>

    @Upsert
    suspend fun upsert(status: MachineStatusEntity)

    @Query("DELETE FROM machine_status WHERE machineId = :id")
    suspend fun delete(id: String)
}

/** A chat session as the server listed it, per machine. */
@Entity(tableName = "chat_session", primaryKeys = ["machineId", "sessionId"])
data class ChatSessionEntity(
    val machineId: String,
    val sessionId: String,
    val preview: String,
    val responsePreview: String,
    val mode: String,
    val messageCount: Int,
    val lastActivity: String?,
    val createdAt: String?,
)

/**
 * A saved message of a session, as get_chat_history returned it. [json] is that
 * message's JSON, read back with the same parser, so the cache never drifts
 * from what the server sends.
 */
@Entity(tableName = "chat_message", primaryKeys = ["machineId", "sessionId", "id"])
data class ChatMessageEntity(
    val machineId: String,
    val sessionId: String,
    val id: String,
    val position: Int,
    val json: String,
)

@Dao
interface ChatCacheDao {
    @Query("SELECT * FROM chat_session WHERE machineId = :machineId ORDER BY COALESCE(lastActivity, createdAt) DESC")
    fun sessions(machineId: String): Flow<List<ChatSessionEntity>>

    @Query("SELECT * FROM chat_message WHERE machineId = :machineId AND sessionId = :sessionId ORDER BY position")
    suspend fun messages(machineId: String, sessionId: String): List<ChatMessageEntity>

    @Upsert
    suspend fun upsertSessions(rows: List<ChatSessionEntity>)

    @Query("DELETE FROM chat_session WHERE machineId = :machineId AND sessionId NOT IN (:keep)")
    suspend fun pruneSessions(machineId: String, keep: List<String>)

    @Query("DELETE FROM chat_session WHERE machineId = :machineId AND sessionId = :sessionId")
    suspend fun deleteSession(machineId: String, sessionId: String)

    @Query("DELETE FROM chat_message WHERE machineId = :machineId AND sessionId = :sessionId")
    suspend fun clearMessages(machineId: String, sessionId: String)

    @Upsert
    suspend fun upsertMessages(rows: List<ChatMessageEntity>)

    @Query("DELETE FROM chat_session WHERE machineId = :machineId")
    suspend fun forgetMachineSessions(machineId: String)

    @Query("DELETE FROM chat_message WHERE machineId = :machineId")
    suspend fun forgetMachineMessages(machineId: String)
}

@Database(
    entities = [
        MachineStatusEntity::class, ChatSessionEntity::class, ChatMessageEntity::class,
        SavedListRowEntity::class, SavedListMetaEntity::class, QueuedGenerationEntity::class,
    ],
    version = 3,
    exportSchema = false,
)
abstract class GxCacheDatabase : RoomDatabase() {
    abstract fun machineStatus(): MachineStatusDao
    abstract fun chatCache(): ChatCacheDao
    abstract fun savedLists(): SavedListDao
    abstract fun queue(): QueueDao
}
