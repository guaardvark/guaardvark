package com.guaardvark.mobile.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.demo.Demo
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.net.PairingInvite
import com.guaardvark.mobile.net.SendBody
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/** Entering and leaving the demo, on the app's own stores and its bundled sample data. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class DemoModeTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val secrets = SecretStore(context)
    private val caches = MediaCaches(context)
    private val connections = Connections(context, secrets, db.machineStatus(), caches)
    private val chats = ChatRepository(connections, db.chatCache())
    private val lists = SavedLists(db.savedLists())
    private val data = MachineData(secrets, connections, db.machineStatus(), chats, lists, db.queue(), caches, DismissedJobs(context))
    private val demo = DemoMode(context, store, data, connections)

    @After
    fun tearDown() = runBlocking {
        store.machines.first().forEach { store.remove(it.id) }
        db.close()
    }

    private suspend fun demoMachine() = store.machines.first().single { it.isDemo }

    @Test
    fun enteringAddsAndSelectsTheDemoMachineAndItAnswers() = runBlocking {
        assertFalse(demo.on.first())
        demo.enter()
        assertTrue(demo.on.first())
        assertEquals(Demo.MACHINE_ID, store.selectedId.first())
        val status = db.machineStatus().observeAll().first().single()
        assertTrue(status.reachable)
        assertEquals("Demo machine", status.machineName)
        // The client the screens get is the demo's, with the bundled data behind it.
        val c = connections.client(demoMachine())
        assertTrue(c.demo === connections.demo)
        assertTrue(c.on(c.library, "browse") { browse(recursive = "1", mediaOnly = "1") }.data!!.documents.isNotEmpty())
    }

    @Test
    fun enteringTwiceKeepsOneDemoMachine() = runBlocking {
        demo.enter()
        demo.enter()
        assertEquals(1, store.machines.first().count { it.isDemo })
    }

    @Test
    fun leavingRemovesEveryTrace() = runBlocking {
        demo.enter()
        val m = demoMachine()
        val c = connections.client(m)
        // What the screens save while the demo is used: lists, chats, a sent message, a cached file.
        lists.save(m.id, Lists.HOME_FILES, c.on(c.library, "browse") { browse(recursive = "1", mediaOnly = "1") }.data!!.documents, FileDto.serializer())
        chats.refreshSessions(m)
        chats.refreshHistory(m, "demo-notes")
        c.on(c.chat, "send") { send(SendBody("mine", "hello")) }
        File(context.cacheDir, "images/demo").apply { mkdirs(); File(this, "x").writeText("x") }

        demo.leave()

        assertFalse(demo.on.first())
        assertTrue(store.machines.first().isEmpty())
        assertNull(store.selectedId.first())
        assertTrue(db.machineStatus().observeAll().first().isEmpty())
        assertTrue(db.chatCache().sessions(Demo.MACHINE_ID).first().isEmpty())
        assertTrue(db.chatCache().messages(Demo.MACHINE_ID, "demo-notes").isEmpty())
        assertNull(lists.load(Demo.MACHINE_ID, Lists.HOME_FILES, FileDto.serializer()))
        assertEquals(0L, lists.bytes())
        assertFalse(File(context.cacheDir, "images/demo").exists())

        // The message sent before leaving is gone from the demo itself too.
        demo.enter()
        val again = connections.client(demoMachine())
        assertTrue(again.on(again.chat, "sessions") { sessions() }.sessions.none { it.sessionId == "mine" })
    }

    @Test
    fun leavingGivesTheSelectionBackToARealMachine() = runBlocking {
        val real = SavedMachine(name = "Studio", addresses = listOf(MachineAddress("192.168.1.20")))
        store.upsert(real)
        demo.enter()
        assertEquals(Demo.MACHINE_ID, store.selectedId.first())
        demo.leave()
        assertEquals(listOf(real), store.machines.first())
        assertEquals(real.id, store.selectedId.first())
    }

    private val pairedMachine = SavedMachine(
        name = "Studio",
        addresses = listOf(
            MachineAddress("192.168.1.20", 8211, https = true),
            MachineAddress("studio.tail1234.${PairingInvite.TAILNET_DOMAIN}", 443, https = true),
        ),
        paired = true,
        pin = "q".repeat(43),
    )

    @Test
    fun theDemoAndAPairedMachineKeepTheirOwnClients() = runBlocking {
        store.upsert(pairedMachine)
        demo.enter()
        val real = connections.client(pairedMachine)
        assertNull(real.demo)
        assertTrue("a paired machine chooses among its addresses", real.routes != null)
        val sample = connections.client(demoMachine())
        assertTrue(sample.demo === connections.demo)
        assertNull(sample.routes)
    }

    @Test
    fun leavingTheDemoLeavesAPairedMachineItsTokenAndItsClient() = runBlocking {
        store.upsert(pairedMachine)
        secrets.setApiKey(pairedMachine.id, "phone-token")
        val before = connections.client(pairedMachine)
        demo.enter()
        demo.leave()
        assertEquals("phone-token", secrets.apiKey(pairedMachine.id))
        assertEquals(listOf(pairedMachine), store.machines.first())
        assertEquals(pairedMachine.id, store.selectedId.first())
        assertTrue("its client, cookies and address choice were not dropped", connections.client(pairedMachine) === before)
    }

    @Test
    fun theDemoEntryIsTheDemoWhateverElseItClaims() = runBlocking {
        // An entry with the demo's id never gets a paired machine's client, so it cannot be sent anywhere.
        val odd = pairedMachine.copy(id = Demo.MACHINE_ID)
        val c = connections.client(odd)
        assertTrue(c.demo === connections.demo)
        assertNull(c.routes)
        assertTrue(connections.probe(odd).reachable)
    }
}
