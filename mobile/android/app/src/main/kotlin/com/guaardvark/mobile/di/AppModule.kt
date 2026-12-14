package com.guaardvark.mobile.di

import android.content.Context
import androidx.room.Room
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStatusDao
import com.guaardvark.mobile.data.MIGRATION_2_3
import com.guaardvark.mobile.data.QueueDao
import com.guaardvark.mobile.data.SavedListDao
import com.guaardvark.mobile.i18n.I18n
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AppModule {
    @Provides
    @Singleton
    fun database(@ApplicationContext context: Context): GxCacheDatabase =
        Room.databaseBuilder(context, GxCacheDatabase::class.java, "gx_cache.db")
            .addMigrations(MIGRATION_2_3)
            // Only for a path no migration covers (a downgrade, or a version-1 install).
            .fallbackToDestructiveMigration(dropAllTables = true)
            .build()

    @Provides
    fun machineStatusDao(db: GxCacheDatabase): MachineStatusDao = db.machineStatus()

    @Provides
    fun chatCacheDao(db: GxCacheDatabase): com.guaardvark.mobile.data.ChatCacheDao = db.chatCache()

    @Provides
    fun savedListDao(db: GxCacheDatabase): SavedListDao = db.savedLists()

    @Provides
    fun queueClients(impl: com.guaardvark.mobile.data.SavedMachineClients): com.guaardvark.mobile.data.QueueClients = impl

    @Provides
    fun queueDao(db: GxCacheDatabase): QueueDao = db.queue()

    @Provides
    @Singleton
    fun i18n(@ApplicationContext context: Context): I18n = I18n.forAssets(context)
}
