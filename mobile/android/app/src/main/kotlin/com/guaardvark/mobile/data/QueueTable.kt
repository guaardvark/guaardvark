package com.guaardvark.mobile.data

import androidx.room.Dao
import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

/** Where a queued generation stands. */
enum class QueueState {
    /** Waiting for the machine to answer. */
    QUEUED,
    /** A send is in flight. If the app dies now, the row stays SENDING and is read back as [UNKNOWN]. */
    SENDING,
    /** The machine accepted it. */
    SENT,
    /** The request may or may not have reached the machine. Never re-sent without the person's choice. */
    UNKNOWN,
    /** The machine answered with a refusal or an error; [QueuedGenerationEntity.detail] holds its words. */
    FAILED,
    CANCELLED,
}

/**
 * An Image, Video or Song made while the machine was away. [body] is the exact
 * JSON the create screen would have posted to [route]; [summary] is the prompt's
 * start, shown only inside the app (never in a notification).
 */
@Entity(tableName = "queued_generation")
data class QueuedGenerationEntity(
    @PrimaryKey val id: String,
    val machineId: String,
    val kind: String,
    val route: String,
    val body: String,
    val summary: String,
    val state: String,
    val createdAt: Long,
    val updatedAt: Long,
    val detail: String?,
) {
    val queueState: QueueState get() = runCatching { QueueState.valueOf(state) }.getOrDefault(QueueState.UNKNOWN)
}

@Dao
interface QueueDao {
    @Query("SELECT * FROM queued_generation WHERE machineId = :machineId ORDER BY createdAt DESC")
    fun observe(machineId: String): Flow<List<QueuedGenerationEntity>>

    @Query("SELECT * FROM queued_generation ORDER BY createdAt")
    suspend fun all(): List<QueuedGenerationEntity>

    @Query("SELECT * FROM queued_generation WHERE id = :id")
    suspend fun get(id: String): QueuedGenerationEntity?

    @Upsert
    suspend fun upsert(row: QueuedGenerationEntity)

    /**
     * Moves a row from [from] to [to] only if it is still in [from]; returns the
     * number of rows changed. The send path claims a row with this, so two workers
     * can never both send it.
     */
    @Query("UPDATE queued_generation SET state = :to, updatedAt = :now, detail = :detail WHERE id = :id AND state = :from")
    suspend fun transition(id: String, from: String, to: String, now: Long, detail: String?): Int

    @Query("DELETE FROM queued_generation WHERE id = :id")
    suspend fun delete(id: String)

    @Query("DELETE FROM queued_generation WHERE machineId = :machineId")
    suspend fun forget(machineId: String)
}
