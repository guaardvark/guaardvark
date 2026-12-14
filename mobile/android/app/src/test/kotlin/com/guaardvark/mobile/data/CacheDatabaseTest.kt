package com.guaardvark.mobile.data

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.GxClient
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.net.InetAddress

/** The version 2 to 3 migration, and saved lists read back, refreshed and kept apart per machine. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class CacheDatabaseTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val name = "migration-test.db"
    private var db: GxCacheDatabase? = null
    private var server: MockWebServer? = null

    @After fun tearDown() {
        db?.close()
        context.deleteDatabase(name)
        server?.shutdown()
    }

    /** Version 2 exactly as Room created it (GxCacheDatabase_Impl.createAllTables at version 2). */
    private fun createVersion2() {
        val f = context.getDatabasePath(name).also { it.parentFile?.mkdirs() }
        SQLiteDatabase.openOrCreateDatabase(f, null).use { d ->
            d.execSQL("CREATE TABLE IF NOT EXISTS `machine_status` (`machineId` TEXT NOT NULL, `reachable` INTEGER NOT NULL, `latencyMs` INTEGER, `version` TEXT, `machineName` TEXT, `keyRequired` INTEGER, `keyOk` INTEGER, `canRunProtected` INTEGER, `networkAccess` INTEGER, `gpuName` TEXT, `vramUsedMb` REAL, `vramTotalMb` REAL, `errorText` TEXT, `needsUpdate` INTEGER NOT NULL, `checkedAt` INTEGER NOT NULL, PRIMARY KEY(`machineId`))")
            d.execSQL("CREATE TABLE IF NOT EXISTS `chat_session` (`machineId` TEXT NOT NULL, `sessionId` TEXT NOT NULL, `preview` TEXT NOT NULL, `responsePreview` TEXT NOT NULL, `mode` TEXT NOT NULL, `messageCount` INTEGER NOT NULL, `lastActivity` TEXT, `createdAt` TEXT, PRIMARY KEY(`machineId`, `sessionId`))")
            d.execSQL("CREATE TABLE IF NOT EXISTS `chat_message` (`machineId` TEXT NOT NULL, `sessionId` TEXT NOT NULL, `id` TEXT NOT NULL, `position` INTEGER NOT NULL, `json` TEXT NOT NULL, PRIMARY KEY(`machineId`, `sessionId`, `id`))")
            d.execSQL("CREATE TABLE IF NOT EXISTS room_master_table (id INTEGER PRIMARY KEY,identity_hash TEXT)")
            d.execSQL("INSERT OR REPLACE INTO room_master_table (id,identity_hash) VALUES(42, 'e4442ebe534e673662ed13b0042bb2a4')")
            d.execSQL("INSERT INTO chat_session VALUES('m1','s1','Hello there','Hi!','chat',2,'2026-10-30T10:00:00',NULL)")
            d.execSQL("INSERT INTO chat_message VALUES('m1','s1','7',0,'{\"id\":7,\"role\":\"user\",\"content\":\"Hello there\"}')")
            d.version = 2
        }
    }

    private fun open(): GxCacheDatabase = Room.databaseBuilder(context, GxCacheDatabase::class.java, name)
        .addMigrations(MIGRATION_2_3).allowMainThreadQueries().build().also { db = it }

    @Test fun migrationKeepsSavedChats() = runTest {
        createVersion2()
        val d = open()
        val messages = d.chatCache().messages("m1", "s1")
        assertEquals(1, messages.size)
        assertTrue(messages.single().json.contains("Hello there"))
        // The new tables exist and work after the upgrade (Room validated their schema on open).
        val lists = SavedLists(d.savedLists())
        lists.save("m1", Lists.PROJECTS, listOf("a"), kotlinx.serialization.serializer())
        assertEquals(listOf("a"), lists.load("m1", Lists.PROJECTS, kotlinx.serialization.serializer<String>())?.items)
        assertEquals(0, d.queue().all().size)
    }

    private fun memoryDb() = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build().also { db = it }

    /** files_api.py:browse_folder through response_utils.success_response, two documents. */
    private fun browseBody(vararg names: String) = """{"success":true,"message":"Operation completed successfully","data":{"path":"/","folders":[],
        "documents":[${names.mapIndexed { i, n -> """{"id":${i + 1},"filename":"$n","path":"/$n","type":"image","updated_at":"2026-10-30T10:00:00"}""" }.joinToString(",")}],
        "parent_id":null,"breadcrumbs":[{"name":"Root","path":"/"}],"total_folders":0,"total_documents":${names.size},"offset":0,"limit":60,"has_more":false}}"""

    @Test fun savedThenRefreshedThenAway() = runTest {
        val lists = SavedLists(memoryDb().savedLists())
        val body = arrayOf(browseBody("old.png"))
        val s = MockWebServer().also { server = it }
        s.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest) = MockResponse().setHeader("Content-Type", "application/json").setBody(body[0])
        }
        s.start(InetAddress.getByName("127.0.0.1"), 0)
        val c = GxClient(MachineAddress(s.hostName, s.port, s.port), { null })
        val fetch: suspend () -> List<FileDto> = {
            c.on(c.library, "/api/files/browse") { browse(path = "/", fields = "media", recursive = "1", mediaOnly = "1") }.data?.documents.orEmpty()
        }

        assertNull(lists.load("m1", Lists.media(emptySet()), FileDto.serializer()))
        assertTrue(lists.refresh("m1", Lists.media(emptySet()), FileDto.serializer(), fetch).isSuccess)
        assertEquals(listOf("old.png"), lists.load("m1", Lists.media(emptySet()), FileDto.serializer())!!.items.map { it.filename })

        body[0] = browseBody("new.png", "second.png")
        assertTrue(lists.refresh("m1", Lists.media(emptySet()), FileDto.serializer(), fetch).isSuccess)
        val refreshed = lists.load("m1", Lists.media(emptySet()), FileDto.serializer())!!
        assertEquals(listOf("new.png", "second.png"), refreshed.items.map { it.filename })
        assertEquals(JsonPrimitive(1), refreshed.items.first().id)

        // The machine goes away: the refresh fails as "away" and the saved copy is untouched.
        s.shutdown()
        val r = lists.refresh("m1", Lists.media(emptySet()), FileDto.serializer(), fetch)
        assertTrue((r.exceptionOrNull() as com.guaardvark.mobile.net.GxError).isAway())
        val still = lists.load("m1", Lists.media(emptySet()), FileDto.serializer())!!
        assertEquals(listOf("new.png", "second.png"), still.items.map { it.filename })
        assertEquals(refreshed.savedAt, still.savedAt)
    }

    @Test fun listsNeverCrossMachinesAndForgetRemovesOnlyOne() = runTest {
        val d = memoryDb()
        val lists = SavedLists(d.savedLists())
        val ser = kotlinx.serialization.serializer<String>()
        lists.save("m1", Lists.HOME_FILES, listOf("from m1"), ser)
        lists.save("m2", Lists.HOME_FILES, listOf("from m2"), ser)
        assertEquals(listOf("from m1"), lists.load("m1", Lists.HOME_FILES, ser)?.items)
        assertEquals(listOf("from m2"), lists.load("m2", Lists.HOME_FILES, ser)?.items)
        lists.forget("m1")
        assertNull(lists.load("m1", Lists.HOME_FILES, ser))
        assertNotNull(lists.load("m2", Lists.HOME_FILES, ser))
    }
}
