package com.guaardvark.mobile.net

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.fail
import org.junit.Test
import java.net.InetAddress

/** The directors' gates against answers copied from backend/api/production_api.py. */
class DirectorsApiTest {
    private val server = MockWebServer().also { it.start(InetAddress.getByName("127.0.0.1"), 0) }
    private val c = GxClient(MachineAddress(server.hostName, server.port), { null })

    @After fun stop() = server.shutdown()

    private fun answer(code: Int, body: String) =
        server.enqueue(MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body))

    @Test fun approveSendsConfirmFlaggedAndReadsTheFlaggedList() = runBlocking {
        // production_api.py:approve_storyboard, flagged and not confirmed.
        answer(409, """{"error":"1 shot(s) were flagged by the curator: 1.2. Approve again with confirm_flagged to render them anyway.","flagged_shots":[{"id":32,"scene_number":1,"shot_number":2,"reason":"two faces"}]}""")
        try {
            c.on(c.directors, "x") { approveStoryboard(7, ApproveStoryboardBody(false)) }
            fail("expected 409")
        } catch (e: GxError) {
            assertEquals(1, flaggedShots(e).size)
        }
        assertEquals("""{"confirm_flagged":false}""", server.takeRequest().body.readUtf8())
    }

    @Test fun castingRefusalNamesTheSubjects() = runBlocking {
        // production_api.py:confirm_casting, a cast member without a LoRA.
        answer(400, """{"error":"all production subjects must be cast before continuing","incomplete_subjects":[{"id":1,"name":"Sage","training_status":"failed"}]}""")
        try {
            c.on(c.directors, "x") { confirmCasting(7) }
            fail("expected 400")
        } catch (e: GxError.Server) {
            assertEquals("all production subjects must be cast before continuing: Sage (failed)", castingRefusal(e))
        }
        assertEquals("/api/production/7/casting/confirm", server.takeRequest().path)
    }
}
