package com.guaardvark.mobile.net

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.jsonObject
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.net.InetAddress
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/** The approval routes of McBeak's docs/APPROVALS.md. */
class McBeakApiTest {
    private val server = MockWebServer()
    @Before fun start() = server.start(InetAddress.getByName("127.0.0.1"), 0)
    @After fun stop() = server.shutdown()
    private val c by lazy { GxClient(MachineAddress(server.hostName, server.port), { null }) }

    private fun httpDate(ms: Long) = DateTimeFormatter.RFC_1123_DATE_TIME.format(Instant.ofEpochMilli(ms).atZone(ZoneOffset.UTC))

    private fun answer(status: Int, body: String, now: Long = System.currentTimeMillis()) =
        MockResponse().setHeader("Date", httpDate(now)).setResponseCode(status).setHeader("Content-Type", "application/json").setBody(body).also(server::enqueue)

    @Test fun pendingApprovalsAreReadWithTheMachinesClock() = runTest {
        val machineNow = System.currentTimeMillis() + 600_000
        answer(200, """{"success":true,"data":{"running":true,"pending":[{"id":"a1","nonce":"n","member":"claude","action":"run","folder":"/srv","text":"ls","created":1766700000.25,"expires":${machineNow / 1000 + 90},"added_later":1}],"approvers":[{"id":"00ff","name":"Pixel","kind":"phone"}]}}""", machineNow)
        val v = c.voiceApprovals()!!
        assertTrue(v.data.running)
        assertEquals("00ff", v.data.approvers.single().id)
        val left = v.timeLeftMs(v.data.pending.single())!!
        assertTrue("the phone's clock is ten minutes behind; $left ms", left in 85_000..92_000)
    }

    @Test fun aMachineWithoutMcBeakHasNoVoiceTeam() = runTest {
        answer(404, """{"error":"Not Found","message":"Resource not found"}""")
        assertNull(c.voiceApprovals())
    }

    @Test fun answersAndEnrollmentCarryTheProtocolsFields() = runTest {
        repeat(3) { answer(200, """{"success":true,"data":{"state":"added","approver":"00ff"}}""") }
        c.on(c.mcbeak, "x") { answer(VoiceAnswerBody("a1", true, "00ff", "MEUC")) }
        c.on(c.mcbeak, "x") { answer(VoiceAnswerBody("a1", false)) }
        assertEquals("added", c.on(c.mcbeak, "x") { enroll(VoiceEnrollBody("012345", "Pixel", "MFkw")) }.data?.state)
        fun next() = server.takeRequest().let { it.path to GxJson.parseToJsonElement(it.body.readUtf8()).jsonObject }
        assertEquals("/api/mcbeak/approvals/answer" to GxJson.parseToJsonElement("""{"id":"a1","approve":true,"approver":"00ff","signature":"MEUC"}"""), next())
        assertEquals("/api/mcbeak/approvals/answer" to GxJson.parseToJsonElement("""{"id":"a1","approve":false}"""), next())
        assertEquals("/api/mcbeak/approvals/enroll" to GxJson.parseToJsonElement("""{"code":"012345","name":"Pixel","public_key":"MFkw","kind":"phone"}"""), next())
    }

    @Test fun aLapsedAnswerIsToldApartFromAMissingRoute() = runTest {
        answer(404, """{"success":false,"message":"That request has lapsed.","error":{"code":"NOT_FOUND","message":"That request has lapsed."}}""")
        try { c.on(c.mcbeak, "x") { answer(VoiceAnswerBody("a1", false)) }; fail() } catch (e: GxError.Server) { assertEquals(404, e.status) }
    }
}
