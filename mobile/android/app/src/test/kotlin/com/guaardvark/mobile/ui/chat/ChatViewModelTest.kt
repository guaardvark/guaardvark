package com.guaardvark.mobile.ui.chat

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.net.Uri
import android.os.Looper
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModelStore
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import com.guaardvark.mobile.WithWebStrings
import com.guaardvark.mobile.data.ChatRepository
import com.guaardvark.mobile.data.Connections
import com.guaardvark.mobile.data.GxCacheDatabase
import com.guaardvark.mobile.data.LocalFile
import com.guaardvark.mobile.data.MachineStore
import com.guaardvark.mobile.data.MediaCaches
import com.guaardvark.mobile.data.SavedMachine
import com.guaardvark.mobile.data.SecretStore
import com.guaardvark.mobile.net.MachineAddress
import com.guaardvark.mobile.share.PendingChatShare
import com.guaardvark.mobile.share.ShareInbox
import com.guaardvark.mobile.voice.VoiceController
import com.guaardvark.mobile.voice.VoiceSettingsStore
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.InetAddress
import java.util.concurrent.CopyOnWriteArrayList

/**
 * What the chat does with messages, pictures and documents, against a fake machine. Answers as
 * backend/api/unified_chat_api.py:unified_chat (the request id) and backend/api/docs_api.py give them.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35])
class ChatViewModelTest {
    @get:Rule val rule = createComposeRule()
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val db = Room.inMemoryDatabaseBuilder(context, GxCacheDatabase::class.java).allowMainThreadQueries().build()
    private val store = MachineStore(context)
    private val connections = Connections(context, SecretStore(context), db.machineStatus(), MediaCaches(context))
    private val server = MockWebServer()
    private val sent = CopyOnWriteArrayList<String>()
    private var sendStatus = 200
    private val owner = ViewModelStore()

    @Before fun start() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val json = MockResponse().setHeader("Content-Type", "application/json")
                val path = request.requestUrl!!.encodedPath
                return when {
                    path == "/api/chat/unified" -> {
                        sent += request.body.readUtf8()
                        if (sendStatus == 200) json.setBody("""{"success":true,"request_id":"r${sent.size}","session_id":"s1"}""")
                        else json.setResponseCode(sendStatus).setBody("""{"error":"The model is not loaded"}""")
                    }
                    path == "/api/docs/upload" -> json.setBody("""{"message":"uploaded","document_id":7}""")
                    path == "/api/docs/7" -> json.setBody("""{"id":7,"index_status":"INDEXED"}""")
                    else -> json.setResponseCode(404).setBody("""{"error":"none"}""")
                }
            }
        }
        server.start(InetAddress.getByName("127.0.0.1"), 0)
    }

    @After fun stop() = runBlocking {
        shadowOf(Looper.getMainLooper()).idle()
        owner.clear()
        store.machines.first().forEach { store.remove(it.id) }
        server.shutdown()
        db.close()
    }

    private fun saveMachine() = runBlocking {
        store.upsert(SavedMachine(id = "m1", name = "Studio", addresses = listOf(MachineAddress(server.hostName, server.port, server.port))))
        store.select("m1")
    }

    private fun chat(vararg args: Pair<String, Any?>) = ChatViewModel(
        SavedStateHandle(mapOf(*args)), store, ChatRepository(connections, db.chatCache()), connections,
        VoiceController(context, VoiceSettingsStore(context)),
    ).also { owner.put("chat", it) }

    private fun until(what: String, done: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (!done()) {
            assertTrue("timed out: $what", System.currentTimeMillis() < end)
            shadowOf(Looper.getMainLooper()).idle()
            Thread.sleep(10)
        }
    }

    private fun jpeg(w: Int, h: Int): ByteArray = ByteArrayOutputStream().use { os ->
        val b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        for (x in 0 until w) for (y in 0 until h) b.setPixel(x, y, if (x < w / 2) Color.RED else Color.BLUE)
        b.compress(Bitmap.CompressFormat.JPEG, 95, os)
        os.toByteArray()
    }

    /** [jpeg] with an EXIF orientation tag, as a phone's camera writes it. */
    private fun turned(jpeg: ByteArray, orientation: Int): ByteArray {
        val tiff = byteArrayOf(0x4D, 0x4D, 0, 0x2A, 0, 0, 0, 8, 0, 1, 1, 0x12, 0, 3, 0, 0, 0, 1, 0, orientation.toByte(), 0, 0, 0, 0, 0, 0)
        val body = "Exif".toByteArray() + byteArrayOf(0, 0) + tiff
        val size = body.size + 2
        return jpeg.copyOf(2) + byteArrayOf(0xFF.toByte(), 0xE1.toByte(), (size shr 8).toByte(), size.toByte()) + body + jpeg.copyOfRange(2, jpeg.size)
    }

    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    @Test fun aPictureTakenUprightIsSentUpright() {
        val out = downscale(turned(jpeg(400, 200), 6))!!
        val b = BitmapFactory.decodeByteArray(out, 0, out.size)
        assertEquals(200 to 400, b.width to b.height)
        // Turned a quarter clockwise, what was on the left is on top.
        assertEquals("red over blue", listOf(true, true), listOf(Color.red(b.getPixel(100, 50)) > 200, Color.blue(b.getPixel(100, 350)) > 200))
        val plain = downscale(jpeg(400, 200))!!.let { BitmapFactory.decodeByteArray(it, 0, it.size) }
        assertEquals(400 to 200, plain.width to plain.height)
        assertNull(downscale("not a picture".toByteArray()))
    }

    @Test fun aSharedPictureArrivesInTheChat() {
        saveMachine()
        val uri = Uri.parse("content://photos/1")
        shadowOf(context.contentResolver).registerInputStream(uri, ByteArrayInputStream(jpeg(40, 20)))
        val vm = chat("session" to "new")
        ShareInbox.put(PendingChatShare("m1", "Look at this", listOf(LocalFile(uri, "roadster.jpg", null, "image/jpeg"))))
        rule.setContent { WithWebStrings { ChatScreen(onAddKey = {}, vm = vm) } }
        rule.waitUntil(10_000) { vm.state.value.attachments.isNotEmpty() }
        assertEquals("roadster.jpg", vm.state.value.attachments.single().name)
        assertNull(ShareInbox.state.value)
    }

    @Test fun aPictureThatCannotBeReadIsSaidInTheChat() {
        saveMachine()
        val vm = chat("session" to "new")
        until("chat open") { vm.state.value.sessionId != null }
        vm.addPicture("gone.jpg") { throw IOException("the cloud app is offline") }
        until("notice") { vm.state.value.items.any { it is ChatItem.Notice && it.isError } }
        assertTrue(vm.state.value.attachments.isEmpty())
    }

    @Test fun aFailedSendGivesBackTheTextAndThePictures() {
        saveMachine()
        sendStatus = 500
        val vm = chat("session" to "new")
        until("chat open") { vm.state.value.sessionId != null }
        vm.addPicture("roadster.jpg") { jpeg(40, 20) }
        until("attached") { vm.state.value.attachments.size == 1 }
        vm.send("What car is this?")
        until("failed") { vm.state.value.error != null }
        val s = vm.state.value
        assertEquals("What car is this?", s.unsent)
        assertEquals("roadster.jpg", s.attachments.single().name)
        assertTrue(s.items.none { it is ChatItem.User })
        assertNull(s.live)
    }

    @Test fun aDocumentUploadedDuringAReplyIsAnnouncedAfterIt() {
        saveMachine()
        val vm = chat("session" to "new")
        until("chat open") { vm.state.value.sessionId != null }
        vm.send("Tell me a story")
        until("first sent") { sent.size == 1 && vm.state.value.live?.requestId != null }
        vm.addPicture("roadster.jpg") { jpeg(40, 20) }
        until("attached") { vm.state.value.attachments.size == 1 }
        vm.addDocumentStream("plan.txt", 5, "text/plain") { ByteArrayInputStream("hello".toByteArray()) }
        until("uploading") { vm.state.value.uploading != null }
        until("uploaded") { vm.state.value.uploading == null }
        assertEquals(1, sent.size)
        vm.stop()
        until("announced") { sent.size == 2 }
        assertTrue(sent[1].contains("plan.txt"))
        // The picture waits for the person's own message.
        assertEquals(1, vm.state.value.attachments.size)
    }

    @Test fun theChatOpensOnceAComputerIsAdded() {
        val vm = chat("session" to "new", "prefill" to "Plan the garden")
        until("no computer") { vm.state.value.noMachine }
        assertNull(vm.state.value.sessionId)
        saveMachine()
        until("chat open") { vm.state.value.sessionId != null }
        assertNotNull(vm.state.value.machine)
        assertEquals("Plan the garden", vm.state.value.prefill)
    }
}
