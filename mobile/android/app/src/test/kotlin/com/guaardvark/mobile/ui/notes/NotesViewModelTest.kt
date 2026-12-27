package com.guaardvark.mobile.ui.notes

import android.content.Context
import android.os.Looper
import androidx.lifecycle.ViewModelStore
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.net.InetAddress

/** The last words typed reach the machine (GET and POST /api/state/sticky-notes), however the note is left. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class NotesViewModelTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val connections = Connections(context, SecretStore(context), db.machineStatus(), MediaCaches(context))
    private val server = MockWebServer()
    private val owner = ViewModelStore()
    @Volatile private var board = """{"notes":{"note-1":{"title":"Garden","content":"tulips"}}}"""
    @Volatile private var refuse = false

    @Before fun start() = runBlocking {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val json = MockResponse().setHeader("Content-Type", "application/json")
                return when {
                    request.requestUrl!!.encodedPath != "/api/state/sticky-notes" -> json.setResponseCode(404).setBody("""{"error":"none"}""")
                    request.method == "GET" -> json.setBody(board)
                    refuse -> json.setResponseCode(500).setBody("""{"error":"The disk is full"}""")
                    else -> { board = request.body.readUtf8(); json.setBody("""{"success":true}""") }
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
        store.upsert(SavedMachine(id = "m1", name = "Studio", addresses = listOf(MachineAddress(server.hostName, server.port, server.port))))
        store.select("m1")
    }

    @After fun stop() = runBlocking {
        owner.clear()
        store.machines.first().forEach { store.remove(it.id) }
        server.shutdown()
        db.close()
    }

    private fun until(what: String, done: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (!done()) {
            assertTrue("timed out: $what", System.currentTimeMillis() < end)
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(10)
        }
    }

    private fun opened() = NotesViewModel(store, connections).also { vm ->
        owner.put("notes", vm)
        until("loaded") { vm.state.value.open.isNotEmpty() }
        vm.open("note-1")
    }

    @Test fun wordsTypedJustBeforeLeavingTheScreenAreSaved() {
        val vm = opened()
        vm.edit("note-1", "Garden", "tulips and roses", vm.state.value.open.single())
        owner.clear()
        until("saved") { board.contains("tulips and roses") }
    }

    @Test fun closingANoteSavesItAndTheListShowsIt() {
        val vm = opened()
        vm.edit("note-1", "Garden plan", "tulips and roses", vm.state.value.open.single())
        vm.open(null)
        assertEquals("Garden plan", vm.state.value.open.single().title)
        until("saved") { board.contains("Garden plan") }
    }

    @Test fun anEditTheMachineRefusedIsKeptAndSentWithTheNextRead() {
        val vm = opened()
        refuse = true
        vm.edit("note-1", "Garden", "tulips and roses", vm.state.value.open.single())
        vm.open(null)
        until("failed") { vm.state.value.save == SaveState.FAILED }
        assertTrue(vm.state.value.open.single().html.contains("roses"))
        refuse = false
        vm.load()
        until("saved") { board.contains("tulips and roses") }
    }
}
