package com.guaardvark.mobile.ui.create

import android.content.Context
import android.os.Looper
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModelStore
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.fixture
import com.guaardvark.mobile.data.GenerationQueue
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.PhoneStorageException
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.data.guarded
import com.guaardvark.mobile.net.FileDto
import com.guaardvark.mobile.net.MachineAddress
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/** A 3D run against a fake machine: what the phone keeps when the page, the app or the machine goes away. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ImageTo3dViewModelTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val connections = Connections(context, SecretStore(context), db.machineStatus(), MediaCaches(context))
    private val runs = Model3dRuns(context)
    private val server = MockWebServer()
    private val owner = ViewModelStore()
    private val sent = AtomicInteger()

    @Volatile private var job: () -> MockResponse = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"running"}}""") }
    private val caps = fixture("studio/image3d_capabilities.json")
    @Volatile private var runDelayMs = 0L
    @Volatile private var stems = listOf("old")

    private fun json(body: String, code: Int = 200) = MockResponse().setHeader("Content-Type", "application/json").setResponseCode(code).setBody(body)

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                return when {
                    path == "/api/image-to-3d/capabilities" -> json(caps)
                    path == "/api/image-to-3d/models" -> json("""{"success":true,"data":{"models":[${stems.joinToString { """{"stem":"$it"}""" }}]}}""")
                    path == "/api/image-to-3d/run" -> {
                        sent.incrementAndGet()
                        json("""{"success":true,"data":{"job_id":"tooljob_a","status":"queued"}}""", 202).setHeadersDelay(runDelayMs, TimeUnit.MILLISECONDS)
                    }
                    path == "/api/tools/jobs/tooljob_a" -> job()
                    else -> json("""{"success":false,"error":"none"}""", 404)
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
        runBlocking {
            store.upsert(SavedMachine(id = "m1", name = "Studio", addresses = listOf(MachineAddress(server.hostName, server.port, server.port))))
            store.select("m1")
        }
    }

    @After fun stop() = runBlocking {
        owner.clear()
        shadowOf(Looper.getMainLooper()).idle()
        runs.forget("m1")
        store.machines.first().forEach { store.remove(it.id) }
        server.shutdown()
        db.close()
    }

    private fun page() = ImageTo3dViewModel(context, store, connections, SavedStateHandle(), GenerationQueue(context, db.queue(), com.guaardvark.mobile.data.QueueClients { null }), runs)
        .also { owner.put("page", it) }

    private fun until(what: String, done: () -> Boolean) {
        val end = System.currentTimeMillis() + 15_000
        while (!done()) {
            shadowOf(Looper.getMainLooper()).idleFor(200, TimeUnit.MILLISECONDS)
            check(System.currentTimeMillis() < end) { "waited for: $what" }
            Thread.sleep(5)
        }
    }

    private fun started(): ImageTo3dViewModel = page().also { vm ->
        until("the page") { vm.state.value.modelsRead }
        vm.pick(FileDto(id = kotlinx.serialization.json.JsonPrimitive(7), filename = "roadster.png"))
        vm.make()
    }

    @Test fun leavingWhileTheRunIsSentKeepsItAndItsPicture() {
        runDelayMs = 400
        started()
        until("the request") { sent.get() == 1 }
        owner.clear()
        until("the run kept") { runs.kept("m1") != null }
        val back = page()
        until("the run followed again") { back.state.value.run?.id == "tooljob_a" }
        assertEquals(7, back.state.value.source?.documentId)
        assertEquals(1, sent.get())
    }

    @Test fun aRunTheMachineForgotIsSaidOnReturn() {
        val vm = started()
        until("the run") { vm.state.value.run?.job != null }
        owner.clear()
        job = { json("""{"success":false,"error":"unknown job","reason":"restarted"}""", 404) }
        val back = page()
        until("the loss said") { back.state.value.lost }
        assertNull(back.state.value.run)
        assertNull(runs.kept("m1"))
    }

    @Test fun aRunThatFinishedUnseenIsNotCalledLost() {
        val vm = started()
        until("the run") { vm.state.value.run?.job != null }
        owner.clear()
        stems = listOf("new", "old")
        job = { json("""{"success":false,"error":"unknown job"}""", 404) }
        val back = page()
        until("the run ended") { back.state.value.modelsRead && back.state.value.run == null && runs.kept("m1") == null }
        assertFalse(back.state.value.lost)
        assertEquals("new", back.state.value.models.first().stem)
    }

    @Test fun aMachineOutOfReachIsAskedUntilItAnswers() {
        val vm = started()
        until("the run") { vm.state.value.run?.job != null }
        job = { json("""{"error":"bad gateway"}""", 502) }
        until("the silence shown") { vm.state.value.run?.away != null }
        assertEquals("tooljob_a", runs.kept("m1")?.jobId)
        stems = listOf("new", "old")
        job = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"done","result":{"success":true,"metadata":{"stem":"new"}}}}""") }
        until("the end") { vm.state.value.run == null }
        assertNull(vm.state.value.failed)
    }

    @Test fun theJobsListNamesARunByItsLatestMessage() {
        assertTrue(ImageTo3dViewModel.isJob("3D model"))
        assertTrue(ImageTo3dViewModel.isJob("3D model: denoising 4/12"))
        assertFalse(ImageTo3dViewModel.isJob("3D models of a car"))
        assertFalse(ImageTo3dViewModel.isJob(null))
    }

    @Test fun aFullPhoneIsToldFromASilentMachine() {
        val full = object : OutputStream() { override fun write(b: Int) = throw IOException("ENOSPC") }
        val e = runCatching { full.guarded().use { it.write(ByteArray(3)) } }.exceptionOrNull()!!
        assertTrue(PhoneStorageException.within(com.guaardvark.mobile.net.GxError.from(e)))
        assertFalse(PhoneStorageException.within(IOException("timeout")))
    }
}
