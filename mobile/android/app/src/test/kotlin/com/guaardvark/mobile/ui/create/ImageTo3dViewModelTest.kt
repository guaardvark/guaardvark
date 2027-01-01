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
    /** More of each model's record, as JSON. */
    @Volatile private var files = ""
    private val movesAsked = AtomicInteger()
    @Volatile private var movesCaps = false
    @Volatile private var movesBody = ""
    /** The machine has no ComfyUI: a run is refused with the code until an install succeeds. */
    @Volatile private var noComfyui = false
    private val refused = AtomicInteger()
    private val installs = AtomicInteger()
    private val statusReads = AtomicInteger()
    @Volatile private var installEnds = "succeeded"
    @Volatile private var installMessage = "ComfyUI 0.47.0 is installed and running."
    @Volatile private var installAnswer: () -> MockResponse = {
        json("""{"success":true,"message":"ComfyUI install started","data":{"state":"running","kind":"install","phase_label":"Downloading the new ComfyUI","percent":5}}""", 202)
    }

    private fun json(body: String, code: Int = 200) = MockResponse().setHeader("Content-Type", "application/json").setResponseCode(code).setBody(body)

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.requestUrl!!.encodedPath
                return when {
                    path == "/api/image-to-3d/capabilities" -> json(if (movesCaps) fixture("studio/image3d_capabilities_moves.json") else caps)
                    path == "/api/image-to-3d/models" -> json("""{"success":true,"data":{"models":[${stems.joinToString { """{"stem":"$it"$files}""" }}]}}""")
                    path == "/api/image-to-3d/run" && noComfyui -> {
                        refused.incrementAndGet()
                        json("""{"success":false,"status_code":409,"error":{"code":"COMFYUI_NOT_INSTALLED","message":"ComfyUI is not installed yet."}}""", 409)
                    }
                    path == "/api/plugins/comfyui/install" -> {
                        installs.incrementAndGet()
                        installAnswer()
                    }
                    path == "/api/plugins/comfyui/update/status" -> {
                        // The second read finds the job done; the machine has ComfyUI from then on.
                        if (statusReads.incrementAndGet() >= 2 && installEnds == "succeeded") noComfyui = false
                        if (statusReads.get() >= 2) json("""{"success":true,"data":{"state":"$installEnds","kind":"install","percent":100,"message":"$installMessage"}}""")
                        else json("""{"success":true,"data":{"state":"running","kind":"install","phase_label":"Installing its Python packages","percent":60}}""")
                    }
                    path == "/api/image-to-3d/run" -> {
                        sent.incrementAndGet()
                        json("""{"success":true,"data":{"job_id":"tooljob_a","status":"queued"}}""", 202).setHeadersDelay(runDelayMs, TimeUnit.MILLISECONDS)
                    }
                    path == "/api/tools/jobs/tooljob_a" -> job()
                    path.startsWith("/api/image-to-3d/models/") && path.endsWith("/moves") -> {
                        movesAsked.incrementAndGet()
                        movesBody = request.body.readUtf8()
                        json("""{"success":true,"data":{"job_id":"tooljob_a","status":"queued"}}""", 202)
                    }
                    path.startsWith("/api/outputs/") -> MockResponse().setBody("glb")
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
        runs.keptMoves("m1").keys.forEach { runs.forgetMoves("m1", it) }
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

    private val plain = ""","urls":{"glb":"/api/outputs/old.glb"}"""
    private val moving = ""","urls":{"glb":"/api/outputs/old.glb","glb_moves":"/api/outputs/old_moves.glb"},"moves":[{"name":"Idle"},{"name":"Walk"}]"""

    private fun opened(): ImageTo3dViewModel {
        movesCaps = true
        files = plain
        return page().also { vm ->
            until("the page") { vm.state.value.modelsRead }
            vm.open(vm.state.value.models.single())
            until("the file") { vm.state.value.open?.file != null }
        }
    }

    @Test fun aFigureIsGivenMovesAndWalks() {
        val vm = opened()
        assertNull(vm.state.value.open!!.play)
        vm.addMoves()
        vm.addMoves()
        until("the job") { vm.state.value.moves["old"]?.startedAt != null }
        assertEquals("one press, one job", 1, movesAsked.get())
        files = moving
        job = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"done","result":{"success":true,"metadata":{"stem":"old"}}}}""") }
        until("the figure with its moves") { vm.state.value.open?.let { it.key == "glb_moves" && it.file != null } == true }
        assertEquals("Walk", vm.state.value.open!!.play)
        assertEquals(listOf("Idle", "Walk"), vm.state.value.open!!.playable)
        assertTrue(vm.state.value.moves.isEmpty())
        assertTrue(runs.keptMoves("m1").isEmpty())
    }

    @Test fun theSkeletonModelIsInstalledInTheSameJob() {
        job = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"running","stage":"installing","progress":40.0,"elapsed_s":9}}""") }
        val vm = opened()
        vm.addMoves()
        until("the install shown") { vm.state.value.moves["old"]?.installed == 0.4f }
        assertTrue(movesBody.contains("\"install\":true"))
        assertEquals("kept from the press on", mapOf("old" to "tooljob_a"), runs.keptMoves("m1"))
        owner.clear()
        job = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"running","elapsed_s":30}}""") }
        val back = page()
        until("the work itself") { back.state.value.moves["old"]?.let { it.startedAt != null && it.installed == null } == true }
        assertEquals(1, movesAsked.get())
    }

    @Test fun aSecondFigureCanBeAskedForMeanwhile() {
        stems = listOf("old", "other")
        movesCaps = true
        files = ""","urls":{"glb":"/api/outputs/old.glb"}"""
        val vm = page()
        until("the figures") { vm.state.value.models.size == 2 && vm.state.value.caps?.moves != null }
        for (m in vm.state.value.models) { vm.open(m); vm.addMoves() }
        until("both jobs") { vm.state.value.moves.count { it.value.startedAt != null } == 2 }
        assertEquals(setOf("old", "other"), runs.keptMoves("m1").keys)
    }

    @Test fun aModelThatIsNoFigureSaysSo() {
        job = { json("""{"success":true,"data":{"job_id":"tooljob_a","status":"done","result":{"success":false,"error":"This model is not a standing figure."}}}""") }
        val vm = opened()
        vm.addMoves()
        until("the reason") { vm.state.value.moves["old"]?.ended == true }
        assertEquals("This model is not a standing figure.", vm.state.value.moves.getValue("old").error)
        assertEquals("the model stays open", "glb", vm.state.value.open!!.key)
        assertTrue(runs.keptMoves("m1").isEmpty())
    }

    @Test fun movesBeingMadeAreFollowedAgainOnReturn() {
        val vm = opened()
        vm.addMoves()
        until("the job") { vm.state.value.moves["old"]?.startedAt != null }
        owner.clear()
        files = moving
        job = { json("""{"success":false,"error":"unknown job","reason":"restarted"}""", 404) }
        val back = page()
        until("the moves found") { back.state.value.models.singleOrNull()?.moves?.size == 2 && back.state.value.moves.isEmpty() && runs.keptMoves("m1").isEmpty() }
        assertEquals(1, movesAsked.get())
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

    @Test fun aMachineWithoutComfyuiIsInstalledFromTheRefusalAndTheRunIsSentAgain() {
        noComfyui = true
        val vm = started()
        until("the refusal") { vm.commonState.value.failure != null }
        val f = vm.commonState.value.failure!!
        assertTrue(f.installComfyui)
        assertNull(f.startPlugin)
        assertEquals(0, sent.get())

        vm.installComfyui(everyMs = 50) { vm.make() }
        until("the install's progress") { vm.commonState.value.installingComfyui?.contains("%") == true }
        until("the run sent again") { sent.get() == 1 }
        assertEquals(1, installs.get())
        assertEquals(1, refused.get())
        assertNull(vm.commonState.value.installingComfyui)
        assertNull(vm.commonState.value.failure)
    }

    @Test fun anInstallThatFailsSaysSoInTheMachinesWordsAndSendsNothing() {
        noComfyui = true
        installEnds = "failed"
        installMessage = "git clone failed: no route to host"
        val vm = started()
        until("the refusal") { vm.commonState.value.failure != null }
        var again = 0
        vm.installComfyui(everyMs = 50) { again++ }
        until("the install ended") { vm.commonState.value.failure?.message == "git clone failed: no route to host" }
        assertFalse(vm.commonState.value.failure!!.installComfyui)
        assertNull(vm.commonState.value.installingComfyui)
        assertEquals(0, again)
        assertEquals(0, sent.get())
    }

    @Test fun anInstallTheMachineRefusesIsShownAsItsRefusal() {
        noComfyui = true
        installAnswer = { json("""{"success":false,"status_code":409,"error":{"code":"COMFYUI_INSTALL_REFUSED","message":"An install is already running."}}""", 409) }
        val vm = started()
        until("the refusal") { vm.commonState.value.failure != null }
        var again = 0
        vm.installComfyui(everyMs = 50) { again++ }
        until("the install refused") { vm.commonState.value.failure?.message == "An install is already running." && vm.commonState.value.installingComfyui == null }
        assertEquals(0, again)
        assertEquals(0, statusReads.get())
    }
}
